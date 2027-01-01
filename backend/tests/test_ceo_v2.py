"""Desktop ASGI owner and signed client; isolated Git and no model network calls."""
import asyncio
import hashlib
from pathlib import Path
from app.services import git_ops
import json
import secrets
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import select

from app import ceo
from app.db import SessionLocal
from app.desktop_session import protect
from app.main import create_app
from app.models import Account, ModelRecord, Provider, Role, RoleVersion, Task, TaskRun
from app.providers.base import ProviderEvent
from app.services import engine
from app.services.bridge_evidence import audit_details, public_text, tool_metadata
from tests.helpers import create_project, create_team, wait_until


@asynccontextmanager
async def paired(client, project, **options):
    owner_token = secrets.token_hex(32)
    private = Ed25519PrivateKey.generate()
    app = create_app()
    app.state.engine = client.app_engine
    protect(app, owner_token, 36473, SimpleNamespace(set_password=lambda *a: None))
    target = "127.0.0.1:36473"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://" + target) as http:
        owner_path = "/api/desktop/ceo"
        assert (await http.post(owner_path, json={"action": "status"})).status_code == 403

        async def owner(action, **kwargs):
            return await http.post(owner_path, headers={"x-qf-desktop": owner_token}, json=dict(action=action, **kwargs))

        challenge = (await owner("challenge")).json()["challenge"]
        raw = private.public_key().public_bytes_raw()
        proof = private.sign(ceo.PAIR_DOMAIN + (target+"\n"+challenge).encode()).hex()
        paired = await owner("pair", public=raw.hex(), minutes=10, persistent=False,
                             fingerprint=hashlib.sha256(raw).hexdigest(), proof=proof,
                             edits=options.pop("edits", []), profiles=options.pop("profiles", []),
                             project=project["id"], team=project["team_id"], **options)
        assert paired.status_code == 200, paired.text

        async def call(op, *args, code=200, signer=private, **changes):
            data = dict(grant=paired.json()["id"], target=target, project=project["id"], team=project["team_id"],
                        time=int(time.time()), nonce=secrets.token_hex(16), op=op, args=list(map(str, args)))
            data.update(changes)
            body = ceo.canonical(data)
            signature = signer.sign(ceo.DOMAIN + body).hex()
            result = await http.post(ceo.ROUTE, headers={"x-qf-ceo": signature}, content=body)
            assert result.status_code == code, (op, result.text)
            return result.json()

        try:
            yield call, owner
        finally:
            await owner("revoke")


@pytest.mark.asyncio
async def test_pair_scope_and_versions(client, project_tmp, monkeypatch):
    team = await create_team(client, "pilot")
    project = await create_project(client, project_tmp, "pilot", team["id"])
    role = team["roles"][0]
    async with paired(client, project, pairs=[[role["account_id"], role["model_id"]]],
                      ops=["models", "roles", "tasks", "bind", "prompt", "draft", "reassign", "schedule", "adjust",
                           "status", "team_create"]) as (call, owner):
        nonce = secrets.token_hex(16)
        assert len(await call("roles", nonce=nonce)) == 6
        await call("roles", nonce=nonce, code=403)
        await call("roles", time=0, code=403)
        await call("roles", target="127.0.0.1:8765", code=403)
        await call("roles", signer=Ed25519PrivateKey.generate(), code=403)
        await call("tasks", project=project["id"]+1, code=403)
        for op in ("credentials", "file", "execute", "merge", "release", "budget-overrun", "delete"):
            await call(op, code=403)
        assert len(await call("models")) == 1
        rid = role["id"]
        await call("bind", rid, 1, role["account_id"], 99999, code=403)
        assert (await call("bind", rid, 1, role["account_id"], role["model_id"]))["version"] == 2
        await call("prompt", rid, 1, "stale", code=403)
        assert (await call("prompt", rid, 2, "Review only scoped files"))["version"] == 3
        async with SessionLocal() as db:
            versions = list(await db.scalars(select(RoleVersion).where(RoleVersion.role_id == rid).order_by(RoleVersion.version)))
            assert len(versions) == 3 and versions[-1].snapshot["system_prompt"] == "Review only scoped files"
        created = await call("team_create", "隔离团队")
        assert not created["bound"]
        await call("draft", rid, "测试", "Write", "../escape.py", code=403)
        draft = await call("draft", rid, "生成文档", "Write docs", "docs/a.md", "docs/b.md")
        t = draft["task"]
        assert (await call("status", t))["status"] == "draft"
        await call("reassign", t, team["roles"][1]["id"])
        v = (await call("schedule", t))["version"]
        await call("adjust", t, v, 7)
        assert (await call("schedule", t))["nodes"][0]["priority"] == 7
        async with SessionLocal() as db:
            task = await db.get(Task, t)
            task.status = "running"
            await db.commit()
        await call("prompt", rid, 3, "must not mutate", code=403)
        assert (await owner("revoke")).status_code == 200
        await call("tasks", code=403)
    async with paired(client, project, pairs=[], ops=["roles"]) as (call, owner):
        later = time.time() + 1000
        monkeypatch.setattr(ceo, "time", SimpleNamespace(time=lambda: later, monotonic=time.monotonic))
        await call("roles", time=int(later), code=403)


