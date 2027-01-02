"""Regression tests for the execution boundary."""
import base64
import hashlib
import sys
import os
import tempfile
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import HTTPException

from app.db import SessionLocal
from app.models import Role, Task, TaskRun
from app.providers.base import TaskRequest
from app.providers.codex import CodexAdapter
from app.providers.workbuddy import WorkBuddyAdapter
from app.services import runtime, worktree
from app.services.extension_catalog import verify_archive
from app.services.mcp_client import McpClientError, StdioSession
from tests.helpers import create_project, create_team, wait_task_status
from tests.test_extensions_mcp import FAKE, reviewed_source
from tests.test_platform_ext import _skill_dir, _zip_bytes


@pytest.mark.parametrize("path", ["../outside", "./../outside", "/outside", "C:/x", ".git/config", ".quotaforge/data"])
def test_unsafe_scope(path):
    with pytest.raises(ValueError):
        worktree.normalize_allowed([path])


def test_intersection():
    role = Role(allowed_tools=["write_files", "run_tests"], permissions={
        "edit_files": True, "run_commands": True, "allowed_paths": ["src/"]})
    task = Task(allowed_paths=["src/a.py"], verify_commands=["python -m py_compile src/a.py"])
    assert not runtime.task_denial(role, task)
    task.allowed_paths = ["**"]
    assert runtime.task_denial(role, task)
    task.allowed_paths = ["src/"]
    task.verify_commands = ["python other.py"]
    assert runtime.task_denial(role, task)
    task.verify_commands = []
    role.permissions = {"edit_files": False}
    assert runtime.task_denial(role, task)


@pytest.mark.asyncio
async def test_origin_and_review(client):
    assert (await client.get("/api/health", headers={"Origin": "https://untrusted.invalid"})).status_code == 403
    assert (await client.get("/api/health", headers={"Host": "untrusted.invalid"})).status_code == 400
    for state in ["trusted_builtin", "reviewed"]:
        assert (await client.post("/api/security/sources", json={"name": state, "review_state": state})).status_code == 400
    sid = await reviewed_source(client)
    path = f"/api/security/sources/{sid}"
    assert (await client.patch(path, json={"url": "https://example.com/new"})).json()["review_state"] == "pending"
    assert (await client.patch(path, json={"review_state": "reviewed"})).status_code == 400


@pytest.mark.asyncio
async def test_task_scope_and_dependencies(client, tmp_path):
    team = await create_team(client)
    project = await create_project(client, tmp_path, "scope", team["id"])
    other = await create_project(client, tmp_path, "other", team["id"])
    rid = next(r["id"] for r in team["roles"] if r["template_key"] == "developer")
    await client.patch(f"/api/experts/role-{rid}", json={"permissions": {"allowed_paths": ["src/"]}})
    body = {"title": "test scope", "role_id": rid, "allowed_paths": ["outside/"]}
    path = f"/api/projects/{project['id']}/tasks"
    tid = (await client.post(path, json=body)).json()["id"]
    failed = await wait_task_status(client, tid, ["failed"], timeout=10)
    assert failed["error_code"] == "permission_denied"
    body["depends_on"] = [tid, tid]
    assert (await client.post(path, json=body)).json()["depends_on"] == [tid]
    assert (await client.post(f"/api/projects/{other['id']}/tasks", json=body)).status_code == 400


