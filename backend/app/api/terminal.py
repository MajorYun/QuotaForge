"""Workbench terminal endpoints: guarded test commands and an interactive loopback PTY."""
from __future__ import annotations

import asyncio
import base64
import json
import shutil
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..command_guard import parse_command, CommandRejected
from ..models import Project
from ..services import terminal as terminal_service
from ..services.terminal import PtyBridge, TerminalError
from .deps import get_db

router = APIRouter(prefix="/api", tags=["terminal"])


class RunCommandBody(BaseModel):
    command: str = Field(min_length=1, max_length=600)
    cwd: str | None = None
    timeout: int = Field(default=120, ge=1, le=1800)


class ValidateCommandBody(BaseModel):
    command: str = Field(min_length=1, max_length=600)


async def _project_or_404(db: AsyncSession, project_id: int) -> Project:
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    return project


@router.post("/projects/{project_id}/commands/validate")
async def validate_command(project_id: int, payload: ValidateCommandBody, db: AsyncSession = Depends(get_db)):
    await _project_or_404(db, project_id)
    try:
        argv = parse_command(payload.command)
    except CommandRejected as exc:
        return {"ok": False, "code": exc.code, "message": str(exc), "argv": []}
    return {"ok": True, "code": None, "message": "命令通过只读守卫校验（仅允许白名单程序、无 shell 元字符）", "argv": argv}


@router.post("/projects/{project_id}/commands/run")
async def run_command(project_id: int, payload: RunCommandBody, db: AsyncSession = Depends(get_db)):
    project = await _project_or_404(db, project_id)
    try:
        result = await terminal_service.run_command(payload.command, payload.cwd or project.path, project.path, payload.timeout)
    except TerminalError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result


@router.get("/terminal/info")
async def terminal_info():
    info = terminal_service.terminal_backend_info()
    return {"backend": info, "desktop_native": "tauri-conpty（桌面端优先）", "guard": "交互式终端以当前用户权限运行；测试命令走只读守卫白名单"}


@router.websocket("/ws/terminal")
async def terminal_ws(websocket: WebSocket):
    """Interactive terminal. Only bound to loopback (the backend never listens publicly by default)."""
    await websocket.accept()
    project_id = websocket.query_params.get("project_id")
    if not project_id or not project_id.isdigit():
        await websocket.send_text(json.dumps({"type": "error", "code": "project_required", "message": "缺少 project_id"}))
        await websocket.close()
        return

    from ..db import SessionLocal as session_factory

    backend = terminal_service.terminal_backend_info()
    if backend["pty"] == "unavailable":
        await websocket.send_text(json.dumps({
            "type": "error", "code": "pty_unavailable",
            "message": "当前后端进程没有可用的 PTY 实现（Windows 需要 pywinpty）。测试与诊断面板仍可使用。",
        }))
        await websocket.close()
        return

    # validate project before spawning anything
    try:
        async with session_factory() as db:
            project = await db.get(Project, int(project_id))
            if project is None:
                await websocket.send_text(json.dumps({"type": "error", "code": "project_missing", "message": "项目不存在"}))
                await websocket.close()
                return
            root, project_name = project.path, project.name
    except Exception as exc:  # pragma: no cover
        await websocket.send_text(json.dumps({"type": "error", "code": "project_lookup_failed", "message": str(exc)}))
        await websocket.close()
        return

    if not Path(root).is_dir():
        await websocket.send_text(json.dumps({"type": "error", "code": "project_path_missing", "message": f"项目目录不存在：{root}"}))
        await websocket.close()
        return

    try:
        session = terminal_service.make_session(root, root, platform="auto", cols=100, rows=30)
    except TerminalError as exc:
        await websocket.send_text(json.dumps({"type": "error", "code": exc.code, "message": str(exc)}))
        await websocket.close()
        return
    except Exception as exc:  # pragma: no cover
        await websocket.send_text(json.dumps({"type": "error", "code": "pty_spawn_failed", "message": str(exc)}))
        await websocket.close()
        return

    bridge = PtyBridge(session)
    await websocket.send_text(json.dumps({
        "type": "ready", "backend": backend["pty"], "shell": session.shell_name, "cwd": root,
        "project": project_name, "shell_path": shutil.which(session.shell_name.replace("cmd.exe", "cmd")) or session.shell_name,
    }))

    async def pump_output() -> None:
        while True:
            data = await bridge.read()
            if data is None:
                break
            if data == b"":
                continue
            try:
                await websocket.send_text(json.dumps({"type": "data", "data": base64.b64encode(data).decode("ascii")}))
            except Exception:
                break
        try:
            await websocket.send_text(json.dumps({"type": "exit", "code": session.exit_code()}))
        except Exception:
            pass

    async def pump_control() -> None:
        while True:
            raw = await websocket.receive_text()
            try:
                frame = json.loads(raw)
            except Exception:
                continue
            kind = frame.get("type")
            if kind == "input":
                raw_in = frame.get("data", "")
                try:
                    payload = base64.b64decode(str(raw_in), validate=True)
                except Exception:
                    payload = str(raw_in).encode("utf-8")
                await bridge.write(payload)
            elif kind == "resize":
                await bridge.resize(int(frame.get("cols", 100)), int(frame.get("rows", 30)))
            elif kind == "ping":
                try:
                    await websocket.send_text(json.dumps({"type": "pong"}))
                except Exception:
                    break

    out_task = asyncio.create_task(pump_output())
    try:
        await pump_control()
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        bridge.stop()
        out_task.cancel()
        try:
            await out_task
        except BaseException:
            pass
