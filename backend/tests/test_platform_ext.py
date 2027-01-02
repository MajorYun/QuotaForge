"""Backend coverage for the remaining capability gaps implemented on 2026-12-30:

* managed skills: install (dir / zip import / git), write, versions, diff, update, rollback,
  export, uninstall, enable scope, expert-skill binding
* connectors: authorization (SecretStore), real tests, tool catalog, revoke
* extension catalog + guarded installation (source review state enforced)
* MCP config versions & diff
* trusted-source metadata versions, diff, rollback, local file inventory
* guarded Git write operations (stage / commit / push / PR)
* Python pdb debug bridge (start / command / stop)
"""
from __future__ import annotations

import io
import socket
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

import pytest

from tests.helpers import create_project, create_team

FAKE = str(Path(__file__).resolve().parent / "fake_mcp_server.py")


def _skill_dir(root: Path, name: str = "demo-skill") -> Path:
    d = root / name
    (d / "scripts").mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        "---\nname: Demo Skill\nversion: 0.1.0\nlicense: MIT\ndescription: 演示技能\n---\n\n# Demo Skill\n\n第一版内容。\n",
        encoding="utf-8",
    )
    (d / "skill.json").write_text(
        '{"dependencies": ["a"], "permissions": ["files.read"], "scenarios": ["测试"]}',
        encoding="utf-8",
    )
    (d / "scripts" / "tool.py").write_text("print('hi')\n", encoding="utf-8")
    return d


def _zip_bytes(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue()


@pytest.mark.asyncio
async def test_managed_skill_lifecycle_versions_diff_scope_and_binding(client, tmp_path):
    src = _skill_dir(tmp_path, "src-demo")
    r = await client.post("/api/skills/install", json={"source_dir": str(src)})
    assert r.status_code == 201, r.text
    skill = r.json()
    key = skill["key"]
    assert key == "demo-skill" and skill["managed"] is True and skill["version"] == "1"

    # merged list exposes the managed skill and the full capability matrix
    listing = (await client.get("/api/skills")).json()
    assert listing["capabilities"]["install"]["state"] == "available"
    assert listing["capabilities"]["edit_skill_md"]["state"] == "available"
    entry = next(s for s in listing["skills"] if s["key"] == key)
    assert entry["managed"] is True and entry["dependencies"] == ["a"]
    # bundled/static skills remain read-only
    assert next(s for s in listing["skills"] if s["key"] == "impeccable")["managed"] is False

    files = (await client.get(f"/api/skills/{key}/attachments")).json()
    paths = {f["path"] for f in files["files"]}
    assert {"SKILL.md", "scripts/tool.py", "skill.json"} <= paths

    original = (await client.get(f"/api/skills/{key}/file")).json()
    # conflict detection with a wrong sha
    bad = await client.put(
        f"/api/skills/{key}/file",
        json={"path": "SKILL.md", "content": "# Changed\n", "expected_sha256": "0" * 64},
    )
    assert bad.status_code == 409
    good = await client.put(
        f"/api/skills/{key}/file",
        json={"path": "SKILL.md", "content": "# Changed\n\n第二版。\n", "expected_sha256": original["sha256"]},
    )
    assert good.status_code == 200, good.text
    assert good.json()["version"] == 2
    # writing bundled read-only skills is rejected
    ro = await client.put("/api/skills/impeccable/file", json={"path": "SKILL.md", "content": "x"})
    assert ro.status_code == 403
    # path traversal rejected
    trav = await client.put(f"/api/skills/{key}/file", json={"path": "../evil.txt", "content": "x"})
    assert trav.status_code == 400

    versions = (await client.get(f"/api/skills/{key}/versions")).json()
    assert versions["managed"] is True and versions["current_version"] == 2
    diff = (await client.get(f"/api/skills/{key}/diff", params={"from_version": 1, "to_version": 2})).json()
    assert diff["code_diff"] and diff["code_diff"][0]["path"] == "SKILL.md"
    assert diff["summary"]["lines_added"] >= 1

    # update from a zip archive changes deps/permissions and records v3
    new_zip = _zip_bytes({
        "SKILL.md": "---\nname: Demo Skill\n---\n\n# Changed\n\n第三版。\n",
        "skill.json": '{"dependencies": ["a", "b"], "permissions": ["files.read", "network.read"], "scenarios": ["测试"]}',
        "scripts/tool.py": "print('hi v3')\n",
    })
    upd = await client.post(f"/api/skills/{key}/update?note=upload-v3", content=new_zip)
    assert upd.status_code == 200, upd.text
    assert upd.json()["version"] == "3"
    diff23 = (await client.get(f"/api/skills/{key}/diff", params={"from_version": 2, "to_version": 3})).json()
    assert diff23["dependency_diff"] == {"added": ["b"], "removed": []}
    assert diff23["permission_diff"] == {"added": ["network.read"], "removed": []}

    # export contains the live files plus skill-meta.json
    exp = await client.get(f"/api/skills/{key}/export")
    assert exp.status_code == 200 and exp.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(exp.content)) as zf:
        names = set(zf.namelist())
    assert f"{key}/SKILL.md" in names and f"{key}/skill-meta.json" in names

    # rollback to v2 restores content and records v4
    rb = await client.post(f"/api/skills/{key}/rollback", json={"to_version": 2})
    assert rb.status_code == 200, rb.text
    assert rb.json()["version"] == "4"
    restored = (await client.get(f"/api/skills/{key}/file")).json()
    assert "第二版" in restored["content"]

    # scope + expert-skill binding
    team = await create_team(client, name="技能绑定团队")
    role_id = team["roles"][0]["id"]
    scope = await client.put(f"/api/skills/{key}/scope", json={"expert_ids": [role_id], "project_ids": []})
    assert scope.status_code == 200, scope.text
    assert scope.json()["effective_expert_ids"] == [role_id]
    experts = (await client.get("/api/experts")).json()["experts"]
    role_expert = next(e for e in experts if e["role_id"] == role_id)
    assert f"skill:{key}" in role_expert["allowed_tools"]
    # binding to a missing skill is rejected; rebinding replaces skill entries
    bad_bind = await client.put(f"/api/experts/role-{role_id}/skills", json={"skills": ["nope"]})
    assert bad_bind.status_code == 400
    bound = await client.put(f"/api/experts/role-{role_id}/skills", json={"skills": [key]})
    assert bound.status_code == 200 and bound.json()["allowed_tools"].count(f"skill:{key}") == 1
    assert bound.json()["skills"] == [key]
    # templates cannot be edited directly
    tpl = await client.put("/api/experts/architect/skills", json={"skills": [key]})
    assert tpl.status_code == 400

    # uninstall removes files, records, scope and role bindings
    un = await client.delete(f"/api/skills/{key}")
    assert un.status_code == 200 and un.json()["uninstalled"] is True
    assert key not in {s["key"] for s in (await client.get("/api/skills")).json()["skills"]}
    assert (await client.get(f"/api/skills/{key}/file")).status_code == 404
    experts2 = (await client.get("/api/experts")).json()["experts"]
    assert f"skill:{key}" not in next(e for e in experts2 if e["role_id"] == role_id)["allowed_tools"]


