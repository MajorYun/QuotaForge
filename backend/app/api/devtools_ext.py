"""Development tools extension endpoints: real Python pdb debug sessions."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Project
from ..services import debug_session, security_audit
from .deps import get_db

router = APIRouter(prefix="/api", tags=["devtools"])


class DebugStartIn(BaseModel):
    script: str = Field(min_length=1, max_length=400)
    args: list[str] = Field(default_factory=list)


class DebugCommandIn(BaseModel):
    session_id: str = Field(min_length=1, max_length=80)
    command: str = Field(min_length=1, max_length=400)


class DebugStopIn(BaseModel):
    session_id: str | None = Field(default=None, max_length=80)


async def _project(db: AsyncSession, project_id: int) -> Project:
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    return project


@router.post("/projects/{project_id}/debug/start")
async def debug_start(project_id: int, payload: DebugStartIn, db: AsyncSession = Depends(get_db)):
    """Start a real ``python -m pdb`` session on a project script (isolated in the project dir)."""
    project = await _project(db, project_id)
    session = debug_session.start_session(project_id, project.path, payload.script, payload.args)
    await security_audit.record_event(
        db,
        kind="permission",
        severity="info",
        actor="user",
        subject=f"project:{project_id}",
        action="debug.start",
        detail=f"启动 Python pdb 调试会话：{payload.script}",
        scope="project",
        outcome="ok",
    )
    return session


@router.post("/projects/{project_id}/debug/command")
async def debug_command(project_id: int, payload: DebugCommandIn, db: AsyncSession = Depends(get_db)):
    await _project(db, project_id)
    session = next((s for s in debug_session.SESSIONS.values() if s.id == payload.session_id), None)
    if session is None or session.project_id != project_id:
        raise HTTPException(status_code=404, detail="调试会话不存在或已结束")
    return debug_session.send_command(payload.session_id, payload.command)


@router.post("/projects/{project_id}/debug/stop")
async def debug_stop(project_id: int, payload: DebugStopIn, db: AsyncSession = Depends(get_db)):
    project = await _project(db, project_id)
    result = debug_session.stop_session(payload.session_id, project_id=project_id)
    await security_audit.record_event(
        db,
        kind="permission",
        severity="info",
        actor="user",
        subject=f"project:{project_id}",
        action="debug.stop",
        detail=f"结束调试会话（{result['stopped']} 个）",
        scope="project",
        outcome="ok",
    )
    return result


@router.get("/projects/{project_id}/debug/session")
async def debug_session_get(project_id: int, db: AsyncSession = Depends(get_db)):
    await _project(db, project_id)
    return debug_session.current_session(project_id)