@pytest.mark.asyncio
async def test_revoke_in_flight_rolls_back(client, project_tmp, monkeypatch):
    team = await create_team(client, "revocation")
    p = await create_project(client, project_tmp, "revocation", team["id"])
    started, resume = asyncio.Event(), asyncio.Event()
    original = ceo.business

    async def delayed(*args):
        result = await original(*args)
        started.set()
        await resume.wait()
        return result

    monkeypatch.setattr(ceo, "business", delayed)
    async with paired(client, p, pairs=[], ops=["draft", "tasks"]) as (call, owner):
        pending = asyncio.create_task(call("draft", team["roles"][0]["id"], "文档", "Write", "docs/a.md", code=403))
        await asyncio.wait_for(started.wait(), 5)
        revoke = asyncio.create_task(owner("revoke"))
        await asyncio.sleep(0)
        resume.set()
        await asyncio.gather(pending, revoke)
        await call("tasks", code=403)
        async with SessionLocal() as db:
            assert not await db.scalar(select(Task.id).where(Task.project_id == p["id"]))


@pytest.mark.asyncio
@pytest.mark.parametrize("critical,edit", [(True, None), (False, None), (False, "pass"), (False, "fail")])
async def test_two_file_security_gate(client, project_tmp, monkeypatch, critical, edit):
    calls = []

    class Stub:
        async def start_task(self, req):
            assert not req.role_allowed_tools and not req.session_id
            calls.append(req.template_key)
            if req.mode == "execute":
                text = json.dumps({"src/a.py": "a = 1", "src/b.py": "b = 2"})
                if edit:
                    assert "ORIGINAL" in req.description
                    text = json.dumps({"backend/src/a.py": "a = 1" if edit == "pass" else "a = 9",
                                       "frontend/src/b.ts": "export const b = 2"})
            else:
                issues = [{"severity": "critical", "file": "src/a.py", "message": "缺少边界检查",
                           "advice": "增加范围校验"}] if critical else []
                text = json.dumps({"verdict": "pass", "summary": "已完成检查", "issues": issues})
            yield ProviderEvent("usage", data={"tokens_in": 42, "tokens_out": 7, "cache_read_input_tokens": 30,
                                             "source":"provider_reported", "credits_reported":False})
            yield ProviderEvent("result", data={"text": text})

    monkeypatch.setattr(engine, "build_adapter", lambda *a: Stub())
    monkeypatch.setattr(client.app_engine, "_should_sync_quota", lambda *a: False)
    team = await create_team(client, "review")
    p = await create_project(client, project_tmp, "gate-" + str(critical) + str(edit), team["id"])
    root = Path(p["path"])
    if edit:
        for directory in ("backend/src", "frontend/src", "tests"):
            (root/directory).mkdir(exist_ok=True, parents=True)
        (root/"backend/src/a.py").write_text("a = 0 # ORIGINAL")
        (root/"frontend/src/b.ts").write_text("export const b = 0")
        (root/"tests/qf_verify.py").write_text(
            "import ast, pathlib, unittest\n"
            "class Contract(unittest.TestCase):\n"
            " def test_combined(self):\n"
            "  a=ast.literal_eval(pathlib.Path('backend/src/a.py').read_text().split('=')[1])\n"
            "  b=int(pathlib.Path('frontend/src/b.ts').read_text().split('=')[1])\n"
            "  self.assertEqual(a+b,3)\n"
            "unittest.main()\n")
        await git_ops.commit_all(str(root), "owner approved contract")
    edits = ["backend/src/a.py", "frontend/src/b.ts"] if edit else []
    response = await client.post(f"/api/teams/{team['id']}/roles", json={
        "template_key": "security_engineer", "name": "安全", "system_prompt": "Audit only"})
    assert response.status_code == 201 and response.json()["template_key"] == "security_engineer"
    async with SessionLocal() as db:
        provider = Provider(kind="workbuddy", name="isolated", display_name="Fixture")
        db.add(provider)
        await db.flush()
        account = Account(provider_id=provider.id, label="fixture", auth_mode="cli_login", status="active")
        model = ModelRecord(provider_id=provider.id, model_key="deepseek-stub", display_name="stub",
                            supports_tools=True, capabilities=["repo_edit", "review", "chat"])
        db.add_all([account, model])
        await db.flush()
        for r in await db.scalars(select(Role).where(Role.team_id == team["id"])):
            r.account_id, r.provider_id, r.model_id = account.id, provider.id, model.id
            if r.template_key == "developer":
                dev = r.id
        await db.commit()
    async with paired(client, p, pairs=[[account.id, model.id]], taskLimit=1, requestLimit=3,
                      edits=edits, profiles=["python-project"] if edit else [],
                      ops=["draft", "repair", "stop", "card", "schedule", "execute", "evidence", "usage", "events", "status"]) as (call, owner):
        card = dict(role=dev, title="新增模块", goal="Add modules", plan="Write two modules. " * 20,
                    nonGoals="No network", tests=["Check diff"], files=["src/a.py", "src/b.py"], dependencies=[])
        await call("card", json.dumps(dict(card, dependencies=[999999])), code=403)
        if edit:
            card.update(files=edits, edit=edits, verify=["python-project"])
            for change in (dict(verify=["python evil.py"]), dict(edit=[]), dict(edit=["backend/other.py"]),
                           dict(files=["/etc/passwd"]), dict(files=["backend/../bad.py"]), dict(verify=[])):
                await call("card", json.dumps(dict(card, **change)), code=403)
        draft = await call("card", json.dumps(card))
        t = draft["task"]
        version = (await call("schedule", t))["version"]
        await call("execute", t, draft["plan"], "bad", code=403)
        if edit:
            baseline = (root/"backend/src/a.py").read_bytes()
            (root/"backend/src/a.py").write_text("a = 4")
            await call("execute", t, draft["plan"], version, code=403)
            (root/"backend/src/a.py").write_bytes(baseline)
            assert not calls
        await call("execute", t, draft["plan"], version)

        async def done():
            state = await call("status", t)
            return state if state["status"] in ("failed", "awaiting_approval") else None

        result = await wait_until(done, timeout=15, desc="security review")
        evidence = await call("evidence", t)
        if edit:
            assert "ORIGINAL" in (root/"backend/src/a.py").read_text()
            assert evidence["verification"]["functional_tests"] == ("passed" if edit == "pass" else "failed"), evidence
            assert evidence["verification"]["results"][1]["exit_code"] == (0 if edit == "pass" else 1)
            if edit == "fail":
                assert calls == ["developer"] and result["status"] == "failed"
                assert (await client.post(f"/api/tasks/{t}/approve")).status_code == 409
            else:
                assert calls == ["developer", "security_engineer", "reviewer"]
                assert len(evidence["artifacts"]) == 2
                assert (await client.post(f"/api/tasks/{t}/approve")).status_code == 200
                assert (root/"backend/src/a.py").read_text() == "a = 1"
            await owner("revoke")
            await call("status", t, code=403)
            return
        assert calls == ["developer", "security_engineer"] + ([] if critical else ["reviewer"]), evidence
        assert result["status"] == ("failed" if critical else "awaiting_approval")
        assert not result["merged"] and evidence["verified_real_commands"]
        assert evidence["verification"]["functional_tests"] == "not_run"
        assert evidence["verification"]["results"][0]["exit_code"] == 0
        assert len(evidence["artifacts"]) == 2
        if critical:
            assert evidence["findings"][0]["advice"] == "增加范围校验"
            assert evidence["verdict"] == "rework"
            async with asyncio.timeout(5):
                while t in client.app_engine._active:
                    await asyncio.sleep(.01)
            replacement = await call("repair", t, "Check bounds")
            await call("repair", t, "Repeat", code=403)
            assert (await call("stop", replacement["task"]))["status"] == "cancelled"
        else:
            async with SessionLocal() as db:
                worktree = (await db.get(Task, t)).worktree_path
            (Path(worktree) / "src/a.py").write_text("a = 3", encoding="utf8")
            await git_ops.commit_all(worktree, "post-review modification")
            assert (await client.post(f"/api/tasks/{t}/approve")).status_code == 403
        assert await call("events", t)
        usage = await call("usage", t)
        assert len(usage) == len(calls)
        assert usage[0]["metrics"]["cache_read_input_tokens"] == 30 and usage[0]["credits"] is None
        assert usage[0]["basis"] == "reported" and usage[0]["tokens_in"] == 42
        await owner("revoke")
        await call("evidence", t, code=403)


