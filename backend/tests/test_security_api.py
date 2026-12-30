"""Security & platform-management tests: secret handling, artifact traversal,
role versioning, project import, manual usage and settings.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Account, Artifact, Task, TaskEvent
from app.secrets_store import SecretStore
from tests.helpers import (
    confirm_plan,
    create_project,
    create_team,
    generate_plan,
    get_mock,
    set_scenario,
    wait_all_tasks,
)
from tests.stub_openai import StubOpenAIServer


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    assert out.returncode == 0, f"git {args}: {out.stderr}"
    return out.stdout


@pytest.mark.asyncio
async def test_credentials_never_leak_to_db_git_events_or_api(client, tmp_path):
    server = StubOpenAIServer().start()
    secret = server.api_key
    try:
        r = await client.post("/api/providers", json={
            "kind": "openai_compatible", "name": "leak-check", "display_name": "泄露检查接口",
            "config": {"base_url": server.base_url},
        })
        provider = r.json()
        r = await client.post("/api/accounts", json={
            "provider_id": provider["id"], "label": "密钥检查账号", "auth_mode": "api_key", "credential": secret,
        })
        assert r.status_code == 201, r.text
        account = r.json()
        assert account["has_credential"] is True
        assert "credential_ref" not in account and "credential" not in account
        assert secret not in r.text

        # run a full mock project flow while the credential exists
        mock, mock_account = await get_mock(client)
        team = await create_team(client, "安全检查团队", "normal")
        await set_scenario(client, mock_account["id"], "normal", mock["id"], step_delay=0.0)
        project = await create_project(client, tmp_path, "leak-scan", team["id"])
        plan = await generate_plan(client, project["id"], "生成用于安全检查的交付物")
        await confirm_plan(client, plan["id"])
        tasks = await wait_all_tasks(client, project["id"], ("awaiting_approval",), timeout=45)
        for t in tasks:
            r = await client.post(f"/api/tasks/{t['id']}/approve", json={})
            assert r.status_code == 200, r.text

        # engine log events redact registered secret values before persisting/broadcasting
        detail = (await client.get(f"/api/tasks/{tasks[0]['id']}")).json()
        async with SessionLocal() as db:
            task = await db.get(Task, tasks[0]["id"])
            engine = client.app.state.engine if hasattr(client, "app") else None
            from app.main import app

            engine = app.state.engine
            await engine._emit(db, task, None, "log", f"accidental {secret} in log line", {"token": secret})
            await db.commit()
        r = await client.get(f"/api/tasks/{tasks[0]['id']}/events", params={"after_id": detail["events"][-1]["id"]})
        new_events = r.json()["events"]
        assert new_events and new_events[0]["message"].count("***REDACTED***") == 1
        assert new_events[0]["payload"]["token"] == "***REDACTED***"
        assert secret not in r.text

        # 1) SQLite database (plus WAL/SHM/journal files) must not contain the secret
        from app.config import get_settings

        data_dir = get_settings().data_dir
        db_file = data_dir / "quotaforge.db"
        for path in [db_file, *data_dir.glob("quotaforge.db-*")]:
            if path.exists():
                assert secret.encode() not in path.read_bytes(), f"密钥出现在数据库文件 {path.name}"
                assert secret.encode("utf-16-le") not in path.read_bytes()
        # 2) encrypted vault does not store plaintext
        for name in ("vault.enc", "vault.key"):
            p = data_dir / name
            if p.exists():
                assert secret.encode() not in p.read_bytes()
        # 3) project working tree, git history and refs contain no secret
        project_path = Path(project["path"])
        for f in project_path.rglob("*"):
            if f.is_file() and ".git" not in f.parts and ".quotaforge" not in f.parts:
                assert secret.encode() not in f.read_bytes(), f"密钥出现在项目文件 {f}"
        for git_dir_file in (project_path / ".git").rglob("*"):
            if git_dir_file.is_file():
                data = git_dir_file.read_bytes()
                assert secret.encode() not in data, f"密钥出现在 .git 文件 {git_dir_file}"
        log_dump = _git(project_path, "log", "--all", "-p")
        assert secret not in log_dump
        # 4) API responses don't expose the credential
        for url in ("/api/accounts", "/api/providers", "/api/usage/records", "/api/usage/summary",
                    f"/api/tasks/{tasks[0]['id']}", "/api/settings"):
            resp = await client.get(url)
            assert resp.status_code == 200
            assert secret not in resp.text, f"密钥出现在接口 {url}"

        # 5) rotating the credential removes the old secret from the store
        store = SecretStore()
        async with SessionLocal() as db:
            old_ref = (await db.get(Account, account["id"])).credential_ref
        new_secret = "sk-rotated-secret-0987654321fedcba"
        r = await client.post(f"/api/accounts/{account['id']}/credential", json={"credential": new_secret})
        assert r.status_code == 200 and r.json()["has_credential"] is True
        assert new_secret not in r.text and old_secret_not_in(r.text, secret)
        async with SessionLocal() as db:
            acct_row = await db.get(Account, account["id"])
            new_ref = acct_row.credential_ref
            assert new_ref != old_ref
        assert store.get_secret(new_ref) == new_secret  # rotated secret is stored (encrypted vault/keyring)
        # the rotated-away ref no longer resolves to the old secret (other tests may keep
        # their own entries in the shared run vault, so only this account's old ref is checked)
        assert old_ref and store.get_secret(old_ref) != secret
        # removing the credential clears it completely
        r = await client.delete(f"/api/accounts/{account['id']}/credential")
        assert r.status_code == 200 and r.json()["has_credential"] is False
    finally:
        server.stop()


def old_secret_not_in(text: str, secret: str) -> bool:
    return secret not in text


@pytest.mark.asyncio
async def test_artifact_content_rejects_traversal_and_internal_paths(client, tmp_path):
    mock, mock_account = await get_mock(client)
    await set_scenario(client, mock_account["id"], "normal", mock["id"], step_delay=0.0)
    team = await create_team(client, "成果安全团队", "normal")
    project = await create_project(client, tmp_path, "artifact-guard", team["id"])
    project_path = Path(project["path"])
    (tmp_path / "outside-secret.txt").write_text("TOP-SECRET-OUTSIDE", encoding="utf-8")
    plan = await generate_plan(client, project["id"], "生成成果安全检查素材")
    await confirm_plan(client, plan["id"])
    tasks = await wait_all_tasks(client, project["id"], ("awaiting_approval",), timeout=45)

    async with SessionLocal() as db:
        row = (await db.execute(select(Artifact).where(Artifact.project_id == project["id"]))).scalars().first()
        assert row is not None
        base = dict(project_id=row.project_id, task_id=row.task_id, run_id=row.run_id, sha256="0" * 64,
                    size=10, version=1, meta={})
        evil1 = Artifact(kind="code", path="../../../outside-secret.txt", **base)
        evil2 = Artifact(kind="code", path=".git/config", **base)
        evil3 = Artifact(kind="code", path=".quotaforge/worktrees/task-1/src/anything.py", **base)
        db.add_all([evil1, evil2, evil3])
        await db.commit()
        ids = [evil1.id, evil2.id, evil3.id]

    for aid in ids:
        r = await client.get(f"/api/artifacts/{aid}/content")
        assert r.status_code in (400, 404), f"artifact {aid} 应被拒绝: {r.status_code} {r.text[:100]}"
        assert "TOP-SECRET-OUTSIDE" not in r.text
        assert "repositoryformatversion" not in r.text

    # normal artifact still readable with sandboxing headers
    r = await client.get(f"/api/artifacts/{row.id}/content")
    assert r.status_code == 200
    assert "sandbox" in r.headers.get("content-security-policy", "")
    assert r.headers.get("x-content-type-options") == "nosniff"


@pytest.mark.asyncio
async def test_role_versioning_copy_restore_and_binding_validation(client):
    mock, account = await get_mock(client)
    team = await create_team(client, "角色版本团队", "normal")
    roles = {r["template_key"]: r for r in team["roles"]}
    dev = roles["developer"]
    original_prompt = dev["system_prompt"]

    r = await client.patch(f"/api/roles/{dev['id']}", json={
        "system_prompt": original_prompt + "\n补充规则：所有函数必须带类型注解。",
        "reasoning_level": "high", "note": "增加类型注解要求"})
    assert r.status_code == 200, r.text
    updated = r.json()
    assert updated["version"] == 2 and "类型注解" in updated["system_prompt"]

    versions = (await client.get(f"/api/roles/{dev['id']}/versions")).json()
    assert versions["current_version"] == 2
    assert [v["version"] for v in versions["versions"]] == [2, 1]
    assert versions["versions"][1]["snapshot"]["system_prompt"] == original_prompt
    assert versions["versions"][0]["note"] == "增加类型注解要求"

    # copy role → new independent role at version 1
    r = await client.post(f"/api/roles/{dev['id']}/copy", json={"name": "高级开发工程师"})
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["id"] != dev["id"] and copy["version"] == 1 and copy["name"] == "高级开发工程师"
    assert copy["system_prompt"] == updated["system_prompt"]
    r = await client.patch(f"/api/roles/{copy['id']}", json={"system_prompt": "只做代码评审辅助。"})
    assert r.status_code == 200 and r.json()["version"] == 2
    # original prompt unaffected by editing the copy
    assert (await client.get(f"/api/roles/{dev['id']}")).json()["system_prompt"] == updated["system_prompt"]

    # restore version 1 → new version 3 with original prompt
    r = await client.post(f"/api/roles/{dev['id']}/versions/1/restore")
    assert r.status_code == 200, r.text
    restored = r.json()
    assert restored["version"] == 3 and restored["system_prompt"] == original_prompt

    # binding validation: mismatched provider/account/model rejected
    other_provider = (await client.get("/api/providers")).json()["providers"]
    codex = next(p for p in other_provider if p["kind"] == "codex")
    r = await client.patch(f"/api/roles/{dev['id']}", json={"provider_id": codex["id"], "account_id": account["id"],
                                                            "model_id": dev["model_id"]})
    assert r.status_code == 400
    r = await client.patch(f"/api/roles/{dev['id']}", json={"account_id": 99999, "provider_id": mock["id"],
                                                            "model_id": dev["model_id"]})
    assert r.status_code == 400
    r = await client.patch(f"/api/roles/{dev['id']}", json={"system_prompt": "   "})
    assert r.status_code == 400
    # clear binding → role unbound; partial re-binding is rejected
    r = await client.patch(f"/api/roles/{dev['id']}", json={"clear_binding": True})
    assert r.status_code == 200 and r.json()["bound"] is False
    r = await client.patch(f"/api/roles/{dev['id']}", json={"provider_id": mock["id"]})
    assert r.status_code == 400 and "同时指定" in r.json()["detail"]

    # custom role create + delete
    r = await client.post(f"/api/teams/{team['id']}/roles", json={
        "name": "安全专家", "system_prompt": "你是安全专家，只做威胁建模。", "allowed_tools": ["read_files"],
        "permissions": {"edit_files": False}, "provider_id": mock["id"], "account_id": account["id"],
        "model_id": dev["model_id"], "reasoning_level": "high"})
    assert r.status_code == 201, r.text
    custom = r.json()
    assert custom["template_key"] == "custom" and custom["is_builtin"] is False and custom["version"] == 1
    r = await client.delete(f"/api/roles/{custom['id']}")
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_project_import_manual_usage_and_settings(client, tmp_path):
    from app.config import get_settings

    # --- project creation guards ---
    nonempty = tmp_path / "nonempty"
    nonempty.mkdir()
    (nonempty / "keep.txt").write_text("precious", encoding="utf-8")
    r = await client.post("/api/projects", json={"name": "坏项目", "path": str(nonempty), "source": "new"})
    assert r.status_code == 400
    assert "空目录" in r.json()["detail"]
    r = await client.post("/api/projects", json={"name": "坏导入", "path": str(nonempty), "source": "import"})
    assert r.status_code == 400
    r = await client.post("/api/projects", json={"name": "数据目录", "path": str(get_settings().data_dir / "x"),
                                                 "source": "new"})
    assert r.status_code == 400

    # --- import an existing git repo with a custom base branch ---
    repo = tmp_path / "existing-repo"
    repo.mkdir()
    _git(repo, "init", "-b", "trunk")
    (repo / "README.md").write_text("# Existing project\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "-c", "user.name=Tester", "-c", "user.email=tester@example.com", "commit", "-m", "initial")
    head = _git(repo, "rev-parse", "HEAD").strip()

    team = await create_team(client, "导入测试团队", "normal")
    r = await client.post("/api/projects", json={
        "name": "已有仓库", "path": str(repo), "source": "import", "base_branch": "trunk", "team_id": team["id"]})
    assert r.status_code == 201, r.text
    project = r.json()
    assert project["source"] == "import" and project["base_branch"] == "trunk" and project["base_commit"] == head
    detail = (await client.get(f"/api/projects/{project['id']}")).json()
    assert detail["git"]["branch"] == "trunk" and detail["git"]["dirty"] is False
    assert "trunk" in detail["branches"]
    # .quotaforge/ is excluded via .git/info/exclude, not by modifying the repo's tracked files
    assert ".quotaforge" not in (repo / ".gitignore").read_text(encoding="utf-8") if (repo / ".gitignore").exists() else True
    assert _git(repo, "status", "--porcelain").strip() == ""

    # changing to a non-existent base branch is refused
    r = await client.patch(f"/api/projects/{project['id']}", json={"base_branch": "does-not-exist"})
    assert r.status_code == 400

    # --- manual usage entry updates quota accounting honestly ---
    mock, account = await get_mock(client)
    before = (await client.get("/api/usage/summary")).json()
    acc_before = next(a for a in before["accounts"] if a["account_id"] == account["id"])["quota"]
    r = await client.post("/api/usage/records", json={
        "account_id": account["id"], "credits": 12.5, "tokens_in": 1000, "tokens_out": 500,
        "note": "官方控制台手动补录"})
    assert r.status_code == 201, r.text
    manual = r.json()
    assert manual["source"] == "manual" and manual["is_estimated"] is False and manual["credits"] == 12.5
    after = (await client.get("/api/usage/summary")).json()
    acc_after = next(a for a in after["accounts"] if a["account_id"] == account["id"])["quota"]
    assert acc_after["used"] == pytest.approx(acc_before["used"] + 12.5)
    assert acc_after["remaining"] == pytest.approx(acc_before["remaining"] - 12.5)
    assert after["totals"]["credits"] == pytest.approx(before["totals"]["credits"] + 12.5)
    r = await client.post("/api/usage/records", json={"account_id": account["id"], "credits": -5})
    assert r.status_code == 400
    r = await client.post("/api/usage/records", json={"credits": 1})
    assert r.status_code == 400

    # --- runtime settings ---
    r = await client.get("/api/settings")
    assert r.status_code == 200
    body = r.json()
    assert body["runtime"]["max_parallel"] == 2
    assert body["runtime"]["require_merge_approval"] is True
    assert "command_allowlist" in body["static"] and "python" in body["static"]["command_allowlist"]
    assert "secret" not in str(body["static"]).lower().replace("secret_backend", "")
    r = await client.patch("/api/settings", json={"max_parallel": 3, "require_merge_approval": False,
                                                  "verify_timeout_seconds": 60, "theme": "light", "language": "en"})
    assert r.status_code == 200, r.text
    assert r.json()["runtime"]["max_parallel"] == 3
    assert r.json()["runtime"]["require_merge_approval"] is False
    r = await client.patch("/api/settings", json={"max_parallel": 99})
    assert r.status_code == 422
    r = await client.patch("/api/settings", json={"max_parallel": 0})
    assert r.status_code == 422