@pytest.mark.asyncio
async def test_skill_import_zip_slip_and_git_install(client, tmp_path):
    evil = _zip_bytes({"../evil.txt": "x", "SKILL.md": "# x"})
    r = await client.post("/api/skills/import", content=evil)
    assert r.status_code == 400 and "不安全" in r.json()["detail"]

    good = _zip_bytes({"my-pack/SKILL.md": "---\nname: Zip Skill\n---\n\n# Zip\n", "my-pack/readme.txt": "hello"})
    r = await client.post("/api/skills/import?key=zip-skill", content=good)
    assert r.status_code == 201, r.text
    assert r.json()["key"] == "zip-skill" and r.json()["version"] == "1"
    # duplicate key -> 409
    dup = await client.post("/api/skills/import?key=zip-skill", content=good)
    assert dup.status_code == 409
    # static key collision -> 409
    clash = await client.post("/api/skills/import?key=impeccable", content=good)
    assert clash.status_code == 409

    # install from a local git repository (file:// url)
    repo = tmp_path / "git-skill"
    repo.mkdir()
    (repo / "SKILL.md").write_text("---\nname: Git Skill\n---\n\n# Git\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "tester"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    url = "file:///" + repo.as_posix().lstrip("/")
    r = await client.post("/api/skills/install", json={"url": url, "key": "git-skill"})
    assert r.status_code == 403 and "工件" in r.text
    # Local folder import remains an actual management capability.
    local = await client.post("/api/skills/install", json={"source_dir":str(repo),"key":"git-skill"})
    assert local.status_code == 201, local.text
    assert local.json()["source"] == "local_dir"
    # bad url scheme rejected
    bad = await client.post("/api/skills/install", json={"url": "ftp://example.com/x"})
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_connectors_authorize_test_tools_revoke(client):
    listing = (await client.get("/api/connectors")).json()
    kinds = {c["kind"] for c in listing["connectors"]}
    assert {"github", "docs", "search", "research", "design", "database", "playwright"} <= kinds
    github = next(c for c in listing["connectors"] if c["kind"] == "github")
    assert github["status"] == "unauthorized" and github["has_secret"] is False

    token = "ghp_connectors_e2e_token_1234567890"
    r = await client.post("/api/connectors/github/authorize", json={"token": token})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["authorized"] is True and body["has_secret"] is True and body["status"] == "authorized"
    assert token not in r.text

    # database connector: real TCP probe against a local listener
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    stop = threading.Event()

    def _accept():
        srv.settimeout(1.0)
        while not stop.is_set():
            try:
                conn, _ = srv.accept()
                conn.close()
            except OSError:
                continue

    threading.Thread(target=_accept, daemon=True).start()
    try:
        auth = await client.post("/api/connectors/database/authorize", json={"base_url": f"127.0.0.1:{port}"})
        assert auth.status_code == 200, auth.text
        test = await client.post("/api/connectors/database/test")
        assert test.status_code == 200, test.text
        assert test.json()["ok"] is True and test.json()["status"] == "connected"
    finally:
        stop.set()
        srv.close()

    # failing probe is honest (no listener on a closed port)
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    closed_port = closed.getsockname()[1]
    closed.close()
    await client.post("/api/connectors/database/authorize", json={"base_url": f"127.0.0.1:{closed_port}"})
    test_bad = await client.post("/api/connectors/database/test")
    assert test_bad.status_code == 200 and test_bad.json()["ok"] is False and test_bad.json()["status"] == "error"

    tools = (await client.get("/api/connectors/github/tools")).json()
    assert len(tools["tools"]) == 4 and all("name" in t for t in tools["tools"])
    # local connector type cannot be authorized / revoked
    assert (await client.post("/api/connectors/playwright/authorize", json={"token": "x"})).status_code == 400
    # revoke clears the secret
    rev = await client.delete("/api/connectors/github/authorization")
    assert rev.status_code == 200 and rev.json()["status"] == "unauthorized" and rev.json()["has_secret"] is False
    summary = (await client.get("/api/extensions/summary")).json()
    assert summary["connectors"]["state"] == "available"
    assert (await client.get("/api/connectors/nope/tools")).status_code == 404


@pytest.mark.asyncio
async def test_extension_catalog_enforces_review_state_and_installs(client, tmp_path):
    src = await client.post(
        "/api/security/sources",
        json={"name": "e2e.local/plugin-a", "kind": "plugin", "url": "https://e2e.local/plugin-a", "review_state": "pending"},
    )
    assert src.status_code == 201, src.text
    source = src.json()
    cat = (await client.get("/api/extensions/catalog")).json()
    entry = next(i for i in cat["items"] if i["name"] == "e2e.local/plugin-a")
    assert entry["installable"] is False
    blocked = await client.post("/api/extensions/install", json={"source": "e2e.local/plugin-a", "kind": "plugin", "local_dir": str(tmp_path)})
    assert blocked.status_code == 403 and "未通过审核" in blocked.json()["detail"]

    await client.post(f"/api/security/sources/{source['id']}/approve")
    cat2 = (await client.get("/api/extensions/catalog")).json()
    assert next(i for i in cat2["items"] if i["name"] == "e2e.local/plugin-a")["installable"] is True

    ext_dir = tmp_path / "ext-src"
    ext_dir.mkdir()
    (ext_dir / "index.js").write_text("// plugin\n", encoding="utf-8")
    (ext_dir / "README.md").write_text("# plugin\n", encoding="utf-8")
    inst = await client.post(
        "/api/extensions/install",
        json={"source": "e2e.local/plugin-a", "kind": "plugin", "local_dir": str(ext_dir), "name": "demo-plugin"},
    )
    assert inst.status_code == 201, inst.text
    assert inst.json()["kind"] == "plugin" and inst.json()["record"]["files"]
    installed = (await client.get("/api/extensions/installed")).json()
    assert any(i["name"] == "demo-plugin" for i in installed["installed"])

    # install MCP server bound to the reviewed source
    mcp_res = await client.post(
        "/api/extensions/install",
        json={
            "source": "e2e.local/plugin-a",
            "kind": "mcp",
            "mcp": {"label": "Cat Fake", "command": [sys.executable, FAKE], "args": ["ok"]},
        },
    )
    assert mcp_res.status_code == 201, mcp_res.text
    assert mcp_res.json()["server"]["source_id"] == source["id"]

    # install a skill from the same source
    skill_dir = _skill_dir(tmp_path, "cat-skill")
    sres = await client.post(
        "/api/extensions/install",
        json={"source": "e2e.local/plugin-a", "kind": "skill", "local_dir": str(skill_dir), "name": "Catalog Skill"},
    )
    assert sres.status_code == 201, sres.text
    assert sres.json()["skill"]["managed"] is True
    # missing local_dir is rejected
    assert (await client.post("/api/extensions/install", json={"source": "e2e.local/plugin-a", "kind": "plugin"})).status_code == 400

    # uninstall each install record
    records = (await client.get("/api/extensions/installed")).json()["installed"]
    for rec in records:
        if rec["name"] in ("demo-plugin", "Catalog Skill", "cat-fake"):
            d = await client.delete(f"/api/extensions/installed/{rec['id']}")
            assert d.status_code == 200, d.text


@pytest.mark.asyncio
async def test_source_versions_diff_rollback_and_files(client, tmp_path):
    local = tmp_path / "local-src"
    local.mkdir()
    (local / "tool.py").write_text("print('src')\n", encoding="utf-8")
    (local / "SKILL.md").write_text("# src\n", encoding="utf-8")
    created = await client.post(
        "/api/security/sources",
        json={
            "name": "local.demo/src",
            "kind": "skill",
            "url": str(local),
            "publisher": "pub-a",
            "version": "1.0.0",
            "review_state": "pending",
            "dependencies": ["x"],
            "permissions": ["files.read"],
        },
    )
    assert created.status_code == 201, created.text
    sid = created.json()["id"]

    files = (await client.get(f"/api/security/sources/{sid}/files")).json()
    assert {f["path"] for f in files["files"]} == {"tool.py", "SKILL.md"}

    patched = await client.patch(
        f"/api/security/sources/{sid}",
        json={"publisher": "pub-b", "version": "1.1.0", "permissions": ["files.read", "network.read"]},
    )
    assert patched.status_code == 200, patched.text
    (await client.patch(f"/api/security/sources/{sid}", json={"note": "v3 note"}))
    versions = (await client.get(f"/api/security/sources/{sid}/versions")).json()
    assert versions["current_version"] >= 3
    diff = (await client.get(f"/api/security/sources/{sid}/diff", params={"from_version": 1, "to_version": 2})).json()
    fields = {e["field"] for e in diff["code_diff"]}
    assert {"publisher", "version"} <= fields
    assert diff["permission_diff"] == {"added": ["network.read"], "removed": []}

    await client.post(f"/api/security/sources/{sid}/approve")
    rb = await client.post(f"/api/security/sources/{sid}/rollback", json={"to_version": 1})
    assert rb.status_code == 200, rb.text
    data = rb.json()
    assert data["publisher"] == "pub-a" and data["version"] == "1.0.0"
    assert data["review_state"] == "pending"  # changed metadata requires a fresh review
    events = (await client.get("/api/security/events", params={"query": "rollback", "limit": 50})).json()["events"]
    assert any(e["action"] == "source.rollback" for e in events)

    remote = await client.post("/api/security/sources", json={"name": "remote.demo/x", "url": "https://example.com/x"})
    assert remote.status_code == 201
    bad = await client.get(f"/api/security/sources/{remote.json()['id']}/files")
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_mcp_versions_and_diff(client):
    r = await client.post(
        "/api/extensions/mcp",
        json={"enabled": False, "name": "ver-srv", "label": "Ver", "command": [sys.executable, FAKE], "args": ["ok"]},
    )
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    upd = await client.patch(f"/api/extensions/mcp/{sid}", json={"args": ["broken"], "allowed_tools": ["echo"]})
    assert upd.status_code == 200, upd.text
    versions = (await client.get(f"/api/extensions/mcp/{sid}/versions")).json()
    assert versions["current_version"] == 2 and len(versions["versions"]) == 2
    diff = (await client.get(f"/api/extensions/mcp/{sid}/diff", params={"from_version": 1, "to_version": 2})).json()
    paths = {e["path"] for e in diff["code_diff"]}
    assert "启动命令" in paths
    assert diff["permission_diff"]["added"] == ["echo"]
    bad = await client.get(f"/api/extensions/mcp/{sid}/diff", params={"from_version": 1, "to_version": 9})
    assert bad.status_code == 404


@pytest.mark.asyncio
async def test_git_write_stage_commit_push_and_pr_guards(client, tmp_path):
    team = await create_team(client, name="Git 写操作团队")
    project = await create_project(client, tmp_path, "git-write-proj", team["id"])
    pid = project["id"]
    ppath = Path(project["path"])
    (ppath / "a.txt").write_text("hello\n", encoding="utf-8")

    # invalid paths rejected
    bad = await client.post(f"/api/projects/{pid}/git/stage", json={"paths": ["../evil.txt"]})
    assert bad.status_code == 400
    staged = await client.post(f"/api/projects/{pid}/git/stage", json={"paths": ["a.txt"]})
    assert staged.status_code == 200, staged.text
    status = (await client.get(f"/api/projects/{pid}/git/status")).json()
    assert any(e["path"] == "a.txt" for e in status["staged"])

    # commit requires confirm
    no_conf = await client.post(f"/api/projects/{pid}/git/commit", json={"message": "first"})
    assert no_conf.status_code == 400 and "确认" in no_conf.json()["detail"]
    committed = await client.post(f"/api/projects/{pid}/git/commit", json={"message": "first commit", "confirm": True})
    assert committed.status_code == 200, committed.text
    assert committed.json()["sha"]
    # nothing staged now -> 400
    again = await client.post(f"/api/projects/{pid}/git/commit", json={"message": "again", "confirm": True})
    assert again.status_code == 400 and "已暂存" in again.json()["detail"]

    # push to a local bare remote
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=ppath, check=True)
    no_push = await client.post(f"/api/projects/{pid}/git/push", json={"branch": "main"})
    assert no_push.status_code == 400 and "确认" in no_push.json()["detail"]
    pushed = await client.post(f"/api/projects/{pid}/git/push", json={"branch": "main", "confirm": True})
    assert pushed.status_code == 200, pushed.text
    assert pushed.json()["pushed"] is True

    # PR via gh: when gh is unavailable the backend says so honestly; otherwise we only check confirm
    import shutil

    pr_no = await client.post(f"/api/projects/{pid}/git/pr", json={"title": "t", "body": "b"})
    assert pr_no.status_code == 400
    if shutil.which("gh") is None:
        pr = await client.post(f"/api/projects/{pid}/git/pr", json={"title": "t", "body": "b", "confirm": True})
        assert pr.status_code == 400 and "gh" in pr.json()["detail"]

    events = (await client.get("/api/security/events", params={"query": "git.", "limit": 50})).json()["events"]
    actions = {e["action"] for e in events}
    assert {"git.stage", "git.commit", "git.push"} <= actions


