"""Real HTTP integration tests for the OpenAI-compatible adapter, LLM planning,
independent audit via a real HTTP endpoint, and honest CLI provider capabilities.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.providers.base import CapabilityUnavailable, ProviderError, TaskRequest
from app.providers.openai_compatible import OpenAICompatibleAdapter
from app.secrets_store import SecretStore
from tests.helpers import (
    confirm_plan,
    create_project,
    create_team,
    generate_plan,
    get_mock,
    set_scenario,
    wait_all_tasks,
    wait_until,
)
from tests.stub_openai import StubOpenAIServer


@pytest.fixture()
def stub_server():
    server = StubOpenAIServer().start()
    try:
        yield server
    finally:
        server.stop()


def _fake_provider(provider_id: int, base_url: str) -> SimpleNamespace:
    return SimpleNamespace(id=provider_id, kind="openai_compatible", config={
        "base_url": base_url, "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 2.0},
        "include_usage": True, "timeout_seconds": 20,
    }, is_mock=False, enabled=True, display_name="Stub 兼容接口")


def _fake_account(account_id: int, provider_id: int, credential_ref: str | None) -> SimpleNamespace:
    return SimpleNamespace(id=account_id, provider_id=provider_id, credential_ref=credential_ref,
                           auth_mode="api_key", label="Stub 账号", status="active", config={})


@pytest.mark.asyncio
async def test_openai_compatible_adapter_against_real_http_stub(stub_server):
    store = SecretStore()
    ref = store.set_secret(stub_server.api_key)
    provider = _fake_provider(1, stub_server.base_url)
    account = _fake_account(1, 1, ref)
    adapter = OpenAICompatibleAdapter(provider, account)

    caps = await adapter.get_capabilities()
    assert caps["start_task"] == "available" and caps["discover_models"] == "available"
    assert caps["resume_task"] == "unavailable" and caps["get_usage"] == "unavailable"
    assert caps["repo_edit"] == "unavailable"

    models = await adapter.discover_models()
    assert [(m.model_key, m.display_name, m.context_window) for m in models] == [
        ("stub-auditor", "Stub 审计模型", 64000)]

    conn = await adapter.check_connection()
    assert conn.ok is True and conn.status == "available"

    req = TaskRequest(run_id=7, task_id=9, project_id=1, mode="audit", title="审计核心模块",
                      deliverables=["src/a.py"], system_prompt="审计角色系统提示词-唯一标记",
                      model_key="stub-auditor", context={"diff": "+def f(): return 1"})
    events = [ev async for ev in adapter.start_task(req)]
    types = [e.type for e in events]
    assert "session" in types and "usage" in types and "result" in types
    usage = next(e.data for e in events if e.type == "usage")
    assert usage["tokens_in"] == 120 and usage["tokens_out"] == 30
    assert usage["cost_usd"] == pytest.approx(120 / 1e6 * 1.0 + 30 / 1e6 * 2.0)
    assert usage["source"] == "provider_reported" and usage["is_estimated"] is False
    assert "独立审计通过" in next(e.data["text"] for e in events if e.type == "result")
    # the role system prompt was really sent to the model, along with task card + diff
    sent = stub_server.state.requests[-1]["body"]
    assert sent["model"] == "stub-auditor"
    assert sent["messages"][0]["content"] == "审计角色系统提示词-唯一标记"
    assert "## 任务卡片 #9" in sent["messages"][1]["content"]
    assert "+def f(): return 1" in sent["messages"][1]["content"]
    # secret was sent as a bearer header, never inside the body
    assert stub_server.api_key not in str(sent)

    # wrong key → auth_expired, never a fabricated success
    bad_ref = store.set_secret("sk-wrong-key-0000000000000000")
    bad_adapter = OpenAICompatibleAdapter(provider, _fake_account(2, 1, bad_ref))
    bad_conn = await bad_adapter.check_connection()
    assert bad_conn.ok is False and bad_conn.status == "auth_expired"
    with pytest.raises(ProviderError) as exc_info:
        await bad_adapter.discover_models()
    assert exc_info.value.code == "auth_expired"
    bad_events = [ev async for ev in bad_adapter.start_task(req)]
    assert bad_events[-1].type == "error" and bad_events[-1].data["code"] == "auth_expired"

    # no credential configured → auth_expired
    none_adapter = OpenAICompatibleAdapter(provider, _fake_account(3, 1, None))
    assert (await none_adapter.check_connection()).status == "auth_expired"
    with pytest.raises(CapabilityUnavailable):
        await none_adapter.resume_task(req)


@pytest.mark.asyncio
async def test_llm_planner_and_real_http_reviewer_flow(client, tmp_path, stub_server):
    # 1. configure an OpenAI-compatible provider + account with API key (stored in OS/vault store)
    r = await client.post("/api/providers", json={
        "kind": "openai_compatible", "name": "stub-oai", "display_name": "Stub 兼容接口",
        "config": {"base_url": stub_server.base_url,
                   "pricing": {"input_per_mtok": 1.0, "output_per_mtok": 2.0}},
    })
    assert r.status_code == 201, r.text
    stub_provider = r.json()
    r = await client.post("/api/accounts", json={
        "provider_id": stub_provider["id"], "label": "Stub API 账号", "auth_mode": "api_key",
        "credential": stub_server.api_key, "quota_type": "api_billing", "quota_unit": "usd",
        "quota_limit": 5.0, "quota_source": "manual",
    })
    assert r.status_code == 201, r.text
    stub_account = r.json()
    assert stub_account["has_credential"] is True
    assert stub_server.api_key not in r.text

    r = await client.post(f"/api/providers/{stub_provider['id']}/check")
    assert r.status_code == 200 and r.json()["ok"] is True
    r = await client.post(f"/api/providers/{stub_provider['id']}/discover-models",
                          params={"account_id": stub_account["id"]})
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 1
    stub_model = r.json()["models"][0]
    assert stub_model["model_key"] == "stub-auditor"
    r = await client.get(f"/api/providers/{stub_provider['id']}/models")
    stub_model = r.json()["models"][0]

    # 2. team runs on Mock; bind architect (planning) and reviewer (audit) to the stub provider
    mock, mock_account = await get_mock(client)
    team = await create_team(client, "混合团队", "normal")
    await set_scenario(client, mock_account["id"], "normal", mock["id"], step_delay=0.0)
    roles = {r["template_key"]: r for r in team["roles"]}
    mock_binding = {k: roles["architect"][k] for k in ("provider_id", "account_id", "model_id")}
    dev_model_id = roles["developer"]["model_id"]
    for key in ("architect", "reviewer"):
        r = await client.patch(f"/api/roles/{roles[key]['id']}", json={
            "provider_id": stub_provider["id"], "account_id": stub_account["id"],
            "model_id": stub_model["id"]})
        assert r.status_code == 200, r.text
        assert r.json()["version"] == 2
        assert r.json()["provider_kind"] == "openai_compatible"

    project = await create_project(client, tmp_path, "llm-mixed", team["id"])

    # 3. plan is generated by the architect role through the real HTTP endpoint
    plan = await generate_plan(client, project["id"], "为团队实现一个配置加载模块")
    assert plan["planner"] == "llm"
    assert plan["summary"].startswith("由 Stub 模型生成的计划")
    assert [t["title"] for t in plan["tasks"]] == ["架构方案", "核心实现"]
    assert plan["tasks"][1]["depends_on"] == [plan["tasks"][0]["id"]]
    assert plan["tasks"][1]["role_template_key"] == "developer"
    plan_req = next(req for req in stub_server.state.requests
                    if "生成开发任务计划" in req["body"]["messages"][-1]["content"])
    assert "技术总监（Architect）" in plan_req["body"]["messages"][0]["content"]  # architect prompt used
    # planning usage was recorded
    records = (await client.get("/api/usage/records")).json()["records"]
    plan_rec = next(x for x in records if x["note"] == "架构师规划用量")
    assert plan_rec["role_name"] == "技术总监"
    assert plan_rec["tokens_in"] == 120 and plan_rec["tokens_out"] == 30
    assert plan_rec["unit"] == "usd" and plan_rec["cost_usd"] == pytest.approx(0.00018)
    assert plan_rec["source"] == "provider_reported" and plan_rec["is_estimated"] is False

    # 4. architect task execution is switched back to Mock (chat-only API cannot edit files)
    r = await client.patch(f"/api/roles/{roles['architect']['id']}", json=mock_binding)
    assert r.status_code == 200, r.text

    # 5. confirm → tasks execute on Mock, audit is performed by the stub model over HTTP
    await confirm_plan(client, plan["id"])
    tasks = await wait_all_tasks(client, project["id"], ("awaiting_approval",), timeout=45)
    assert len(tasks) == 2
    for t in tasks:
        assert t["test_report"]["passed"] is True
        assert t["audit_report"]["verdict"] == "pass"
        assert t["audit_report"]["model_key"] == "stub-auditor"
        assert "独立审计通过" in t["audit_report"]["summary"]
        assert t["audit_report"]["reviewer_name"] == "代码审计员"
    audit_reqs = [req for req in stub_server.state.requests
                  if "审计" in req["body"]["messages"][0]["content"]]
    assert len(audit_reqs) == 2
    for req in audit_reqs:
        assert "代码审计员（Reviewer）" in req["body"]["messages"][0]["content"]
        assert "## 任务卡片" in req["body"]["messages"][1]["content"]
        assert "diff" in req["body"]["messages"][1]["content"]

    # 6. reviewer usage comes from the real HTTP response and is tracked per role/account
    records = (await client.get("/api/usage/records")).json()["records"]
    audit_recs = [x for x in records if x["role_name"] == "代码审计员"]
    assert len(audit_recs) == 2
    for rec in audit_recs:
        assert rec["tokens_in"] == 120 and rec["tokens_out"] == 30
        assert rec["cost_usd"] == pytest.approx(0.00018)
        assert rec["source"] == "provider_reported" and rec["is_estimated"] is False
        assert rec["account_label"] == "Stub API 账号"
    usage = (await client.get("/api/usage/summary")).json()
    groups = {g["group"]: {i["label"]: i for i in g["items"]} for g in usage["groups"]}
    assert "Stub 兼容接口" in groups["provider"]
    assert groups["provider"]["Stub 兼容接口"]["tokens_total"] == 3 * 150
    assert "代码审计员 · 混合团队" in groups["role"]
    audited_account = next(a for a in usage["accounts"] if a["account_id"] == stub_account["id"])
    assert audited_account["quota"]["unit"] == "usd"
    assert audited_account["quota"]["used"] == pytest.approx(3 * 0.00018)
    assert audited_account["quota"]["remaining"] == pytest.approx(5.0 - 3 * 0.00018)
    assert audited_account["quota"]["source"] == "provider_reported"
    assert audited_account["quota"]["is_estimated"] is False

    # 7. approve → deliverables from Mock execution really land in the project
    for t in tasks:
        r = await client.post(f"/api/tasks/{t['id']}/approve", json={})
        assert r.status_code == 200, r.text
    project_path = Path(project["path"])
    assert (project_path / "docs" / "stub-arch.md").is_file()
    assert (project_path / "src" / "stub_mod.py").is_file()
    detail = (await client.get(f"/api/tasks/{tasks[1]['id']}")).json()
    # the developer task was executed by the Mock developer model, while its audit used the stub model
    exec_runs = [r for r in detail["runs"] if r["phase"] == "execute"]
    assert exec_runs[0]["model_id"] == dev_model_id
    assert detail["audit_report"]["model_key"] == "stub-auditor"
    assert exec_runs[0]["model_id"] != stub_model["id"]


@pytest.mark.asyncio
async def test_cli_providers_do_not_fabricate_capabilities_or_results(client):
    providers = {p["kind"]: p for p in (await client.get("/api/providers")).json()["providers"]}
    for kind in ("codex", "workbuddy"):
        p = providers[kind]
        assert p["is_mock"] is False
    # WorkBuddy CLI still exposes no official quota/model APIs
    wb = providers["workbuddy"]
    assert wb["capabilities"]["get_usage"] == "unavailable"
    assert wb["capabilities"]["discover_models"] == "unavailable"
    r = await client.post(f"/api/providers/{wb['id']}/discover-models")
    assert r.status_code == 400
    assert "不支持" in r.json()["detail"] or "没有官方" in r.json()["detail"]
    r = await client.post(f"/api/providers/{wb['id']}/check")
    assert r.status_code == 200
    body = r.json()
    if shutil.which("codebuddy") is None:
        assert body["ok"] is False
        assert body["status"] == "unavailable"
        assert "codebuddy" in body["message"] or "未找到" in body["message"]
    else:
        assert isinstance(body["ok"], bool)
        assert body["message"]

    # Codex declares real App Server capabilities (rate-limit windows + model list)
    cx = providers["codex"]
    assert cx["capabilities"]["get_usage"] == "available"
    assert cx["capabilities"]["discover_models"] == "available"
    r = await client.post(f"/api/providers/{cx['id']}/check")
    assert r.status_code == 200
    body = r.json()
    if shutil.which("codex") is None and not Path(cx["config"].get("cli_path") or "").exists():
        assert body["ok"] is False
        assert body["status"] == "unavailable"
        assert "codex" in body["message"].lower() or "未找到" in body["message"]
    else:
        # binary present: ok only if the user is logged in; discovery works regardless
        assert isinstance(body["ok"], bool)
        assert body["message"]
        r = await client.post(f"/api/providers/{cx['id']}/discover-models")
        assert r.status_code in (200, 400)

    # creating a codex account with chatgpt_login requires no stored credential
    r = await client.post("/api/accounts", json={
        "provider_id": providers["codex"]["id"], "label": "Codex 订阅账号", "auth_mode": "chatgpt_login",
        "quota_type": "subscription_credits", "quota_unit": "credits",
    })
    assert r.status_code == 201, r.text
    acct = r.json()
    assert acct["has_credential"] is False
    r = await client.post(f"/api/accounts/{acct['id']}/check")
    assert r.status_code == 200
    body = r.json()
    if shutil.which("codex") is None:
        assert body["ok"] is False and body["status"] == "unavailable"
        assert body["account"]["status"] in ("unavailable", "unknown")
    # api_key mode requires a credential
    r = await client.post("/api/accounts", json={
        "provider_id": providers["codex"]["id"], "label": "Codex API 账号", "auth_mode": "api_key",
    })
    assert r.status_code == 400