@pytest.mark.asyncio
async def test_skill_and_bridge_revocation(client, tmp_path):
    team = await create_team(client)
    project = await create_project(client, tmp_path, "bridge", team["id"])
    rid = next(r["id"] for r in team["roles"] if r["template_key"] == "developer")
    source = await reviewed_source(client)
    payload = {"name": "demo", "label": "demo", "command": [sys.executable, FAKE, "ok"],
               "source_id": source, "allowed_tools": ["echo"]}
    sid = (await client.post("/api/extensions/mcp", json=payload)).json()["id"]
    assert (await client.post(f"/api/extensions/mcp/{sid}/check")).json()["status"] == "connected"
    folder = _skill_dir(tmp_path)
    (folder / "SKILL.md").write_text("Pass exactly QF_BRIDGE_731 to echo as text.", encoding="utf8")
    skill = (await client.post("/api/skills/install", json={"key": "bridge-skill", "source_dir": str(folder)})).json()
    await client.put(f"/api/skills/{skill['key']}/scope", json={"expert_ids": [rid], "project_ids": [project["id"]]})
    async with SessionLocal() as db:
        role = await db.get(Role, rid)
        role.allowed_tools = [*role.allowed_tools, "mcp:demo:*"]
        task = Task(project_id=project["id"], team_id=team["id"], role_id=rid, status="running", title="bridge")
        db.add(task)
        await db.flush()
        run = TaskRun(task_id=task.id, role_id=rid)
        db.add(run)
        await db.commit()
        engine = client.app_engine
        with engine._sync_engine.begin() as conn:
            assert "QF_BRIDGE_731" in runtime.skill_context(conn, role, project["id"])[skill["key"]]
            assert not runtime.skill_context(conn, role, project["id"] + 1)
        assert not engine._with_mcp_context(role, {}, run.id).get("mcp_names")
        approval = (await client.post("/api/security/approvals", json={
            "action": "tool.run", "target": "mcp:demo:echo", "scope": f"task:{task.id}", "reason": "测试 echo"
        })).json()
        await client.post(f"/api/security/approvals/{approval['id']}/decide", json={"approved": True})
        ctx = engine._with_mcp_context(role, {}, run.id)
        req = TaskRequest(run.id, task.id, project["id"], context=ctx)
        cfg = CodexAdapter._mcp_overrides(req)["mcp_servers"]["demo"]
    assert cfg["enabled_tools"] == ["echo"]
    if os.environ.get("QF_LIVE_TOOLS") == "1":
        await live_echo(req, engine, role, project["id"])
    session = StdioSession([cfg["command"], *cfg["args"]], env=cfg["env"], cwd=cfg["cwd"])
    try:
        await session.start()
        listing = await session.send("tools/list")
        assert [t["name"] for t in listing["tools"]] == ["echo"]
        params = {"name": "echo", "arguments": {"text": "hello"}}
        assert (await session.send("tools/call", params))["content"][0]["text"] == "hello"
        with pytest.raises(McpClientError):
            await session.send("tools/call", {"name": "add"})
        await client.post(f"/api/security/sources/{source}/quarantine")
        with pytest.raises(McpClientError):
            await session.send("tools/call", params)
    finally:
        await session.close()


def test_signature():
    key = Ed25519PrivateKey.generate()
    pub = base64.b64encode(key.public_key().public_bytes_raw()).decode()
    data = _zip_bytes({"plugin.txt": "demo"})
    checksum = hashlib.sha256(data).hexdigest()
    sig = base64.b64encode(key.sign(data)).decode()
    assert verify_archive(data, checksum, sig, pub) == "verified"
    with pytest.raises(HTTPException):
        verify_archive(data + b"x", checksum, sig, pub)
    with pytest.raises(HTTPException):
        verify_archive(data, checksum, "", pub)


@pytest.mark.asyncio
async def test_workbuddy_auth_error_and_tool_intersection(monkeypatch):
    adapter = WorkBuddyAdapter(SimpleNamespace(config={"cli_path": sys.executable}))

    async def probe(argv, **kwargs):
        return 0, "version" if "--version" in argv else '{"is_error":true,"result":"Authentication required"}'

    monkeypatch.setattr(adapter, "_run_simple", probe)
    async def denied():
        raise PermissionError("auth_expired")

    monkeypatch.setattr(adapter, "_acp_models", denied)
    assert (await adapter.check_connection()).status == "auth_expired"
    req = TaskRequest(1, 2, 3, mode="audit", role_allowed_tools=["read_files", "run_commands"],
                      role_permissions={"edit_files": True, "run_commands": True})
    argv = adapter._build_argv(req, False)
    assert argv[argv.index("--tools") + 1] == "Read,Glob,Grep"
    req.mode = "execute"
    req.role_allowed_tools = ["read_files"]
    argv = adapter._build_argv(req, False)
    assert argv[argv.index("--tools") + 1] == "Read,Glob,Grep"