@pytest.mark.asyncio
async def test_debug_bridge_starts_pdb_runs_commands_and_stops(client, tmp_path):
    team = await create_team(client, name="调试团队")
    project = await create_project(client, tmp_path, "debug-proj", team["id"])
    pid = project["id"]
    ppath = Path(project["path"])
    (ppath / "calc.py").write_text("x = 40\ny = 2\nprint(x + y)\n", encoding="utf-8")

    matrix = (await client.get("/api/devtools")).json()["tools"]
    debug_row = next(t for t in matrix if t["key"] == "debug")
    assert debug_row["state"] == "available"

    started = await client.post(f"/api/projects/{pid}/debug/start", json={"script": "calc.py"})
    assert started.status_code == 200, started.text
    session = started.json()
    sid = session["session_id"]
    assert session["state"] in ("paused", "running")
    assert "Pdb" in session["output"] or "calc.py" in session["output"]

    expr = await client.post(f"/api/projects/{pid}/debug/command", json={"session_id": sid, "command": "p 1 + 1"})
    assert expr.status_code == 200, expr.text
    assert "2" in expr.json()["output"]

    cont = await client.post(f"/api/projects/{pid}/debug/command", json={"session_id": sid, "command": "c"})
    assert cont.status_code == 200, cont.text
    # real pdb prints the program output, then stays in its prompt ("The program finished and will be restarted")
    assert "42" in cont.json()["output"]
    assert cont.json()["state"] in ("paused", "exited")

    quit_cmd = await client.post(f"/api/projects/{pid}/debug/command", json={"session_id": sid, "command": "q"})
    assert quit_cmd.status_code == 200, quit_cmd.text
    assert quit_cmd.json()["state"] == "exited"

    current = (await client.get(f"/api/projects/{pid}/debug/session")).json()
    assert current["active"] is False

    stopped = await client.post(f"/api/projects/{pid}/debug/stop", json={"session_id": sid})
    assert stopped.status_code == 200 and stopped.json()["stopped"] == 1

    # path traversal and non-python scripts are rejected
    assert (await client.post(f"/api/projects/{pid}/debug/start", json={"script": "../calc.py"})).status_code == 400
    (ppath / "note.txt").write_text("x", encoding="utf-8")
    assert (await client.post(f"/api/projects/{pid}/debug/start", json={"script": "note.txt"})).status_code == 400
    assert (await client.post(f"/api/projects/{pid}/debug/start", json={"script": "missing.py"})).status_code == 404