@pytest.mark.asyncio
async def test_unused_vs_referenced_team(client, project_tmp):
    free = await create_team(client, "unused")
    assert (await client.delete(f"/api/teams/{free['id']}")).status_code == 200
    team = await create_team(client, "bound")
    await create_project(client, project_tmp, "keep-bound", team["id"])
    assert (await client.delete(f"/api/teams/{team['id']}")).status_code == 409
    assert len((await client.get(f"/api/teams/{team['id']}")).json()["roles"]) == 6


@pytest.mark.asyncio
async def test_existing_outside_file(client, project_tmp):
    team = await create_team(client, "outside")
    p = await create_project(client, project_tmp, "outside", team["id"])
    role = next(r for r in team["roles"] if r["template_key"] == "developer")
    from pathlib import Path
    existing = Path(p["path"]) / "README.md"
    existing.write_text("must not qualify", encoding="utf8")
    response = await client.post(f"/api/projects/{p['id']}/tasks", json={
        "role_id": role["id"], "title": "out", "allowed_paths": ["src/"], "deliverables": ["README.md"]})
    assert response.status_code == 201
    t = response.json()["id"]

    async def failed():
        row = (await client.get(f"/api/tasks/{t}")).json()
        return row if row["status"] == "failed" else None

    assert (await wait_until(failed, timeout=8, desc="scope"))["error_code"] == "permission_denied"
    async with SessionLocal() as db:
        assert not await db.scalar(select(TaskRun.id).where(TaskRun.task_id == t))