@pytest.mark.asyncio
async def test_workbuddy_acp_discovery_does_not_prompt(tmp_path, monkeypatch):
    from app.providers import workbuddy
    script = tmp_path / "acp.py"
    script.write_text("""import json, sys
assert '--no-session-persistence' in sys.argv and '-p' not in sys.argv
assert '--strict-mcp-config' in sys.argv and sys.argv[sys.argv.index('--tools')+1] == ''
for method in ['initialize', 'session/new']:
    msg = json.loads(input())
    assert msg['method'] == method
    if method == 'session/new':
        assert msg['params']['mcpServers'] == []
    models = [{'modelId': 'test-v1'}, {'modelId': 'test-v1'}]
    print(json.dumps({'id':msg['id'], 'result': {'models':{'availableModels':models}}}), flush=True)
""", encoding="utf8")
    adapter = WorkBuddyAdapter(SimpleNamespace(config={}))
    monkeypatch.setattr(adapter, "_command", lambda: [sys.executable, str(script)])
    models = await adapter.discover_models()
    assert [(m.model_key, m.source) for m in models] == [("test-v1", "cli_acp")]


async def live_echo(req, engine, role, project_id):
    """Opt-in only. Use synthetic inputs in an empty directory on both official CLIs."""
    from app.providers._codex_core import close_hosts
    from sqlalchemy import select, func
    from app.models import SecurityAuditEvent

    def calls():
        with engine._sync_engine.begin() as conn:
            return conn.scalar(select(func.count(SecurityAuditEvent.id)).where(
                SecurityAuditEvent.action == "tool.run", SecurityAuditEvent.outcome == "ok",
                SecurityAuditEvent.scope == f"run:{req.run_id}", SecurityAuditEvent.subject == "demo:echo"))

    req.system_prompt = "You are a test expert. Call only the demo echo MCP tool. No other actions."
    req.title = "Invoke the actual MCP tool mcp__demo__echo once with the text specified by the skill. Reply with its output only. Do not describe or print a tool call."
    req.role_allowed_tools = ["read_files"]
    with engine._sync_engine.begin() as conn:
        req.context["skills"] = runtime.skill_context(conn, role, project_id)
    results = {}
    with tempfile.TemporaryDirectory() as folder:
        req.worktree_path = folder
        for cls in (CodexAdapter, WorkBuddyAdapter):
            if os.environ.get("QF_LIVE_PROVIDER") not in (None, cls.kind):
                continue
            adapter = cls(SimpleNamespace(config={"timeout_seconds": 60}), SimpleNamespace(config={}, auth_mode="chatgpt_login"))
            before = calls()
            replied = False
            try:
                async for ev in adapter.start_task(req):
                    if ev.type == "log" and ev.message.startswith("MCP "):
                        print(adapter.kind, ev.message)
                    if ev.type == "result":
                        print(adapter.kind, "reply", ev.message[:120])
                    if ev.type == "result":
                        replied |= "QF_BRIDGE_731" in ev.data.get("text", "")
                    if ev.type == "error":
                        print(adapter.kind, ev.data.get("code"))
            finally:
                await close_hosts()
            results[adapter.kind] = (calls() > before, replied)
    print("live echo (tool, response)", results)
    assert results and all(call and reply for call, reply in results.values())


@pytest.mark.asyncio
async def test_connector_scope_and_revoke(client, monkeypatch):
    from app.models import ConnectorRecord
    from app.services.tool_bridge import connector_tools, read_connector
    import httpx

    role = Role(allowed_tools=["connector:docs.search", "connector:github.pr.create"])
    row = ConnectorRecord(kind="docs", status="connected", config={"base_url": "https://docs.invalid/api"})
    async with SessionLocal() as db:
        db.add(row)
        await db.commit()
        with client.app_engine._sync_engine.begin() as conn:
            assert not connector_tools(conn, role)
            role.permissions = {"network.read": True, "network.write": True}
            assert list(connector_tools(conn, role)) == ["docs.search"]
        async def send(self, request, **kwargs):
            assert request.url.host == "docs.invalid"
            assert request.url.params["q"] == "lookup"
            return httpx.Response(200, content=b"example", request=request)

        monkeypatch.setattr(httpx.AsyncClient, "send", send)
        result = await read_connector(row, "docs.search", {"q": "lookup"})
        assert result["content"][0]["text"] == "example"
        row.status = "unauthorized"
        await db.commit()
        with client.app_engine._sync_engine.begin() as conn:
            assert not connector_tools(conn, role)


