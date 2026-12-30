"""End-to-end acceptance through the HTTP API with the Mock Provider.

Covers: team creation with built-in prompts, project creation, NL requirement →
plan → confirm, DAG parallel execution, automatic real verification commands,
independent audit, usage accounting, approval → merge, artifacts on disk.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from tests.helpers import (
    confirm_plan,
    create_project,
    create_team,
    generate_plan,
    get_mock,
    get_tasks,
    set_scenario,
    wait_all_tasks,
    wait_until,
)


def git(project_path: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=str(project_path), capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    assert out.returncode == 0, f"git {args} failed: {out.stderr}"
    return out.stdout


@pytest.mark.asyncio
async def test_full_e2e_happy_path(client, project_tmp, tmp_path):
    mock, account = await get_mock(client)
    await set_scenario(client, account["id"], "normal", mock["id"], step_delay=0.06)

    # 1. team with architect / art / developer / QA / reviewer / release roles
    team = await create_team(client, "E2E 产品团队", "normal")
    assert len(team["roles"]) == 6
    by_key = {r["template_key"]: r for r in team["roles"]}
    assert by_key["architect"]["model_key"] == "mock-architect-pro"
    assert by_key["developer"]["model_key"] == "mock-dev-fast"
    assert by_key["art_director"]["model_key"] == "mock-art-director"
    assert by_key["qa"]["model_key"] == "mock-qa"
    assert by_key["reviewer"]["model_key"] == "mock-reviewer-pro"
    assert all(r["bound"] for r in team["roles"])
    assert all(r["system_prompt"] for r in team["roles"])

    # 2. new local project (git repo auto-initialised)
    project = await create_project(client, tmp_path, "e2e-alpha", team["id"])
    assert project["base_branch"] == "main"
    project_path = Path(project["path"])
    assert (project_path / ".git").exists()
    assert (project_path / ".gitignore").is_file()

    # 3. natural-language requirement → structured draft plan
    plan = await generate_plan(client, project["id"], "实现一个待办事项模块 Todo，支持新增、完成与列表")
    assert plan["status"] == "draft"
    assert plan["planner"] == "rule_based"
    assert len(plan["tasks"]) == 5
    assert all(t["status"] == "draft" for t in plan["tasks"])
    titles = {t["role_template_key"]: t for t in plan["tasks"]}
    arch, dev, art, qa, docs = (titles[k] for k in ("architect", "developer", "art_director", "qa", "release_engineer"))
    assert dev["depends_on"] == [arch["id"]]
    assert art["depends_on"] == [arch["id"]]
    assert qa["depends_on"] == [dev["id"]]
    assert set(docs["depends_on"]) == {dev["id"], art["id"]}
    assert dev["allowed_paths"] == ["src/"] and art["allowed_paths"] == ["assets/"]
    assert dev["deliverables"][0].startswith("src/") and art["deliverables"][0].endswith(".svg")
    assert dev["verify_commands"] == [f"python -m py_compile {dev['deliverables'][0]}"]

    # 4. confirm plan → tasks become pending, DAG scheduler runs them
    confirmed = await confirm_plan(client, plan["id"])
    assert confirmed["status"] == "confirmed"
    assert all(t["status"] == "pending" for t in confirmed["tasks"])

    # observe two non-conflicting tasks (developer + art director) running in parallel
    observed_parallel: list[list[str]] = []

    async def check_parallel():
        tasks = await get_tasks(client, project["id"])
        running = [t["role_template_key"] for t in tasks if t["status"] == "running"]
        if running:
            observed_parallel.append(running)
        if "developer" in running and "art_director" in running:
            return True
        return None

    await wait_until(check_parallel, timeout=30, interval=0.02, desc="开发与美术任务并行运行")
    assert any({"developer", "art_director"} <= set(snap) for snap in observed_parallel)

    tasks = await wait_all_tasks(client, project["id"], ("awaiting_approval",), timeout=60)
    assert len(tasks) == 5
    for t in tasks:
        assert t["test_report"]["passed"] is True, t["title"]
        assert t["test_report"]["deliverables"]["ok"] is True, t["title"]
        if t["verify_commands"]:
            assert t["test_report"]["verified_real_commands"] is True, t["title"]
            assert t["test_report"]["commands"][0]["passed"] is True, t["title"]
        else:
            assert t["test_report"]["verified_real_commands"] is False, t["title"]
        assert t["audit_report"]["verdict"] == "pass", t["title"]
        assert t["audit_report"]["round"] == 1
        assert t["retry_count"] == 0
        assert t["error_code"] is None
        assert t["merge_commit"] is None
    # real verification command output recorded
    dev_task = next(t for t in tasks if t["id"] == dev["id"])
    cmd = dev_task["test_report"]["commands"][0]
    assert cmd["passed"] is True and cmd["exit_code"] == 0
    assert "py_compile" in cmd["command"]
    qa_task = next(t for t in tasks if t["id"] == qa["id"])
    assert qa_task["test_report"]["commands"][0]["passed"] is True

    detail = (await client.get(f"/api/tasks/{dev['id']}")).json()
    assert detail["active"] is False
    types = [e["type"] for e in detail["events"]]
    for expected in ("session", "thinking", "tool", "file_changed", "test_result", "usage", "result", "audit", "task_status"):
        assert expected in types, f"缺少事件类型 {expected}"
    assert any(r["phase"] == "audit" for r in detail["runs"])
    # events persisted in order with role prompt actually passed through (evidence in run summary / events)
    assert detail["summary"]

    # nothing merged yet – base branch is still the initial commit
    assert git(project_path, "rev-parse", "HEAD").strip() == project["base_commit"]

    # 5. user approval → merge into base branch (no push)
    for t in [arch, dev, art, qa, docs]:
        r = await client.post(f"/api/tasks/{t['id']}/approve", json={"note": "验收通过"})
        assert r.status_code == 200, r.text
        merged = r.json()
        assert merged["status"] == "done"
        assert merged["merge_commit"]

    # 6. artifacts really exist in the local project after merge
    for rel in (arch["deliverables"][0], dev["deliverables"][0], art["deliverables"][0],
                qa["deliverables"][0], docs["deliverables"][0]):
        full = project_path / rel
        assert full.is_file() and full.stat().st_size > 0, f"成果文件缺失: {rel}"
    svg = (project_path / art["deliverables"][0]).read_text(encoding="utf-8")
    assert svg.lstrip().startswith("<svg") and "</svg>" in svg
    src_file = project_path / dev["deliverables"][0]
    check = subprocess.run(
        [__import__("sys").executable, "-m", "py_compile", str(src_file)],
        capture_output=True, encoding="utf-8", errors="replace", timeout=30,
    )
    assert check.returncode == 0, check.stderr
    assert not list((project_path / ".quotaforge" / "worktrees").glob("task-*")) or all(
        not p.exists() for p in (project_path / ".quotaforge" / "worktrees").glob("task-*"))
    assert git(project_path, "status", "--porcelain").strip() == ""
    assert git(project_path, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"
    log = git(project_path, "log", "--oneline")
    assert log.count("qf: merge") == 5
    assert len(git(project_path, "worktree", "list", "--porcelain").split("worktree ")) == 2  # main only
    # no remote push happened / no remote configured
    assert git(project_path, "remote").strip() == ""

    # 7. artifacts & usage APIs reflect real state
    arts = (await client.get("/api/artifacts", params={"project_id": project["id"]})).json()["artifacts"]
    assert len(arts) >= 5
    kinds = {a["kind"] for a in arts}
    assert {"code", "doc", "art"} <= kinds
    art_row = next(a for a in arts if a["kind"] == "art")
    content = await client.get(f"/api/artifacts/{art_row['id']}/content")
    assert content.status_code == 200
    assert content.headers["content-type"].startswith("image/svg+xml")
    assert b"<svg" in content.content
    assert len(art_row["sha256"]) == 64 and art_row["version"] >= 1

    usage = (await client.get("/api/usage/summary", params={"project_id": project["id"]})).json()
    assert usage["totals"]["records"] >= 10  # 5 executions + 5 audits
    assert usage["totals"]["credits"] > 0
    assert usage["totals"]["tokens_total"] > 0
    groups = {g["group"]: g["items"] for g in usage["groups"]}
    assert len(groups["provider"]) == 1 and groups["provider"][0]["is_estimated"] is True
    assert len(groups["role"]) >= 5
    assert {i["label"] for i in groups["project"]} == {"e2e-alpha"}
    mock_quota = next(a for a in usage["accounts"] if a["account_id"] == account["id"])
    assert mock_quota["quota"]["used"] > 0
    assert mock_quota["quota"]["remaining"] == pytest.approx(1000 - mock_quota["quota"]["used"], abs=0.01)
    assert mock_quota["quota"]["source"] == "simulated"

    # task list by project & dashboard
    board = (await client.get("/api/tasks", params={"project_id": project["id"]})).json()["tasks"]
    assert all(t["status"] == "done" for t in board)
    dash = (await client.get("/api/dashboard")).json()
    assert dash["counts"]["tasks_by_status"].get("done", 0) >= 5
    assert any(a["task_id"] == dev["id"] for a in dash["recent_artifacts"])