def test_public_evidence():
    for value in ("Authorization: Basic abc", "Bearer xyz", "secret=value", "token: abc", "x"*50000,
                  "C:\\Users\\owner", "/private/data", "口令 token", "密钥", "ＴＯＫＥＮ＝leak"):
        assert public_text(value) is None
    task = SimpleNamespace(allowed_paths=["src/"], audit_report={"summary": "检查完成", "issues": [
        {"severity": "critical", "file": "docs/o.md", "message": "secret=bad"},
        {"file": "/etc/passwd"}, {"file": "src/a.py", "message": "缺少边界检查"}]})
    details = audit_details(task)
    assert [x["path"] for x in details["findings"]] == [None, None, "src/a.py"]
    assert details["findings"][0]["message"] is None and details["summary"] == "检查完成"
    assert details["verification"]["state"] == "not_run"
    task.test_report = {"commands": [{"exit_code": 2, "passed": False, "output": "secret=abc"}]}
    verification = audit_details(task)["verification"]
    assert verification["state"] == "failed" and "secret" not in str(verification)
    assert engine.parse_audit_verdict('{"verdict":"pass","issues":[{"severity":"unknown"}]}', strict=True) is None
    event = SimpleNamespace(type="tool", payload={"tool": "Read", "input": "private", "output": "private"})
    assert tool_metadata(event) == {"tool": "Read", "exit_code": None, "is_error": None}