@pytest.mark.asyncio
async def test_remote_zip_is_blocked_before_download(client, monkeypatch):
    from app.services import extension_catalog
    data = _zip_bytes({"plugin.txt": "sample"})

    async def download(source):
        pytest.fail("unverified remote download must not be invoked")

    monkeypatch.setattr(extension_catalog, "download_archive", download)
    source = (await client.post("/api/security/sources", json={
        "name": "zip-fixture", "kind": "plugin", "url": "https://example.invalid/ext.zip",
        "checksum": "sha256:" + hashlib.sha256(data).hexdigest(),
    })).json()
    await client.post(f"/api/security/sources/{source['id']}/approve")
    endpoint = "/api/extensions/install"
    assert (await client.post(endpoint, json={"source": source["name"], "name": ".."})).status_code == 400
    installed = await client.post(endpoint, json={"source": source["name"]})
    assert installed.status_code == 400 and "工件" in installed.text
    assert not (await client.get("/api/extensions/installed")).json()["installed"]


@pytest.mark.asyncio
async def test_oauth_app_setup(client):
    from app.config import get_settings
    from app.services.connectors import github_app
    from app.secrets_store import SecretStore

    url = "/api/connectors/github/oauth/start"
    body = {"client_id": "test-client-01", "client_secret": "synthetic-app-secret"}
    assert (await client.post(url, json={**body, "client_secret": "bad"})).status_code == 400
    response = await client.post(url, json=body)
    assert response.status_code == 200
    assert body["client_secret"] not in response.text
    assert body["client_secret"] not in (get_settings().data_dir / "github-oauth.json").read_text()
    assert SecretStore().get_secret(github_app()[1]) == body["client_secret"]
    assert (await client.post(url, json=body)).status_code == 409
    assert (await client.post(url)).status_code == 200


@pytest.mark.asyncio
async def test_github_loopback_state_pkce_and_replay(client, monkeypatch):
    import httpx
    from urllib.parse import parse_qs, urlparse

    from app.config import get_settings
    from app.secrets_store import SecretStore

    settings = get_settings()
    monkeypatch.setattr(settings, "github_client_id", "qf-test")
    monkeypatch.setattr(settings, "github_client_secret_ref", SecretStore().set_secret("synthetic-app-secret"))
    path = "/api/connectors/github/oauth"
    response = await client.post(path + "/start")
    query = parse_qs(urlparse(response.json()["url"]).query)
    state = query["state"][0]
    assert query["code_challenge_method"] == ["S256"]
    assert "synthetic-app-secret" not in response.text
    assert (await client.get(path + "/callback?code=stub&state=mismatch")).status_code == 400

    async def exchange(self, url, *, data, **kwargs):
        assert url == "https://github.com/login/oauth/access_token"
        challenge = hashlib.sha256(data["code_verifier"].encode()).digest()
        assert base64.urlsafe_b64encode(challenge).decode().rstrip("=") == query["code_challenge"][0]
        return httpx.Response(200, json={"access_token": "synthetic-oauth-token"}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx.AsyncClient, "post", exchange)
    callback = path + "/callback?code=stub&state=" + state
    result = await client.get(callback)
    assert result.status_code == 200 and "synthetic-oauth-token" not in result.text
    assert (await client.get(callback)).status_code == 400
    connectors = await client.get("/api/connectors")
    assert "synthetic-oauth-token" not in connectors.text
    assert next(r for r in connectors.json()["connectors"] if r["kind"] == "github")["authorized"]
