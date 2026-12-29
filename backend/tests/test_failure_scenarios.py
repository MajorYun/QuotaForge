"""Failure-path acceptance: test failure, audit rejection, quota exhaustion, auth expiry."""
from __future__ import annotations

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


async def _approve_all(client, tasks):
    for t in tasks:
        r = await client.post(f"/api/tasks/{t['id']}/approve", json={})
        assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_test_failure_triggers_bounded_rework(client, tmp_path):
    await create_team(client, "返工测试团队", "test_fail_once")
    project = await create_project(client, tmp_path, "rework-tests", 1)
    plan = await generate_plan(client, project["id"], "实现库存扣减模块")
    await confirm_plan(client, plan["id"])
    tasks = await wait_all_tasks(client, project["id"], ("awaiting_approval",), timeout=60)
    assert len(tasks) == 5
    for t in tasks:
        assert t["retry_count"] == 1, t["title"]
        assert t["test_report"]["passed"] is True
        assert t["max_retries"] >= 1
    dev = next(t for t in tasks if t["role_template_key"] == "developer")
    detail = (await client.get(f"/api/tasks/{dev['id']}")).json()
    exec_runs = [r for r in detail["runs"] if r["phase"] == "execute"]
    assert len(exec_runs) == 2
    first = min(exec_runs, key=lambda r: r["attempt"])
    assert first["status"] == "failed" and first["error_code"] == "tests_failed"
    assert first["tests"]["passed"] is False
    cmd = first["tests"]["commands"][0]
    assert cmd["passed"] is False
    assert "SyntaxError" in cmd["output"] or "invalid syntax" in cmd["output"].lower()
    retry_events = [e for e in detail["events"] if e["type"] == "retry"]
    assert len(retry_events) == 1
    assert "返工" in retry_events[0]["message"]
    await _approve_all(client, tasks)
    assert all(t["status"] == "done" for t in await get_tasks(client, project["id"]))


@pytest.mark.asyncio
async def test_audit_rejection_triggers_rework_then_passes(client, tmp_path):
    await create_team(client, "审计返工团队", "audit_fail_once")
    project = await create_project(client, tmp_path, "audit-rework", 1)
    plan = await generate_plan(client, project["id"], "实现订单状态机")
    await confirm_plan(client, plan["id"])
    tasks = await wait_all_tasks(client, project["id"], ("awaiting_approval",), timeout=90)
    for t in tasks:
        assert t["retry_count"] == 1, t["title"]
        assert t["audit_report"]["round"] == 2
        assert t["audit_report"]["verdict"] == "pass"
        assert t["test_report"]["passed"] is True
    dev = next(t for t in tasks if t["role_template_key"] == "developer")
    detail = (await client.get(f"/api/tasks/{dev['id']}")).json()
    audit_events = [e for e in detail["events"] if e["type"] == "audit"]
    assert any("需要返工" in e["message"] for e in audit_events)
    assert any("通过" in e["message"] for e in audit_events)
    runs = detail["runs"]
    audits = [r for r in runs if r["phase"] == "audit"]
    assert len(audits) == 2
    feedback_events = [e for e in detail["events"] if e["type"] == "tool" and "write_file" in e["message"]]
    assert len(feedback_events) >= 2  # second attempt happened
    assert any("审计" in f for f in detail["feedback"])
    await _approve_all(client, tasks)


