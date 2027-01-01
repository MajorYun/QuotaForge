"""Task inspection, live events and user control endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Account, Artifact, ModelRecord, Project, Role, Task, TaskEvent, TaskRun
from ..serializers import event_to_dict, run_to_dict, task_to_dict
from .deps import get_db, get_engine
from .projects import task_payload

router = APIRouter(prefix="/api", tags=["tasks"])


class NoteBody(BaseModel):
    note: str = ""


async def _get_task(db: AsyncSession, task_id: int) -> Task:
    task = await db.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@router.get("/tasks")
async def list_tasks(project_id: int | None = None, status: str | None = Query(default=None),
                     db: AsyncSession = Depends(get_db)):
    q = select(Task)
    if project_id is not None:
        q = q.where(Task.project_id == project_id)
    if status:
        q = q.where(Task.status.in_(status.split(",")))
    tasks = (await db.execute(q.order_by(Task.project_id, Task.order_index, Task.id).limit(500))).scalars().all()
    return {"tasks": [await task_payload(db, t) for t in tasks]}


@router.get("/tasks/{task_id}")
async def get_task(task_id: int, db: AsyncSession = Depends(get_db), engine=Depends(get_engine)):
    task = await _get_task(db, task_id)
    data = await task_payload(db, task)
    runs = (await db.execute(select(TaskRun).where(TaskRun.task_id == task_id)
                             .order_by(TaskRun.id.desc()).limit(20))).scalars().all()
    events = (await db.execute(select(TaskEvent).where(TaskEvent.task_id == task_id)
                               .order_by(TaskEvent.id.desc()).limit(200))).scalars().all()
    artifacts = (await db.execute(select(Artifact).where(Artifact.task_id == task_id)
                                  .order_by(Artifact.id.desc()).limit(100))).scalars().all()
    from ..serializers import artifact_to_dict

    data["runs"] = [run_to_dict(r) for r in runs]
    data["events"] = [event_to_dict(e) for e in reversed(events)]
    data["artifacts"] = [artifact_to_dict(a) for a in artifacts]
    data["active"] = task_id in engine.active_task_ids()
    return data


@router.get("/tasks/{task_id}/events")
async def task_events(task_id: int, after_id: int = 0, limit: int = Query(default=200, le=500),
                      db: AsyncSession = Depends(get_db)):
    await _get_task(db, task_id)
    q = select(TaskEvent).where(TaskEvent.task_id == task_id, TaskEvent.id > after_id)
    rows = (await db.execute(q.order_by(TaskEvent.id.asc()).limit(limit))).scalars().all()
    events = [event_to_dict(e) for e in rows]
    return {"events": events, "last_id": events[-1]["id"] if events else after_id}


@router.get("/tasks/{task_id}/runs")
async def task_runs(task_id: int, db: AsyncSession = Depends(get_db)):
    await _get_task(db, task_id)
    runs = (await db.execute(select(TaskRun).where(TaskRun.task_id == task_id)
                             .order_by(TaskRun.id.desc()).limit(50))).scalars().all()
    data = []
    for r in runs:
        d = run_to_dict(r)
        d["diff"] = (d.get("diff") or "")[:20000]
        data.append(d)
    return {"runs": data}


@router.get("/tasks/{task_id}/diff")
async def task_diff(task_id: int, db: AsyncSession = Depends(get_db)):
    task = await _get_task(db, task_id)
    run = await db.scalar(select(TaskRun).where(TaskRun.task_id == task_id, TaskRun.phase == "execute")
                          .order_by(TaskRun.id.desc()).limit(1))
    diff = run.diff if run is not None else ""
    return {"task_id": task_id, "diff": diff, "stat": task.diff_stat or {},
            "branch": task.branch, "merged": bool(task.merged_at), "merge_commit": task.merge_commit}


@router.post("/tasks/{task_id}/pause")
async def pause_task(task_id: int, db: AsyncSession = Depends(get_db), engine=Depends(get_engine)):
    await _get_task(db, task_id)
    task = await engine.pause_task(task_id)
    return await task_payload(db, task)


@router.post("/tasks/{task_id}/resume")
async def resume_task(task_id: int, db: AsyncSession = Depends(get_db), engine=Depends(get_engine)):
    await _get_task(db, task_id)
    task = await engine.resume_task(task_id)
    return await task_payload(db, task)


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: int, db: AsyncSession = Depends(get_db), engine=Depends(get_engine)):
    await _get_task(db, task_id)
    task = await engine.cancel_task(task_id)
    return await task_payload(db, task)


@router.post("/tasks/{task_id}/retry")
async def retry_task(task_id: int, db: AsyncSession = Depends(get_db), engine=Depends(get_engine)):
    await _get_task(db, task_id)
    task = await engine.retry_task(task_id)
    return await task_payload(db, task)


@router.post("/tasks/{task_id}/approve")
async def approve_task(task_id: int, payload: NoteBody | None = None,
                       db: AsyncSession = Depends(get_db), engine=Depends(get_engine)):
    await _get_task(db, task_id)
    task = await engine.merge_task(task_id, actor="user", note=(payload.note if payload else ""))
    return await task_payload(db, task)


@router.post("/tasks/{task_id}/merge")
async def retry_merge_task(task_id: int, payload: NoteBody | None = None,
                           db: AsyncSession = Depends(get_db), engine=Depends(get_engine)):
    await _get_task(db, task_id)
    task = await engine.merge_task(task_id, actor="user", note=(payload.note if payload else "") or "重试合并")
    return await task_payload(db, task)


@router.post("/tasks/{task_id}/reject")
async def reject_task(task_id: int, payload: NoteBody, db: AsyncSession = Depends(get_db),
                      engine=Depends(get_engine)):
    await _get_task(db, task_id)
    task = await engine.reject_task(task_id, note=payload.note, actor="user")
    return await task_payload(db, task)


class ReassignBody(BaseModel):
    account_id: int
    note: str = ""


class OverrunBody(BaseModel):
    approved: bool = True
    note: str = ""
    scope: str = "task"  # task | account：账号范围才会解除账号预算开关


@router.get("/tasks/{task_id}/reassign-candidates")
async def reassign_candidates(task_id: int, db: AsyncSession = Depends(get_db), engine=Depends(get_engine)):
    """Legal alternatives (same platform, other active accounts with remaining quota)."""
    task = await _get_task(db, task_id)
    candidates = await engine.reassign_candidates(db, task)
    return {"task_id": task_id, "task_status": task.status, "error_code": task.error_code,
            "candidates": candidates,
            "note": "仅列出同一平台下其他可用账号；不会跨平台，也不会绕过平台额度限制"}


@router.post("/tasks/{task_id}/reassign")
async def reassign_task(task_id: int, payload: ReassignBody, db: AsyncSession = Depends(get_db),
                        engine=Depends(get_engine)):
    await _get_task(db, task_id)
    task = await engine.reassign_task(task_id, payload.account_id, actor="user", note=payload.note)
    return await task_payload(db, task)


@router.post("/tasks/{task_id}/budget-overrun")
async def budget_overrun(task_id: int, payload: OverrunBody, db: AsyncSession = Depends(get_db),
                         engine=Depends(get_engine)):
    await _get_task(db, task_id)
    task = await engine.approve_overrun(task_id, approved=payload.approved, actor="user", note=payload.note,
                                        scope=payload.scope)
    return await task_payload(db, task)


class TaskControlBody(BaseModel):
    commandId: str
    action: str
    expectedRevision: int | None = None
    runId: int | None = None
    payload: dict = {}


@router.post("/tasks/{task_id}/control")
async def control_task(task_id: int, body: TaskControlBody, engine=Depends(get_engine)):
    """Idempotent steer/pause/resume/cancel. Persists intent before executing."""
    from ..services import control as control_service
    from ..services.control import ControlError
    try:
        return await control_service.submit(
            engine, task_id, command_id=body.commandId, action=body.action, payload=body.payload,
            expected_revision=body.expectedRevision, run_id=body.runId, actor="user")
    except ControlError as exc:
        raise HTTPException(status_code=exc.status_code, detail={
            "code": exc.code, "message": exc.message, **exc.extra}) from None


@router.get("/tasks/{task_id}/control/{command_id}")
async def control_status(task_id: int, command_id: str, engine=Depends(get_engine)):
    from ..services import control as control_service
    from ..services.control import ControlError
    try:
        return await control_service.status(engine, task_id, command_id)
    except ControlError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from None