@pytest.mark.parametrize(("mode", "support"), [("audit", True), ("audit", False), ("execute", True)])
async def test_codex_one_shot_thread(monkeypatch, tmp_path, mode, support):
    from pathlib import Path
    from app.providers import codex
    from app.providers.base import TaskRequest
    requests = []

    class Process:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def probe(args, cwd, env):
        assert mode == "audit" and args[1:4] == ["app-server", "generate-json-schema", "--out"]
        assert "CODEX_API_KEY" not in env and env["CODEX_HOME"] == cwd
        out = Path(args[-1]) / "v2"
        out.mkdir()
        properties = {"ephemeral": {"type": ["boolean", "null"]}} if support else {}
        (out / "ThreadStartParams.json").write_text(json.dumps({"properties": properties}))
        return Process()

    class Stream:
        cancel_requested = False
        closed = False

        async def open_stream(self, token):
            return self

        async def request(self, method, params, timeout):
            requests.append((method, params))
            return {"thread": {"id": "fixture"}, "turn": {"id": "one"}}

        async def events(self, timeout):
            yield {"method": "thread/tokenUsage/updated", "params": {"tokenUsage": {"last": {"inputTokens": 17}}}}
            yield {"method": "turn/completed", "params": {"turn": {"id": "one", "status": "completed"}}}

        def close(self):
            self.closed = True

    stream = Stream()
    monkeypatch.setattr(codex, "get_host", lambda *_: stream)
    monkeypatch.setattr(codex, "spawn_cli", probe)
    adapter = codex.CodexAdapter(SimpleNamespace(config={}))
    req = TaskRequest(1, 2, 3, mode=mode, worktree_path=str(tmp_path))
    events = [e async for e in adapter._run_appserver(req, False)]
    assert requests[0][0] == "thread/start"
    assert ("ephemeral" in requests[0][1]) == (mode == "audit" and support)
    assert stream.closed and "fixture" not in codex._ACTIVE_RUNS
    assert any(e.type == "usage" and e.data["tokens_in"] == 17 for e in events)


@pytest.mark.asyncio
async def test_loopback_cli_isolated_vault(client, project_tmp, monkeypatch, capsys):
    import sys
    from types import SimpleNamespace
    from tests.test_dot import test_dot_local

    store = {}
    vault = SimpleNamespace(
        get_password=lambda service, port: store.get((service, port)),
        set_password=lambda service, port, key: store.update({(service, port): key}),
        delete_password=lambda service, port: store.pop((service, port)),
    )
    monkeypatch.setitem(sys.modules, "keyring.backends.Windows", SimpleNamespace(WinVaultKeyring=lambda: vault))
    # Keep the emulated vault scenario separate from the real Windows vault test.
    isolated_project_tmp = project_tmp / "isolated-vault"
    isolated_project_tmp.mkdir()
    await test_dot_local(client, isolated_project_tmp, monkeypatch, capsys)
