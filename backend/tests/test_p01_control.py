"""P0-10: idempotent task control intents, cancellation priority and late results."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import ControlIntent, Task, TaskEvent
from tests.helpers import (
    confirm_plan, create_project, create_team, generate_plan, get_tasks, set_scenario,
    wait_task_status, wait_until,
)
from app.services.control import ControlError
from app.services import control


async def _manual_task(client, project_id: int, team: dict, title="控制任务", deliverable="src/ctrl.py"):
    role = next(r for r in team["roles"] if r["template_key"] == "developer")
    r = await client.post(f"/api/projects/{project_id}/tasks", json={
        "title": title, "role_id": role["id"], "allowed_paths": ["src/"],
        "deliverables": [deliverable], "max_retries": 0, "acceptance_criteria": ["测试"]})
    assert r.status_code == 201, r.text
    return r.json()


async def _inactive(client, task_id):
    detail = (await client.get(f"/api/tasks/{task_id}")).json()
    return True if detail["active"] is False else None


@pytest.mark.asyncio
async def test_steer_idempotency_revision_and_terminal_state(client, project_tmp):
    team = await create_team(client, "control")
    project = await create_project(client, project_tmp, "p01-control", team["id"])
    task = await _manual_task(client, project["id"], team)
    base = f"/api/tasks/{task['id']}/control"
    first = await client.post(base, json={"commandId": "cmd-1", "action": "steer",
                                         "expectedRevision": task["revision"], "payload": {"message": "优先修复测试"}})
    assert first.status_code == 200, first.text
    data = first.json()
    assert data["accepted"] is True and data["status"] == "completed" and data["duplicate"] is False
    assert data["result"]["queued"] is True
    # Same commandId with identical payload returns the original result.
    dup = await client.post(base, json={"commandId": "cmd-1", "action": "steer",
                                       "expectedRevision": task["revision"], "payload": {"message": "优先修复测试"}})
    assert dup.status_code == 200 and dup.json()["duplicate"] is True
    assert dup.json()["operationId"] == data["operationId"]
    # Same commandId with different payload is a conflict.
    conflict = await client.post(base, json={"commandId": "cmd-1", "action": "steer",
                                            "expectedRevision": task["revision"], "payload": {"message": "换内容"}})
    assert conflict.status_code == 409
    # Stale expectedRevision rejected.
    stale = await client.post(base, json={"commandId": "cmd-2", "action": "pause",
                                         "expectedRevision": 0})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "stale_revision"
    # Query status by command id.
    status = await client.get(f"{base}/cmd-1")
    assert status.status_code == 200 and status.json()["commandId"] == "cmd-1"
    # Invalid steer message is validated before persistence.
    bad = await client.post(base, json={"commandId": "cmd-bad", "action": "steer", "payload": {"message": " "}})
    assert bad.status_code == 422
    # Cancel the draft, then all further controls are rejected as terminal.
    cancel = await client.post(base, json={"commandId": "cmd-cancel", "action": "cancel"})
    assert cancel.status_code == 200, cancel.text
    assert cancel.json()["result"]["taskStatus"] == "cancelled"
    after = await client.post(base, json={"commandId": "cmd-3", "action": "steer", "payload": {"message": "迟到"}})
    assert after.status_code == 409 and after.json()["detail"]["code"] == "terminal_state"
    # Even a previously accepted queued intent cannot resurrect a terminal task.
    async with SessionLocal() as db:
        for intent in await db.scalars(select(ControlIntent).where(ControlIntent.task_id == task["id"])):
            assert intent.status in ("completed", "failed", "stop_unconfirmed")


@pytest.mark.asyncio
async def test_cancel_priority_over_pause_and_stop_unconfirmed(client, project_tmp, monkeypatch):
    team = await create_team(client, "priority")
    project = await create_project(client, project_tmp, "p01-priority", team["id"])
    engine = client.app_engine
    # Keep the manual pending task from being picked up by the background scheduler
    # while this test drives the control contract with a deliberately stuck runner.
    engine.freeze_dispatch()
    try:
        task = await _manual_task(client, project["id"], team, "优先级任务", "src/p.py")
        async with SessionLocal() as db:
            db.add(ControlIntent(task_id=task["id"], command_id="pending-cancel", action="cancel",
                                 payload_digest="x", status="accepted"))
            await db.commit()
        blocked = await client.post(f"/api/tasks/{task['id']}/control", json={
            "commandId": "pause-1", "action": "pause"})
        assert blocked.status_code == 409 and blocked.json()["detail"]["code"] == "cancel_pending"
        # Stop that could not be confirmed must not be reported as successful cancellation.

        async def not_stopped(task_id):
            async with SessionLocal() as db:
                row = await db.get(Task, task_id)
                row.status = "paused"
                await db.commit()
                return row

        monkeypatch.setattr(engine, "cancel_task", not_stopped)
        stuck = asyncio.get_running_loop().create_future()
        engine._active[task["id"]] = stuck
        try:
            result = await client.post(f"/api/tasks/{task['id']}/control", json={
                "commandId": "cancel-unconfirmed", "action": "cancel"})
            assert result.status_code == 200, result.text
            body = result.json()
            assert body["status"] == "stop_unconfirmed" and body["result"]["stopped"] is False
        finally:
            engine._active.pop(task["id"], None)
    finally:
        engine.unfreeze_dispatch()


@pytest.mark.asyncio
async def test_running_task_pause_resume_cancel_via_control(client, tmp_path):
    from tests.helpers import get_mock
    mock, account = await get_mock(client)
    await set_scenario(client, account["id"], "normal", mock["id"], step_delay=0.4)
    team = await create_team(client, "runtime-control", "normal")
    project = await create_project(client, tmp_path, "runtime-control", team["id"])
    task = await _manual_task(client, project["id"], team, "慢速控制任务", "src/slow.py")
    await wait_task_status(client, task["id"], {"running"})
    # Pause through the control contract; worktree and session survive.
    paused = await client.post(f"/api/tasks/{task['id']}/control", json={
        "commandId": "pause-run", "action": "pause"})
    assert paused.status_code == 200, paused.text
    assert paused.json()["result"]["taskStatus"] == "paused"
    detail = (await client.get(f"/api/tasks/{task['id']}")).json()
    assert detail["status"] == "paused" and detail["active"] is False
    # Resume through control.
    resumed = await client.post(f"/api/tasks/{task['id']}/control", json={
        "commandId": "resume-run", "action": "resume"})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["result"]["taskStatus"] in ("pending", "running")
    # Cancel through control while active; only one writer remains.
    cancelled = await client.post(f"/api/tasks/{task['id']}/control", json={
        "commandId": "cancel-run", "action": "cancel"})
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] in ("completed", "stop_unconfirmed")
    assert cancelled.json()["result"]["taskStatus"] == "cancelled"
    await wait_until(lambda: _inactive(client, task["id"]), timeout=10, desc="取消后运行退出")
    final = (await client.get(f"/api/tasks/{task['id']}")).json()
    assert final["status"] == "cancelled" and final["active"] is False
    async with SessionLocal() as db:
        events = list(await db.scalars(select(TaskEvent).where(
            TaskEvent.task_id == task["id"], TaskEvent.type == "control")))
        assert len(events) >= 6


@pytest.mark.asyncio
async def test_stale_run_id_rejected(client, project_tmp):
    team = await create_team(client, "stale-run")
    project = await create_project(client, project_tmp, "p01-stale-run", team["id"])
    task = await _manual_task(client, project["id"], team)
    r = await client.post(f"/api/tasks/{task['id']}/control", json={
        "commandId": "stale-run-1", "action": "pause", "runId": 99999})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "stale_run"
    assert (await client.post(f"/api/tasks/{task['id']}/control", json={
        "commandId": "x", "action": "delete"})).status_code == 422


@pytest.mark.asyncio
async def test_cancel_unconfirmed_when_slot_missing_and_task_not_terminal(client, project_tmp, monkeypatch):
    """Regression: a missing active slot must not turn an unconfirmed cancel into success.

    A finishing runner used to pop the active slot unconditionally. After that the
    cancel handler saw no runner and reported ``completed`` even though the task was
    still paused (not terminal) and the stop was never confirmed.
    """
    team = await create_team(client, "missing-slot")
    project = await create_project(client, project_tmp, "p01-missing-slot", team["id"])
    engine = client.app_engine
    engine.freeze_dispatch()
    try:
        task = await _manual_task(client, project["id"], team, "无槽位取消", "src/p.py")

        async def not_stopped(task_id):
            async with SessionLocal() as db:
                row = await db.get(Task, task_id)
                row.status = "paused"
                await db.commit()
                return row

        monkeypatch.setattr(engine, "cancel_task", not_stopped)
        engine._active.pop(task["id"], None)
        result = await client.post(f"/api/tasks/{task['id']}/control", json={
            "commandId": "cancel-missing-slot", "action": "cancel"})
        assert result.status_code == 200, result.text
        body = result.json()
        assert body["status"] == "stop_unconfirmed"
        assert body["result"]["stopped"] is False
        assert body["result"]["taskStatus"] == "paused"
    finally:
        engine.unfreeze_dispatch()


@pytest.mark.asyncio
async def test_cancel_reports_stopped_only_when_runner_exited_and_task_terminal(client, project_tmp, monkeypatch):
    team = await create_team(client, "confirmed-stop")
    project = await create_project(client, project_tmp, "p01-confirmed-stop", team["id"])
    engine = client.app_engine
    engine.freeze_dispatch()
    try:
        task = await _manual_task(client, project["id"], team, "确认停止", "src/p.py")
        runner = asyncio.get_running_loop().create_future()
        engine._active[task["id"]] = runner

        async def stopped(task_id):
            async with SessionLocal() as db:
                row = await db.get(Task, task_id)
                row.status = "cancelled"
                await db.commit()
            if not runner.done():
                runner.set_result(None)
            return row

        monkeypatch.setattr(engine, "cancel_task", stopped)
        try:
            result = await client.post(f"/api/tasks/{task['id']}/control", json={
                "commandId": "cancel-confirmed", "action": "cancel"})
            assert result.status_code == 200, result.text
            body = result.json()
            assert body["status"] == "completed"
            assert body["result"]["stopped"] is True
            assert body["result"]["taskStatus"] == "cancelled"
        finally:
            engine._active.pop(task["id"], None)
    finally:
        engine.unfreeze_dispatch()


@pytest.mark.asyncio
async def test_runner_release_only_clears_its_own_slot(client):
    """A stale runner exiting must not evict a replacement slot for the same task id."""
    engine = client.app_engine
    task_id = 987654
    slot = asyncio.get_running_loop().create_future()
    engine._active[task_id] = slot
    try:
        async def stale_runner():
            engine._release_runner(task_id)

        await asyncio.create_task(stale_runner())
        assert engine._active.get(task_id) is slot

        async def owning_runner():
            engine._active[task_id] = asyncio.current_task()
            engine._release_runner(task_id)

        await asyncio.create_task(owning_runner())
        assert task_id not in engine._active
    finally:
        engine._active.pop(task_id, None)
        if not slot.done():
            slot.cancel()


@pytest.mark.asyncio
async def test_cancel_reason_takes_priority_over_pause(client):
    engine = client.app_engine
    task_id = 424242
    try:
        engine._control[task_id] = "cancel"
        engine._mark_control(task_id, "pause")
        engine._mark_control(task_id, "shutdown")
        assert engine._control[task_id] == "cancel"
        engine._control.pop(task_id, None)
        engine._mark_control(task_id, "pause")
        engine._mark_control(task_id, "cancel")
        assert engine._control[task_id] == "cancel"
    finally:
        engine._control.pop(task_id, None)
