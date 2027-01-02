"""Real HTTP integration tests for the OpenAI-compatible adapter, LLM planning,
independent audit via a real HTTP endpoint, and honest CLI provider capabilities.
"""
from __future__ import annotations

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
@pytest.mark.parametrize("with_tools", [False, True])
async def test_llm_planner_and_real_http_reviewer_flow(client, tmp_path, stub_server, with_tools):
    # 1. configure an OpenAI-compatible provider + account with API key (stored in OS/vault store)
    r = await client.post("/api/providers", json={
        "kind": "openai_compatible", "name": "stub-oai", "display_name": "Stub 兼容接口",
        "config": {"base_url": stub_server.base_url, "workspace_tools": with_tools,
                   "token_budget": 32000, "thinking": "enabled",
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
    plan_rec = next(x for x in records if x["note"].startswith("架构师规划用量"))
    assert plan_rec["role_name"] == "技术总监"
    assert plan_rec["tokens_in"] == 120 and plan_rec["tokens_out"] == 30
    assert plan_rec["unit"] == "usd" and plan_rec["cost_usd"] == pytest.approx(0.00018)
    assert plan_rec["source"] == "provider_reported" and plan_rec["is_estimated"] is True
    assert "估算" in plan_rec["note"]

    # 4. architect task execution is switched back to Mock (chat-only API cannot edit files)
    r = await client.patch(f"/api/roles/{roles['architect']['id']}", json=mock_binding)
    assert r.status_code == 200, r.text

    if with_tools:
        r = await client.patch(f"/api/roles/{roles['developer']['id']}", json={
            "provider_id": stub_provider["id"], "account_id": stub_account["id"], "model_id": stub_model["id"]})
        assert r.status_code == 200
    # Confirm the plan and verify via the normal scheduler.
    if with_tools:
        import asyncio
        import threading
        from tests.test_dot import live_controls
        entered, release = threading.Event(), threading.Event()
        stub_server.state.control_gate = entered, release
        target = plan["tasks"][1]["id"]
        async with live_controls(client, project["id"], team["id"]) as control:
            try:
                schedule = await control("schedule", target)
                first = plan["tasks"][0]["id"]
                await control("adjust", first, schedule["version"], 2, target, deny=True)
                # Keep this task pending while testing the optimistic version. The
                # scheduler may otherwise start the architect between the two HTTP calls.
                from unittest.mock import patch
                engine = client.app_engine
                tick = engine.schedule_once
                gate = asyncio.Event()

                async def gated_tick():
                    await gate.wait()
                    return await tick()

                with patch.object(engine, "schedule_once", gated_tick):
                    async with engine._mutex:
                        await confirm_plan(client, plan["id"])
                    try:
                        version = (await control("schedule", target))["version"]
                        await control("adjust", target, version, 3, deny=True)
                        change = await control("adjust", target, version, 3, first)
                        assert change["state"] == "applied"
                    finally:
                        gate.set()
                engine.notify()
                assert await asyncio.to_thread(entered.wait, 25)
                import time
                with patch("app.services.dot_control.now_seconds", return_value=time.time()-301):
                    await control("steer", target, "Expired guidance")
                assert (await control("inbox", target))[-1]["state"] == "timeout"
                msg = await control("steer", target, "Keep the result deterministic")
                assert msg["state"] == "queued"
                assert (await control("inbox", target))[-1]["role"] == roles["developer"]["id"]
                version = (await control("schedule", target))["version"]
                await control("adjust", target, version, 4, first, deny=True)
            finally:
                release.set()
            for _ in range(100):
                item = (await control("inbox", target))[-1]
                if item["state"] == "applied":
                    break
                await asyncio.sleep(.1)
            assert item["state"] == "applied"
            turns = [r["body"]["messages"] for r in stub_server.state.requests if r["body"].get("tools")]
            assert "Expired guidance" not in str(turns)
            assert turns[0][0] == turns[1][0]
            assert turns[1][-1]["role"] == "user" and turns[1][-1]["content"].endswith("Keep the result deterministic")
    else:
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
        assert rec["source"] == "provider_reported" and rec["is_estimated"] is True
        assert rec["account_label"] == "Stub API 账号"
    usage = (await client.get("/api/usage/summary")).json()
    groups = {g["group"]: {i["label"]: i for i in g["items"]} for g in usage["groups"]}
    assert "Stub 兼容接口" in groups["provider"]
    count = 8 if with_tools else 3
    assert groups["provider"]["Stub 兼容接口"]["tokens_total"] == count * 150
    if with_tools:
        sent = [r["body"] for r in stub_server.state.requests if r["body"].get("tools")]
        assert len(sent) == 5
        msgs = sent[-1]["messages"]
        assert msgs[2]["reasoning_content"] == "stub-thought"
        assert "syntax passed" in [m["content"] for m in msgs if m["role"] == "tool"]
        assert "+def ready()" in msgs[-1]["content"]
        assert "stub-thought" not in str(tasks)
        assert stub_server.api_key not in str(tasks)
    assert "代码审计员 · 混合团队" in groups["role"]
    audited_account = next(a for a in usage["accounts"] if a["account_id"] == stub_account["id"])
    assert audited_account["quota"]["unit"] == "usd"
    assert audited_account["quota"]["used"] == pytest.approx(count * 0.00018)
    assert audited_account["quota"]["remaining"] == pytest.approx(5.0 - count * 0.00018)
    assert audited_account["quota"]["source"] == "provider_reported"
    assert audited_account["quota"]["is_estimated"] is True

    # 7. approve → deliverables from Mock execution really land in the project
    for t in tasks:
        r = await client.post(f"/api/tasks/{t['id']}/approve", json={})
        assert r.status_code == 200, r.text
    project_path = Path(project["path"])
    assert (project_path / "docs" / "stub-arch.md").is_file()
    assert (project_path / "src" / "stub_mod.py").is_file()
    detail = (await client.get(f"/api/tasks/{tasks[1]['id']}")).json()
    # Verify the actual executor and independent audit records.
    exec_runs = [r for r in detail["runs"] if r["phase"] == "execute"]
    assert exec_runs[0]["model_id"] == (stub_model["id"] if with_tools else dev_model_id)
    assert detail["audit_report"]["model_key"] == "stub-auditor"
    if with_tools:
        assert (project_path / "src/stub_mod.py").read_text("utf8").strip() == "def ready(): return True"
    else:
        assert exec_runs[0]["model_id"] != stub_model["id"]


@pytest.mark.asyncio
async def test_cli_providers_do_not_fabricate_capabilities_or_results(client, monkeypatch):
    # Default test runs must not spend the signed-in user's quota.
    monkeypatch.setattr("app.providers.workbuddy.WorkBuddyAdapter._binary", lambda self: "missing-codebuddy-test-cli")
    monkeypatch.setattr("app.providers.codex.CodexAdapter._binary", lambda self: "missing-codex-test-cli")
    providers = {p["kind"]: p for p in (await client.get("/api/providers")).json()["providers"]}
    for kind in ("codex", "workbuddy"):
        p = providers[kind]
        assert p["is_mock"] is False
    # ACP discovery requires a working CLI. Balance remains unknown.
    wb = providers["workbuddy"]
    assert wb["capabilities"]["get_usage"] == "unavailable"
    assert wb["capabilities"]["discover_models"] == "available"
    r = await client.post(f"/api/providers/{wb['id']}/discover-models")
    assert r.status_code == 400
    assert "ACP" in r.json()["detail"]
    r = await client.post(f"/api/providers/{wb['id']}/check")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False and body["status"] == "unavailable"
    assert "codebuddy" in body["message"] or "未找到" in body["message"]

    # Codex declares real App Server capabilities (rate-limit windows + model list)
    cx = providers["codex"]
    assert cx["capabilities"]["get_usage"] == "available"
    assert cx["capabilities"]["discover_models"] == "available"
    r = await client.post(f"/api/providers/{cx['id']}/check")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False and body["status"] == "unavailable"
    assert "codex" in body["message"].lower() or "未找到" in body["message"]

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
    assert body["ok"] is False and body["status"] == "unavailable"
    assert body["account"]["status"] in ("unavailable", "unknown")
    # api_key mode requires a credential
    r = await client.post("/api/accounts", json={
        "provider_id": providers["codex"]["id"], "label": "Codex API 账号", "auth_mode": "api_key",
    })
    assert r.status_code == 400


@pytest.mark.asyncio
async def test_tool_paths_and_limits(tmp_path, stub_server):
    import os
    import subprocess
    from app.providers.workspace_tools import Workspace

    project = tmp_path / "source"
    project.mkdir()
    root = project / ".quotaforge/worktrees/task-8"
    def git(*args):
        subprocess.run(["git", *args], cwd=project, check=True, capture_output=True)
    git("init")
    git("-c", "user.name=test", "-c", "user.email=test@localhost", "commit", "--allow-empty", "-m", "init")
    git("worktree", "add", "-b", "check", str(root))
    req = TaskRequest(10, 8, 7, project_path=str(project), worktree_path=str(root),
                      allowed_paths=["src/"], role_permissions={"edit_files": True, "allowed_paths":["src/lib/"]},
                      role_allowed_tools=["read_files","write_files"], model_key="stub")
    ws = Workspace(req)
    (root / "src/lib").mkdir(parents=True)
    outside = project / "outside.py"
    outside.write_text("unchanged")
    os.link(outside, root / "src/lib/link.py")
    for path in ("../outside.py", "src/../outside.py", "src/lib/.git/config", "src/lib/a.py:ads",
                 "src/lib/link.py", "src/b.py", str(outside)):
        with pytest.raises(PermissionError):
            ws.call("write_file", {"path":path, "content":"bad"})
    if os.name != "nt":
        (root / "src/lib/ext").symlink_to(project, target_is_directory=True)
        with pytest.raises(PermissionError):
            ws.call("read_file", {"path":"src/lib/ext/outside.py"})
    assert outside.read_text() == "unchanged"
    with pytest.raises(PermissionError):
        ws.call("shell", {"path":"src/lib/a.py"})
    with pytest.raises(PermissionError):
        ws.call("verify", {"path":"src/lib/a.py"})
    req.role_allowed_tools = ["read_files", "write_docs"]
    with pytest.raises(PermissionError):
        ws.call("write_file", {"path":"src/lib/a.py","content":"x"})
    assert ws.call("write_file", {"path":"src/lib/a.md","content":"ok"}) == "written"
    req.role_permissions["edit_files"] = False
    with pytest.raises(PermissionError):
        ws.call("write_file", {"path":"src/lib/a.py","content":"x"})
    req.worktree_path = str(project)
    with pytest.raises(PermissionError):
        Workspace(req)


@pytest.mark.asyncio
async def test_key_rotation_and_endpoint_lock(client, stub_server):
    url = stub_server.base_url
    body = {"kind":"openai_compatible","name":"test-ds","display_name":"DeepSeek fixture"}
    for bad in [{"base_url":"http://example.org"}, {"base_url":"https://user:password@example.org"},
                {"api_key":"dummy"}, {"workspace_tools":True}, {"token_budget":-1}]:
        assert (await client.post("/api/providers",json={**body,"config":bad})).status_code == 400
    provider = (await client.post("/api/providers",json={**body,"config":{"base_url":url}})).json()
    account = (await client.post("/api/accounts",json={"provider_id":provider["id"],"label":"DS",
        "auth_mode":"api_key","credential":"dummy-wrong"})).json()
    route = f"/api/accounts/{account['id']}"
    assert not (await client.post(route+"/check")).json()["ok"]
    changed = await client.patch(route,json={"credential":stub_server.api_key})
    assert changed.status_code == 200 and stub_server.api_key not in changed.text
    assert (await client.post(route+"/check")).json()["ok"]
    assert (await client.patch(f"/api/providers/{provider['id']}",
        json={"config":{"base_url":"https://example.org"}})).status_code == 409
    assert not (await client.delete(route+"/credential")).json()["has_credential"]
    assert not (await client.post(route+"/check")).json()["ok"]


@pytest.mark.asyncio
async def test_compatible_budget_and_cancellation(stub_server):
    provider = _fake_provider(1, stub_server.base_url)
    provider.config["token_budget"] = 1
    adapter = OpenAICompatibleAdapter(provider, _fake_account(1, 1, SecretStore().set_secret(stub_server.api_key)))
    req = TaskRequest(1, 1, 1, mode="audit", model_key="stub")
    events = [e async for e in adapter.start_task(req)]
    assert events[-1].data["code"] == "budget_exceeded"
    stream = adapter.start_task(req)
    ev = await anext(stream)
    await adapter.cancel_task(ev.data["session_id"])
    assert (await anext(stream)).data["code"] == "cancelled"
    await stream.aclose()
    assert not stub_server.state.requests
