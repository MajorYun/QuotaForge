"""B5 P1-01/P1-02 adapter contracts: capability matrix, effective effort, timeouts."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.providers.base import TaskRequest
from app.providers.registry import ADAPTERS, build_adapter
from app.services import capability_matrix, effort


def _provider(kind: str, **config):
    return SimpleNamespace(kind=kind, config=config, name=f"{kind}-test", enabled=True)


def _model(**kw):
    base = {"model_key": "m1", "reasoning_levels": ["low", "medium", "high"], "supports_tools": True}
    base.update(kw)
    return SimpleNamespace(**base)


def _role(**kw):
    base = {"id": 7, "name": "开发者", "template_key": "developer", "reasoning_level": "",
            "allowed_tools": ["read_files", "write_files", "run_tests"],
            "permissions": {"edit_files": True, "run_commands": True}}
    base.update(kw)
    return SimpleNamespace(**base)


def _task(**kw):
    base = {"id": 11, "title": "单点修复", "description": "修复一个配置项", "goal": "修复",
            "allowed_paths": ["src/a.py"], "deliverables": ["src/a.py"], "execution_plan": {}}
    base.update(kw)
    return SimpleNamespace(**base)


@pytest.mark.asyncio
async def test_capability_matrix_contract_matches_every_adapter():
    for kind, cls in ADAPTERS.items():
        adapter = build_adapter(_provider(kind))
        live = await adapter.get_capabilities()
        errors = capability_matrix.contract_errors(kind, live)
        assert errors == [], f"{kind}: {errors}"
        described = await adapter.describe_capabilities()
        assert described["kind"] == kind
        assert described["contractErrors"] == []
        assert described["evidenceAt"]
        assert set(described) >= {"capabilities", "tools", "reasoning", "limits", "session", "billing"}
        assert all(v in capability_matrix.STATUSES for v in described["capabilities"].values())


def test_public_matrix_unknown_kind_is_honest():
    matrix = capability_matrix.public_matrix("not-registered")
    assert all(v == "unknown" for v in matrix["capabilities"].values())
    assert matrix["tools"]["mode"] == "unknown"
    assert matrix["billing"]["source"] == "unknown"


def test_resolve_params_precedence_and_clamping():
    provider = _provider("mock", effort="high")
    model = _model(reasoning_levels=["low", "medium"])
    role = _role(reasoning_level="")
    # task override wins over role/tier/provider, then gets clamped to model support
    task = _task(execution_plan={"effort": "high"})
    params = effort.resolve_params(task, role, model, provider, platform_timeout_seconds=1800)
    eff = params["effort"]
    assert eff["requested"] == "high" and eff["requestedSource"] == "task_override"
    assert eff["sent"] == "medium"
    assert eff["degradedReason"] == "effort_clamped_to_model_support"
    assert eff["status"] == "sent" and eff["blocked"] is False
    assert params["tier"]["tier"] == "S"
    # role config is explicit
    params = effort.resolve_params(_task(), _role(reasoning_level="low"), _model(), provider,
                                   platform_timeout_seconds=1800)
    assert params["effort"]["requestedSource"] == "role_config"
    assert params["effort"]["sent"] == "low"
    # provider default + tier defaults only after explicit layers
    role_open = _role(reasoning_level="")
    params = effort.resolve_params(_task(), role_open, _model(), _provider("mock"), platform_timeout_seconds=1800)
    assert params["effort"]["requestedSource"] == "tier"
    assert params["effort"]["requested"] == "low"  # S tier default
    # unknown model capability: never fabricate a value
    params = effort.resolve_params(_task(), role_open, _model(reasoning_levels=[]), _provider("codex"),
                                   platform_timeout_seconds=1800)
    assert params["effort"]["sent"] is None
    assert params["effort"]["status"] == "unknown"
    assert params["effort"]["modelCapabilityKnown"] is False
    assert params["effort"]["degradedReason"] == "model_reasoning_unknown"


def test_resolve_params_tier_scoring_and_timeout_components():
    provider = _provider("mock")
    role = _role()
    small = effort.classify_tier(title="文案调整", task_type="docs_style",
                                 paths=["docs/a.md"], deliverables=["docs/a.md"], tools=["read_files"])
    assert small["tier"] == "S" and small["reasons"]
    big = effort.classify_tier(title="跨模块重构", description="架构与授权安全",
                               task_type="governance", risk="high",
                               paths=[f"src/f{i}.py" for i in range(6)],
                               deliverables=["src/f0.py"], tools=["write_files"])
    assert big["tier"] == "L" and big["score"] >= 4
    explicit = effort.classify_tier(title="x", override="M")
    assert explicit["tier"] == "M" and explicit["overridden"] is True

    task = _task(execution_plan={"timeoutSeconds": 20, "extensionSeconds": 5})
    params = effort.resolve_params(task, role, _model(), provider, platform_timeout_seconds=1800)
    assert params["timeoutSeconds"] == 20
    assert params["timeout"]["source"] == "taskOverride"
    assert params["timeout"]["components"]["taskOverride"] == 20
    assert params["timeout"]["components"]["platform"] == 1800
    # platform timeout wins when smaller
    params = effort.resolve_params(_task(), role, _model(), provider, platform_timeout_seconds=7)
    assert params["timeoutSeconds"] == 7 and params["timeout"]["source"] == "platform"
    # grant remaining wins when smaller than platform
    params = effort.resolve_params(_task(execution_plan={"tier": "L"}), role, _model(), provider,
                                   platform_timeout_seconds=1800, grant_remaining_seconds=15)
    assert params["timeoutSeconds"] == 15 and params["timeout"]["source"] == "grantRemaining"
    assert params["guard"]["limits"]["deadlineSeconds"] == 15


def test_resolve_params_blocks_chat_only_api_without_tools():
    provider = _provider("openai_compatible", base_url="https://api.example.com/v1")
    role = _role()
    params = effort.resolve_params(_task(), role, _model(supports_tools=False), provider,
                                   platform_timeout_seconds=300)
    assert params["effort"]["blocked"] is True
    assert params["effort"]["status"] == "blocked"
    assert params["effort"]["degradedReason"] == "tools_unsupported"
    # explicitly enabling the controlled workspace bridge allows the run
    provider_on = _provider("openai_compatible", base_url="https://api.example.com/v1", workspace_tools=True)
    params = effort.resolve_params(_task(), role, _model(supports_tools=False), provider_on,
                                   platform_timeout_seconds=300)
    assert params["effort"]["blocked"] is False
    # native agent CLI platforms supply their own tools (mock example with no tool support)
    params = effort.resolve_params(_task(), _role(), _model(supports_tools=False), _provider("mock"),
                                   platform_timeout_seconds=300)
    assert params["effort"]["blocked"] is False


def test_apply_to_request_never_fabricates_effort():
    req = TaskRequest(run_id=1, task_id=1, project_id=1)
    params = effort.resolve_params(_task(), _role(), _model(reasoning_levels=[]), _provider("codex"),
                                   platform_timeout_seconds=600)
    effort.apply_to_request(req, params)
    assert req.extra["effective_effort"] is None
    assert req.reasoning_level == ""
    # S tier deadline (180s) is smaller than the platform timeout (600s)
    assert req.extra["timeout_seconds"] == 180
    assert req.extra["execution_params"]["timeout"]["source"] == "tierDeadline"
    assert req.extra["execution_params"]["effort"]["sent"] is None
    params2 = effort.resolve_params(_task(execution_plan={"effort": "high"}), _role(), _model(), _provider("codex"),
                                    platform_timeout_seconds=600)
    effort.apply_to_request(req, params2)
    assert req.extra["effective_effort"] == "high"
    assert req.reasoning_level == "high"


def test_task_card_renders_context_pack_and_params():
    req = TaskRequest(run_id=1, task_id=2, project_id=3, title="实现配置加载", mode="execute",
                      goal="加载配置", allowed_paths=["src/config.py"], deliverables=["src/config.py"])
    req.extra["execution_params"] = {
        "tier": {"tier": "M"}, "timeoutSeconds": 120,
        "effort": {"requested": "medium", "sent": "medium", "status": "sent", "source": "tier",
                   "degradedReason": None},
    }
    req.context["context_pack"] = {
        "cacheKey": "abcdef1234567890", "purpose": "execute",
        "snippets": [{"path": "src/config.py", "startLine": 1, "endLine": 3, "text": "def load():\n    pass"}],
    }
    card = req.task_card()
    assert "## 任务卡片 #2" in card
    assert "上下文包 cacheKey=abcdef123456" in card
    assert "src/config.py:1-3" in card
    assert "执行档位：M" in card and "推理强度：medium" in card and "时限：120s" in card


def test_workbuddy_argv_effort_and_unknown():
    base = dict(run_id=1, task_id=1, project_id=1, worktree_path="C:/tmp/wt", model_key="deepseek-v4")
    req = TaskRequest(**base)
    adapter = build_adapter(_provider("workbuddy", cli_path="codebuddy", effort="low"))
    argv = adapter._build_argv(req, resume=False)
    assert "--effort" in argv and argv[argv.index("--effort") + 1] == "low"
    req_high = TaskRequest(**base, extra={"effective_effort": "high", "timeout_seconds": 30})
    argv = adapter._build_argv(req_high, resume=False)
    assert argv[argv.index("--effort") + 1] == "high"
    req_unknown = TaskRequest(**base, extra={"effective_effort": None})
    argv = adapter._build_argv(req_unknown, resume=False)
    assert "--effort" not in argv


def test_codex_cli_argv_does_not_fabricate_effort():
    adapter = build_adapter(_provider("codex", cli_path="codex"))
    base = dict(run_id=1, task_id=1, project_id=1, worktree_path="C:/tmp/wt", model_key="gpt-5-codex",
                goal="fix", mode="execute")
    argv = adapter._build_argv(TaskRequest(**base, extra={"effective_effort": "medium", "timeout_seconds": 45}), resume=False)
    joined = " ".join(argv)
    assert "model_reasoning_effort=medium" in joined
    unknown = adapter._build_argv(TaskRequest(**base, extra={"effective_effort": None}), resume=False)
    assert "model_reasoning_effort" not in " ".join(unknown)
    unsupported = adapter._build_argv(TaskRequest(**base, extra={"effective_effort": "minimal"}), resume=False)
    assert "model_reasoning_effort" not in " ".join(unsupported)


@pytest.mark.asyncio
async def test_openai_compatible_params_event_reports_effective_effort():
    adapter = build_adapter(_provider("openai_compatible", base_url="https://api.example.com/v1"))
    base = dict(run_id=1, task_id=1, project_id=1, mode="audit", model_key="stub")
    events = [e async for e in adapter.start_task(TaskRequest(**base, extra={"effective_effort": "high"}))]
    kinds = [e.type for e in events]
    assert kinds[0] == "session" and kinds[1] == "params"
    assert events[1].data["effort"] == "high" and events[1].data["sent"] is True
    assert kinds[-1] == "error" and events[-1].data["code"] in ("auth_expired", "provider_error")
    events = [e async for e in adapter.start_task(TaskRequest(**base, extra={"effective_effort": None}))]
    assert events[1].data["effort"] is None and events[1].data["sent"] is False


@pytest.mark.asyncio
async def test_capability_matrix_api_reports_declared_and_probed(client):
    r = await client.get("/api/capabilities/matrix")
    assert r.status_code == 200, r.text
    body = r.json()
    assert {m["kind"] for m in body["matrices"]} == {"mock", "codex", "workbuddy", "openai_compatible"}
    for matrix in body["matrices"]:
        assert matrix["contractErrors"] == []
        assert matrix["evidenceAt"] is None
    r = await client.get("/api/capabilities/matrix", params={"kind": "mock"})
    assert r.status_code == 200 and len(r.json()["matrices"]) == 1
    assert (await client.get("/api/capabilities/matrix", params={"kind": "unknown-kind"})).status_code == 400
    providers = (await client.get("/api/providers")).json()["providers"]
    mock = next(p for p in providers if p["kind"] == "mock")
    accounts = (await client.get("/api/accounts")).json()["accounts"]
    account = next(a for a in accounts if a["provider_id"] == mock["id"])
    r = await client.get("/api/capabilities/matrix", params={"kind": "mock", "provider_id": mock["id"],
                                                             "account_id": account["id"]})
    assert r.status_code == 200, r.text
    probed = r.json()
    assert probed["probed"] is True
    matrix = probed["matrices"][0]
    assert matrix["evidenceAt"] and matrix["contractErrors"] == []
    assert matrix["capabilities"]["start_task"] == "supported"
    assert matrix["billing"]["source"] == "simulated"
    assert "secret" not in r.text.lower() and "credential" not in r.text.lower()


@pytest.mark.asyncio
async def test_task_execution_plan_validation_and_roundtrip(client, tmp_path):
    from tests.helpers import create_project, create_team

    team = await create_team(client, "执行计划团队", "normal")
    project = await create_project(client, tmp_path, "exec-plan-proj", team["id"])
    dev = next(r for r in team["roles"] if r["template_key"] == "developer")
    base = {"title": "计划任务", "role_id": dev["id"], "allowed_paths": ["src/"],
            "deliverables": ["src/plan.py"]}
    bad_payloads = [
        {"tier": "XL"}, {"effort": "ultra"}, {"timeoutSeconds": 0}, {"timeoutSeconds": "5"},
        {"risk": "unknown"}, {"taskType": "hacking"}, {"callUpperBound": -1},
        {"callUpperBound": {"credits": -2}}, {"unknownKey": 1},
    ]
    for bad in bad_payloads:
        r = await client.post(f"/api/projects/{project['id']}/tasks",
                              json={**base, "execution_plan": bad})
        assert r.status_code in (400, 422), (bad, r.status_code, r.text)
    plan = {"tier": "S", "effort": "low", "timeoutSeconds": 30, "extensionSeconds": 5,
            "taskType": "development", "risk": "medium", "callUpperBound": {"credits": 2}}
    r = await client.post(f"/api/projects/{project['id']}/tasks", json={**base, "execution_plan": plan})
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["execution_plan"]["tier"] == "S"
    assert task["execution_plan"]["callUpperBound"] == {"credits": 2.0}
    # merge update + explicit removal with null
    r = await client.patch(f"/api/tasks/{task['id']}",
                           json={"execution_plan": {"effort": "high", "extensionSeconds": None}})
    assert r.status_code == 200, r.text
    updated = r.json()["execution_plan"]
    assert updated["effort"] == "high" and updated["tier"] == "S"
    assert "extensionSeconds" not in updated
    # plan edits that violate the contract are rejected as 400 (dict body bypasses pydantic typing)
    r = await client.patch(f"/api/tasks/{task['id']}", json={"execution_plan": {"tier": "Z"}})
    assert r.status_code == 400