@pytest.mark.asyncio
async def test_quota_exhausted_pauses_and_resumes(client, tmp_path):
    mock, account = await get_mock(client)
    await set_scenario(client, account["id"], "quota_exhausted", mock["id"], step_delay=0.01)
    r = await client.post("/api/teams", json={"name": "额度团队", "account_id": account["id"]})
    assert r.status_code == 201
    team = r.json()
    project = await create_project(client, tmp_path, "quota-pause", team["id"])
    plan = await generate_plan(client, project["id"], "实现额度不足演示功能")
    await confirm_plan(client, plan["id"])
    tasks = await wait_all_tasks(client, project["id"], ("quota_exceeded",), timeout=45)
    assert len(tasks) == 5
    for t in tasks:
        assert t["status"] == "quota_exceeded"
        assert t["error_code"] in ("quota_exceeded",)
    accounts = (await client.get("/api/accounts")).json()["accounts"]
    acc = next(a for a in accounts if a["id"] == account["id"])
    assert acc["status"] == "quota_exceeded"
    arch = next(t for t in tasks if t["role_template_key"] == "architect")
    detail = (await client.get(f"/api/tasks/{arch['id']}")).json()
    assert any(e["type"] == "error" and e["payload"].get("code") == "quota_exceeded" for e in detail["events"])
    # state is preserved (not failed) and cannot resume while quota is still 0
    r = await client.post(f"/api/tasks/{arch['id']}/resume")
    assert r.status_code == 409
    # restore quota + scenario, then resume all
    r = await client.patch(f"/api/accounts/{account['id']}",
                           json={"config": {"scenario": "normal"}, "quota_limit": 5000, "quota_used_manual": 0})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "active"
    assert r.json()["quota"]["remaining"] == 5000
    await client.patch(f"/api/providers/{mock['id']}", json={"config": {"scenario": "normal", "step_delay": 0.01}})
    for t in tasks:
        r = await client.post(f"/api/tasks/{t['id']}/resume")
        assert r.status_code == 200, r.text
    done = await wait_all_tasks(client, project["id"], ("awaiting_approval",), timeout=60)
    assert len(done) == 5
    usage = (await client.get("/api/usage/summary")).json()
    quota = next(a for a in usage["accounts"] if a["account_id"] == account["id"])["quota"]
    assert quota["remaining"] < 5000


@pytest.mark.asyncio
async def test_auth_expired_blocks_until_account_restored(client, tmp_path):
    mock, account = await get_mock(client)
    await set_scenario(client, account["id"], "auth_expired", mock["id"], step_delay=0.01)
    team = (await client.post("/api/teams", json={"name": "授权团队", "account_id": account["id"]})).json()
    project = await create_project(client, tmp_path, "auth-block", team["id"])
    plan = await generate_plan(client, project["id"], "实现授权过期演示功能")
    await confirm_plan(client, plan["id"])
    tasks = await wait_all_tasks(client, project["id"], ("blocked",), timeout=45)
    assert len(tasks) == 5
    for t in tasks:
        assert t["error_code"] == "auth_expired"
    acc = next(a for a in (await client.get("/api/accounts")).json()["accounts"] if a["id"] == account["id"])
    assert acc["status"] == "auth_expired"
    # resume must fail until the account is restored
    r = await client.post(f"/api/tasks/{tasks[0]['id']}/resume")
    assert r.status_code == 409
    assert "授权" in r.json()["detail"]
    # restore: normal scenario + check connection
    await set_scenario(client, account["id"], "normal", mock["id"], step_delay=0.01)
    r = await client.post(f"/api/accounts/{account['id']}/check")
    assert r.status_code == 200 and r.json()["ok"] is True
    assert r.json()["account"]["status"] == "active"
    for t in tasks:
        r = await client.post(f"/api/tasks/{t['id']}/resume")
        assert r.status_code == 200, r.text
    done = await wait_all_tasks(client, project["id"], ("awaiting_approval",), timeout=60)
    assert len(done) == 5


@pytest.mark.asyncio
async def test_zero_task_budget_blocks_before_execution(client, tmp_path):
    team = await create_team(client, "预算团队", "normal")
    project = await create_project(client, tmp_path, "budget-zero", team["id"])
    dev_role = next(r for r in team["roles"] if r["template_key"] == "developer")
    r = await client.post(f"/api/projects/{project['id']}/tasks", json={
        "title": "预算为零的任务", "role_id": dev_role["id"],
        "allowed_paths": ["src/"], "deliverables": ["src/budget.py"],
        "budget_limit": 0.0, "max_retries": 0,
    })
    assert r.status_code == 201, r.text
    task = r.json()
    detail = await wait_until(
        lambda: _task_in(client, task["id"], "quota_exceeded"), timeout=15, desc="预算为零任务被拦截")
    assert detail["error_code"] == "budget_exhausted"
    assert any(e["type"] == "quota_exceeded" for e in detail["events"]) or detail["status"] == "quota_exceeded"


async def _task_in(client, task_id, status):
    data = (await client.get(f"/api/tasks/{task_id}")).json()
    return data if data["status"] == status else None
