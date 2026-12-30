"""Extension centre tests: MCP server registry, real stdio JSON-RPC handshake and codex config."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import MCPServer, Role, UsageRecord
from app.services import mcp_client, mcp_service
from tests.helpers import create_project, create_team, get_tasks, wait_until

FAKE = str(Path(__file__).resolve().parent / "fake_mcp_server.py")


async def _summary(client):
    r = await client.get("/api/extensions/summary")
    assert r.status_code == 200, r.text
    return r.json()


async def test_extensions_summary_reports_only_real_capabilities(client):
    data = await _summary(client)
    assert data["mcp"]["state"] == "available"
    assert data["mcp"]["supported_transports"] == ["stdio"]
    assert data["skills"]["state"] == "available"
    assert data["skills"]["read_only"] is False
    assert data["skills"]["capabilities"]["install"]["state"] == "available"
    assert data["skills"]["capabilities"]["read"]["state"] == "available"
    assert data["connectors"]["state"] == "available"
    assert "stdio" in data["mcp"]["note"]


async def test_mcp_server_create_check_and_tools_are_real(client):
    source_id = await reviewed_source(client)
    r = await client.post("/api/extensions/mcp/test", json={"source_id": source_id, "command": [sys.executable, FAKE, "ok"], "args": []})
    assert r.status_code == 200, r.text
    probe = r.json()
    assert probe["status"] == "connected", probe
    assert probe["protocol_version"] == "2025-06-18"
    assert probe["server_info"]["name"] == "fake-mcp"
    names = [t["name"] for t in probe["tools"]]
    assert names == ["echo", "add"] or set(names) == {"echo", "add"}
    assert "bad name!" not in names
    assert all(isinstance(t.get("description"), str) for t in probe["tools"])

    r = await client.post("/api/extensions/mcp", json={"source_id": source_id,
        "label": "Fake MCP",
        "command": [sys.executable, FAKE],
        "args": ["ok"],
        "description": "测试用真实 stdio MCP 服务",
    })
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["name"] == "fake-mcp"
    assert created["status"] == "unknown"  # not checked yet: never optimistic
    assert created["tools"] == []

    r = await client.post(f"/api/extensions/mcp/{created['id']}/check")
    assert r.status_code == 200, r.text
    checked = r.json()
    assert checked["status"] == "connected"
    server = checked["server"]
    assert server["status"] == "connected"
    assert server["protocol_version"] == "2025-06-18"
    assert [t["name"] for t in server["tools"]] == ["echo", "add"]
    assert server["last_checked_at"]

    listed = (await client.get("/api/extensions/mcp")).json()
    assert any(s["id"] == created["id"] and s["status"] == "connected" for s in listed["servers"])
    again = await _summary(client)
    assert again["mcp"]["server_count"] == 1
    assert again["mcp"]["connected_count"] == 1

    # a second server with a conflicting name is rejected
    r = await client.post("/api/extensions/mcp", json={"source_id": source_id, "name": "fake-mcp", "label": "dup", "command": [sys.executable]})
    assert r.status_code == 409


async def test_mcp_check_clears_when_launch_changes(client):
    source_id = await reviewed_source(client)
    r = await client.post("/api/extensions/mcp", json={"source_id": source_id,
        "name": "mut-srv", "label": "Mut", "command": [sys.executable, FAKE], "args": ["ok"],
    })
    sid = r.json()["id"]
    r = await client.post(f"/api/extensions/mcp/{sid}/check")
    assert r.json()["status"] == "connected"
    # changing the launch invalidates the handshake: status is reset to unknown and tools cleared
    r = await client.patch(f"/api/extensions/mcp/{sid}", json={"args": ["broken"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "unknown"
    assert body["tools"] == []
    assert "重新连接检查" in body["status_detail"]
    # a broken configuration fails the real check with a redacted error and no fake tools
    r = await client.post(f"/api/extensions/mcp/{sid}/check")
    assert r.json()["status"] == "error"
    assert r.json()["error"]
    assert r.json()["server"]["tools"] == []


async def test_mcp_secret_env_is_not_echoed_and_reaches_server(client):
    source_id = await reviewed_source(client)
    r = await client.post("/api/extensions/mcp", json={"source_id": source_id,
        "name": "secret-srv",
        "label": "Secret server",
        "command": [sys.executable, FAKE, "ok"],
        "env": {"FAKE_TOKEN": "sk-test-secret-value-123456", "MODE": "test"},
    })
    assert r.status_code == 201, r.text
    created = r.json()
    assert "sk-test-secret-value-123456" not in json.dumps(created)
    assert created["env_keys"] == ["FAKE_TOKEN", "MODE"]
    assert created["has_env"] is True

    async with SessionLocal() as db:
        row = await db.get(MCPServer, created["id"])
        stored = dict(row.config.get("env") or {})
        assert stored["FAKE_TOKEN"] != "sk-test-secret-value-123456"
        assert stored["MODE"] == "test"
    r = await client.get(f"/api/extensions/mcp/{created['id']}")
    assert "sk-test-secret-value-123456" not in r.text

    # after check the server report mentions the env was set (proves the value was passed)
    r = await client.post(f"/api/extensions/mcp/{created['id']}/check")
    assert r.status_code == 200, r.text
    descs = {t["name"]: t["description"] for t in r.json()["server"]["tools"]}
    assert "set" in descs["echo"] and "unset" not in descs["echo"]

    # updating env replaces stored values
    r = await client.patch(f"/api/extensions/mcp/{created['id']}", json={"env": {"FAKE_TOKEN": "sk-another-secret-abcdef"}})
    assert r.status_code == 200
    assert "sk-another-secret-abcdef" not in r.text
    async with SessionLocal() as db:
        row = await db.get(MCPServer, created["id"])
        assert set((row.config.get("env") or {}).keys()) == {"FAKE_TOKEN"}
        assert row.config["env"]["FAKE_TOKEN"] != "sk-another-secret-abcdef"

    r = await client.delete(f"/api/extensions/mcp/{created['id']}")
    assert r.status_code == 200
    assert (await client.get(f"/api/extensions/mcp/{created['id']}")).status_code == 404


async def test_mcp_failed_check_reports_error_and_clears_tools(client):
    source_id = await reviewed_source(client)
    r = await client.post("/api/extensions/mcp", json={"source_id": source_id,
        "name": "broken-srv", "label": "Broken", "command": [sys.executable, FAKE], "args": ["broken"],
    })
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    r = await client.post(f"/api/extensions/mcp/{sid}/check")
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "error"
    assert data["checked"] is False
    assert data["server"]["status"] == "error"
    assert data["server"]["tools"] == []
    assert data["server"]["last_error"]
    assert "boom" in data["server"]["last_error"] or "退出" in data["server"]["last_error"]

    # an executable that does not exist is an honest error, not a fake success
    r = await client.post("/api/extensions/mcp", json={"source_id": source_id,
        "name": "nope-srv", "label": "Missing", "command": ["definitely-not-a-real-binary-qf"],
    })
    assert r.status_code == 201
    r = await client.post(f"/api/extensions/mcp/{r.json()['id']}/check")
    assert r.json()["status"] == "error"
    assert "找不到" in r.json()["server"]["last_error"]


async def test_mcp_validation_and_unsupported_transport(client):
    source_id = await reviewed_source(client)
    r = await client.post("/api/extensions/mcp", json={"source_id": source_id, "label": "bad", "command": []})
    assert r.status_code == 422
    r = await client.post("/api/extensions/mcp", json={"source_id": source_id, "name": "BAD NAME", "label": "bad", "command": ["python"]})
    assert r.status_code == 422
    r = await client.post("/api/extensions/mcp", json={"source_id": source_id,
        "name": "http-srv", "label": "HTTP", "transport": "http", "command": ["python", "-m", "x"],
    })
    assert r.status_code == 422
    assert "stdio" in r.json()["detail"]
    r = await client.post("/api/extensions/mcp", json={"source_id": source_id, "label": "no label?"})
    assert r.status_code == 422
    probe = await client.post("/api/extensions/mcp/test", json={"source_id": source_id, "command": [sys.executable, FAKE, "ok"], "env": {"bad key": "1"}})
    assert probe.status_code == 422


async def test_mcp_client_timeout_does_not_hang(client):
    session = mcp_client.StdioSession([sys.executable, FAKE, "hang"], timeout=1.5)
    with pytest.raises(mcp_client.McpClientError) as exc:
        await session.connect_and_list()
    assert exc.value.code == "timeout"
    await session.close()


async def test_mcp_config_filters_by_role_allowed_tools(client):
    source_id = await reviewed_source(client)
    from sqlalchemy import create_engine

    from app.config import get_settings

    r = await client.post("/api/extensions/mcp", json={"source_id": source_id,
        "name": "cfg-srv", "label": "Cfg", "command": [sys.executable, FAKE, "ok"],
        "allowed_tools": ["echo"],
    })
    sid = r.json()["id"]
    checked = await client.post(f"/api/extensions/mcp/{sid}/check")
    assert checked.json()["status"] == "connected"
    role = Role(name="测试角色", title="测试", template_key="developer",
                allowed_tools=["read_files", "mcp:cfg-srv:echo"])
    role.id = 1
    eng = create_engine(get_settings().sync_database_url())
    try:
        with eng.begin() as conn:
            ctx = mcp_service.context_for(conn, role)
            assert any("cfg-srv" in line and "echo" in line and "add" not in line for line in ctx["mcp_servers"])
            cfg = mcp_service.codex_mcp_config(conn, role)
            assert [c["name"] for c in cfg] == ["cfg-srv"]
            assert cfg[0]["command"] == sys.executable
            assert cfg[0]["args"][0] == "-I"
            assert Path(cfg[0]["args"][1]).name == "bridge_main.py"
            assert cfg[0]["args"][2:] == ["0", "cfg-srv", "echo"]
            assert cfg[0]["filtered_tools"] == ["echo"]

            # a role without mcp: entries gets nothing
            role2 = Role(name="x", title="x", template_key="developer", allowed_tools=["read_files"])
            assert mcp_service.context_for(conn, role2) == {}
            assert mcp_service.codex_mcp_config(conn, role2) == []

            # export config is public and never contains secret values
            raw = conn.execute(select(MCPServer).where(MCPServer.id == sid)).first()
            row = MCPServer(**dict(zip([c.name for c in MCPServer.__table__.columns], raw)))
            exported = mcp_service.export_config(row)
            assert exported["codex_toml"].startswith("[mcp_servers.cfg-srv]")
            assert "sk-" not in exported["codex_toml"]
    finally:
        eng.dispose()

    # disabled server: not usable, nothing injected
    await client.patch(f"/api/extensions/mcp/{sid}", json={"enabled": False})
    eng = create_engine(get_settings().sync_database_url())
    try:
        with eng.begin() as conn:
            assert mcp_service.codex_mcp_config(conn, role) == []
            assert "暂不可用" in " ".join(mcp_service.context_for(conn, role)["mcp_servers"])
    finally:
        eng.dispose()


async def test_mcp_prompt_injection_only_uses_usable_servers(client):
    source_id = await reviewed_source(client)
    """Engine context helper injects only enabled + checked servers; unknown/disabled ones are excluded."""
    team = await create_team(client, "MCP 团队", "normal")
    role_id = team["roles"][0]["id"]

    # registered but never checked -> unknown -> must not be injected
    r = await client.post("/api/extensions/mcp", json={"source_id": source_id,
        "name": "prompt-srv", "label": "Prompt", "command": [sys.executable, FAKE, "ok"],
    })
    assert r.status_code == 201, r.text
    checked_id = r.json()["id"]
    await client.post(f"/api/extensions/mcp/{checked_id}/check")
    r = await client.post("/api/extensions/mcp", json={"source_id": source_id,
        "name": "unchecked-srv", "label": "Unchecked", "command": [sys.executable, FAKE, "ok"],
    })
    assert r.status_code == 201

    async with SessionLocal() as db:
        role = await db.get(Role, role_id)
        role.allowed_tools = [*list(role.allowed_tools or []), "mcp:prompt-srv", "mcp:unchecked-srv"]
        await db.commit()
    async with SessionLocal() as db:
        role = await db.get(Role, role_id)
        ctx = client.app_engine._with_mcp_context(role, {"x": 1})
        assert ctx["x"] == 1
        assert ctx["mcp_names"] == ["prompt-srv"]
        assert ctx["mcp_config"]["prompt-srv"]["command"] == sys.executable
        lines = " ".join(ctx["mcp_servers"])
        assert "prompt-srv" in lines
        assert "unchecked-srv（状态：unknown" in lines

    # disabling the checked server removes it from injection
    await client.patch(f"/api/extensions/mcp/{checked_id}", json={"enabled": False})
    async with SessionLocal() as db:
        role = await db.get(Role, role_id)
        ctx = client.app_engine._with_mcp_context(role, {})
        assert "mcp_names" not in ctx
        assert any("prompt-srv（状态：connected，暂不可用）" == line for line in ctx["mcp_servers"])


@pytest.mark.asyncio
async def test_budget_overrun_scope_task_vs_account(client, tmp_path):
    """Task-scoped approval lifts only the task budget; account budget needs scope=account."""
    from app.models import Account, Task

    team = await create_team(client, "预算范围团队", "normal")
    project = await create_project(client, tmp_path, "budget-scope", team["id"])
    dev_role = next(r for r in team["roles"] if r["template_key"] == "developer")
    dev_role_id = dev_role["id"]
    r = await client.post(f"/api/projects/{project['id']}/tasks", json={
        "title": "预算范围任务", "role_id": dev_role_id, "allowed_paths": ["src/"],
        "deliverables": ["src/budget.py"], "budget_limit": 1.0, "max_retries": 0,
    })
    assert r.status_code == 201, r.text
    task_id = r.json()["id"]

    async with SessionLocal() as db:
        role = await db.get(Role, dev_role_id)
        acc = await db.get(Account, role.account_id)
        cfg = dict(acc.config or {})
        cfg["budget_limit"] = 1.0
        acc.config = cfg
        db.add(UsageRecord(project_id=project["id"], task_id=task_id, credits=5.0, source="manual", unit="credits",
                           account_id=acc.id))
        await db.commit()
        account_id = acc.id

    async def _blocked(code: str):
        d = (await client.get(f"/api/tasks/{task_id}")).json()
        return d if d["status"] == "quota_exceeded" and d["error_code"] == code else None

    blocked = await wait_until(lambda: _blocked("budget_exhausted"), timeout=20, desc="任务因预算暂停")
    assert blocked["error_code"] == "budget_exhausted"

    # task-scoped approval releases only the task budget: the account flag must stay unset
    r = await client.post(f"/api/tasks/{task_id}/budget-overrun", json={"approved": True, "note": "仅本任务"})
    assert r.status_code == 200, r.text
    async with SessionLocal() as db:
        acc = await db.get(Account, account_id)
        assert not (acc.config or {}).get("budget_overrun_approved")
        task_row = await db.get(Task, task_id)
        assert (task_row.audit_report or {}).get("budget_overrun_scope") == "task"
        assert (task_row.audit_report or {}).get("budget_overrun_approved") is True

    # the task-scoped approval must NOT lift the account budget: a fresh task on the same
    # account is still blocked by the account cap (the account flag is the only way to lift it)
    async with SessionLocal() as db:
        second = Task(project_id=project["id"], title="账号预算拦截任务", role_id=dev_role_id,
                      allowed_paths=["src/"], deliverables=["src/second.py"], budget_limit=None,
                      max_retries=0, status="pending")
        db.add(second)
        await db.commit()
        await db.refresh(second)
        acc2 = await db.get(Account, account_id)
        # the account cap is still in force (configure it here so the check is self-contained)
        acc2.config = {**(acc2.config or {}), "budget_limit": 1.0}
        await db.commit()
        block = await client.app_engine._budget_block(db, second, acc2)
        assert block is not None and block[0] == "account_budget_exhausted", block
        # lifting requires the account flag (scope=account)
        acc2.config = {**(acc2.config or {}), "budget_overrun_approved": True}
        await db.commit()
        assert await client.app_engine._budget_block(db, second, acc2) is None
        # restore so the remaining assertions observe the pre-account-approval state
        acc2.config = {**(acc2.config or {}), "budget_overrun_approved": False}
        await db.commit()

    # account-scoped approval marks the account (and is what lifts the account budget)
    r = await client.post(f"/api/tasks/{task_id}/budget-overrun", json={"approved": True, "scope": "account"})
    assert r.status_code == 200, r.text
    async with SessionLocal() as db:
        acc = await db.get(Account, account_id)
        assert (acc.config or {}).get("budget_overrun_approved") is True
        task_row = await db.get(Task, task_id)
        assert (task_row.audit_report or {}).get("budget_overrun_scope") == "account"

    # invalid scope is rejected explicitly
    r = await client.post(f"/api/tasks/{task_id}/budget-overrun", json={"approved": True, "scope": "everything"})
    assert r.status_code == 400

async def reviewed_source(client):
    r = await client.post("/api/security/sources", json={"name": "fixture", "kind": "mcp"})
    sid = r.json()["id"]
    assert (await client.post(f"/api/security/sources/{sid}/approve")).status_code == 200
    return sid


async def test_mcp_untrusted_never_launches(client, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected launch")
    monkeypatch.setattr("app.services.mcp_service._resolve_launcher", forbidden)
    body = {"command": [sys.executable, FAKE], "label": "Probe"}
    base = "/api/extensions/mcp"
    assert (await client.post(base, json=body)).status_code == 403
    assert (await client.post(base + "/test", json=body)).status_code == 403
    source = await reviewed_source(client)
    body["source_id"] = source
    sid = (await client.post(base, json=body)).json()["id"]
    assert (await client.patch(f"{base}/{sid}", json={"source_id": None})).status_code == 403
    await client.post(f"/api/security/sources/{source}/disable")
    assert (await client.post(f"{base}/{sid}/check")).status_code == 400
    assert (await client.post(base + "/test", json=body)).status_code == 400
