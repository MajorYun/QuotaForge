"""Real loopback, Windows vault, temporary Git and the built-in Mock provider."""
from contextlib import asynccontextmanager
import asyncio
import json
import secrets
import socket
import sys

import httpx
import pytest
import uvicorn

from app import dot
from app.main import create_app
from tests.helpers import create_project, create_team, wait_all_tasks


@pytest.mark.skipif(sys.platform != "win32", reason="Windows credential store")
@pytest.mark.asyncio
async def test_dot_local(client, project_tmp, monkeypatch, capsys):
    from keyring.backends.Windows import WinVaultKeyring

    team = await create_team(client, "stub")
    pid = (await create_project(client, project_tmp, "sandbox", team["id"]))["id"]
    other = (await create_project(client, project_tmp, "hidden", team["id"]))["id"]
    assert (await client.post("/api/dot")).status_code in (404, 405)
    for write in (False, True):
        app = create_app()
        app.state.engine = client.app_engine
        vault = WinVaultKeyring()
        key = secrets.token_hex(32)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            monkeypatch.setattr(dot.get_settings(), "port", port)
            shares = set()
            account = team["roles"][0]["account_id"]
            dot.install(app, dot.snapshot({pid: team["id"]}), write, 150, key, vault, port,
                        dot.account_scope([account]) if write else {}, shares, control=write)
            server = uvicorn.Server(uvicorn.Config(app, lifespan="off", proxy_headers=False,
                                                    access_log=False, log_config=None))
            running = asyncio.create_task(server.serve(sockets=[sock]))
            vault.set_password(dot.SERVICE, str(port), key)

            async def cli(*args, deny=False):
                monkeypatch.setattr(sys, "argv", ["dot", *map(str, args)])
                capsys.readouterr()
                if deny:
                    with pytest.raises(SystemExit):
                        await asyncio.to_thread(dot.main)
                    return
                await asyncio.to_thread(dot.main)
                return json.loads(capsys.readouterr().out)

            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        await asyncio.sleep(.05)
                async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as c:
                    assert (await c.post("/api/dot", content=b"{}")).status_code == 403
                    import time
                    body = json.dumps(dict(op="projects", args=[], nonce="once", time=time.time())).encode()
                    headers = {"X-QF-Dot": dot.signature(key, body)}
                    assert (await c.post("/api/dot", content=body, headers=headers)).status_code == 200
                    assert (await c.post("/api/dot", content=body, headers=headers)).status_code == 403
                assert [x["name"] for x in await cli("projects")] == ["sandbox"]
                assert (await cli("teams"))[0]["name"] == "stub"
                await cli("tasks", other, deny=True)
                roles = await cli("roles", pid)
                assert len(roles) == len(await cli("skills", pid)) == 6
                if write:
                    assert (await cli("accounts", pid))[0]["mock"]
                    await cli("instruct", pid, 999999, "src/app.py", "test", deny=True)
                    await cli("draft", pid, "../outside.py", "test", deny=True)
                    d = await cli("draft", pid, "src/app.py", "Dot fixture")
                    assert (await cli("status", pid, d["task"]))["status"] == "draft"
                    await cli("status", other, d["task"], deny=True)
                    await cli("review", pid, d["task"], "docs/review.md", deny=True)
                    r = await client.post(f"/api/plans/{d['plan']}/confirm")
                    assert r.is_success, r.text[:250]
                    await wait_all_tasks(client, pid, ("awaiting_approval", "failed"), timeout=30)
                    result = await cli("status", pid, d["task"])
                    assert result["status"] == "awaiting_approval", result
                    t = d["task"]
                    final = await cli("schedule", pid, t)
                    await cli("adjust", pid, t, final["version"], 1, deny=True)
                    assert (await cli("steer", pid, t, "late"))["state"] == "rejected"
                    assert (await cli("evidence", pid, t))["passed"]
                    assert (await cli("tasks", pid))[0]["depends_on"] == []
                    assert (await cli("usage", pid, t))[0]["account"] == account
                    events = await cli("events", pid, t)
                    assert events and all("message" not in e for e in events)
                    await cli("file", pid, t, "../app.py", deny=True)
                    await cli("file", pid, t, "src/app.py", deny=True)
                    import hashlib
                    path = project_tmp / "sandbox/.quotaforge/worktrees" / f"task-{t}/src/app.py"
                    content = path.read_text("utf8")
                    digest = hashlib.sha256(content.encode()).hexdigest()
                    shares.add(f"file:{pid}:{t}:src/app.py:{digest}")
                    assert (await cli("file", pid, t, "src/app.py"))["content"] == content
                    run = (await client.get(f"/api/tasks/{t}/diff")).json()["diff"]
                    assert run.startswith("diff --git a/src/app.py b/src/app.py")
                    await cli("diff", pid, t, "src/app.py", deny=True)
                    shares.add(f"diff:{pid}:{t}:src/app.py:{hashlib.sha256(run.encode()).hexdigest()}")
                    assert (await cli("diff", pid, t, "src/app.py"))["content"] == run
                    await cli("diff", other, t, "src/app.py", deny=True)
                    await cli("file", pid, t, ".env", deny=True)
                    instruction = await cli("instruct", pid, roles[0]["id"], "docs/plan.md", "Plan next")
                    assert instruction["status"] == "draft"
                    target = instruction["task"]
                    v = (await cli("schedule", pid, target))["version"]
                    await cli("adjust", pid, target, v, 2, target, deny=True)
                    await cli("adjust", pid, target, v, 2, t, deny=True)
                    changed = await cli("adjust", pid, target, v, 2)
                    assert changed["state"] == "pending_approval"
                    await cli("adjust", pid, target, v, 3, deny=True)
                    assert (await cli("schedule", pid, target))["changes"][0]["new"] == [2, []]
                    assert (await cli("replan", pid, t, "docs/new.md", "Revise"))["status"] == "draft"
                    review = await cli("review", pid, d["task"], "docs/review.md")
                    assert review["status"] == "draft"
                    assert (await cli("cancel", pid, review["task"]))["status"] == "cancelled"
                else:
                    await cli("accounts", pid, deny=True)
                    await cli("instruct", pid, roles[0]["id"], "src/app.py", "test", deny=True)
                    await cli("draft", pid, "src/app.py", "test", deny=True)
                assert (await cli("revoke"))["revoked"]
                assert not vault.get_password(dot.SERVICE, str(port))
                vault.set_password(dot.SERVICE, str(port), key)
                await cli("projects", deny=True)
            finally:
                server.should_exit = True
                await running
                if vault.get_password(dot.SERVICE, str(port)) == key:
                    vault.delete_password(dot.SERVICE, str(port))

@asynccontextmanager
async def live_controls(client, pid, tid):
    import time
    app = create_app()
    app.state.engine = client.app_engine
    key = secrets.token_hex(32)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        dot.install(app, dot.snapshot({pid: tid}), True, 120, key, None, port, control=True)
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", proxy_headers=False,
                                                access_log=False, log_config=None))
        running = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            for _ in range(100):
                if server.started:
                    break
                await asyncio.sleep(.05)
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as c:
                async def control(op, *args, deny=False):
                    body = json.dumps(dict(op=op, args=list(map(str, (pid, *args))),
                                          nonce=secrets.token_hex(16), time=time.time())).encode()
                    r = await c.post("/api/dot", content=body, headers={"X-QF-Dot": dot.signature(key, body)})
                    assert r.status_code == (403 if deny else 200), op
                    return r.json()
                yield control
        finally:
            server.should_exit = True
            await running
