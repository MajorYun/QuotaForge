"""Idempotent task control intents (pause/resume/cancel/steer).

Intents are persisted before execution. Engine actions run outside the request
session and never under the engine mutex. A running cancel takes priority over
queued steer/pause commands.
"""
from __future__ import annotations

import asyncio
import hashlib
import json

from sqlalchemy import select, text

from ..models import ControlIntent, Task, TaskEvent, TaskRun
from ..utils import utcnow
from .engine import EngineError

ACTIONS = ("pause", "resume", "cancel", "steer")
TERMINAL = ("done", "failed", "cancelled")
ACTIVE_CANCEL = ("accepted", "completed")


class ControlError(Exception):
    def __init__(self, status_code: int, code: str, message: str, **extra):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra


def _digest(action: str, payload: dict, expected_revision, run_id) -> str:
    raw = json.dumps({"action": action, "payload": payload, "expectedRevision": expected_revision,
                      "runId": run_id}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _view(intent: ControlIntent, duplicate: bool = False) -> dict:
    return {
        "accepted": True, "duplicate": duplicate, "operationId": intent.id,
        "commandId": intent.command_id, "action": intent.action, "status": intent.status,
        "errorCode": intent.error_code, "result": intent.result or {},
        "taskId": intent.task_id, "createdAt": intent.created_at.isoformat() + "Z",
        "finishedAt": intent.finished_at.isoformat() + "Z" if intent.finished_at else None,
    }


async def submit(engine, task_id: int, *, command_id: str, action: str, payload: dict | None = None,
                 expected_revision: int | None = None, run_id: int | None = None, actor: str = "user") -> dict:
    payload = payload or {}
    if not isinstance(command_id, str) or not 1 <= len(command_id) <= 120:
        raise ControlError(422, "invalid_command_id", "commandId 长度需为 1–120")
    if action not in ACTIONS:
        raise ControlError(422, "invalid_action", f"不支持的插话/控制操作：{action}")
    if not isinstance(payload, dict):
        raise ControlError(422, "invalid_payload", "payload 必须是对象")
    if action == "steer":
        message = payload.get("message")
        if set(payload) != {"message"} or not isinstance(message, str) or not 1 <= len(message.strip()) <= 2000:
            raise ControlError(422, "invalid_message", "插话内容需为 1–2000 个字符")
        payload = {"message": message.strip()}
    elif payload:
        raise ControlError(422, "invalid_payload", "该操作不接受附加参数")

    digest = _digest(action, payload, expected_revision, run_id)
    async with engine.sf() as db:
        await db.execute(text("BEGIN IMMEDIATE"))
        task = await db.get(Task, task_id)
        if task is None:
            raise ControlError(404, "not_found", "任务不存在")
        existing = await db.scalar(select(ControlIntent).where(
            ControlIntent.task_id == task_id, ControlIntent.command_id == command_id))
        if existing is not None:
            if existing.payload_digest != digest:
                raise ControlError(409, "command_conflict", "相同 commandId 携带了不同操作或参数")
            return _view(existing, duplicate=True)
        if task.status in TERMINAL:
            raise ControlError(409, "terminal_state", f"任务处于终态（{task.status}），不能回写控制")
        if expected_revision is not None and expected_revision != task.revision:
            raise ControlError(409, "stale_revision", "任务版本已变化，请刷新后重试",
                               currentRevision=task.revision)
        if run_id is not None:
            latest_run = await db.scalar(select(TaskRun.id).where(TaskRun.task_id == task_id)
                                         .order_by(TaskRun.id.desc()).limit(1))
            if latest_run != run_id:
                raise ControlError(409, "stale_run", "运行已变化，请刷新后重试")
        if action != "cancel":
            pending_cancel = await db.scalar(select(ControlIntent.id).where(
                ControlIntent.task_id == task_id, ControlIntent.action == "cancel",
                ControlIntent.status.in_(ACTIVE_CANCEL)).limit(1))
            if pending_cancel is not None:
                raise ControlError(409, "cancel_pending", "任务正在取消，取消优先于其他控制")
        intent = ControlIntent(task_id=task_id, command_id=command_id, action=action, actor=actor,
                               payload_digest=digest, payload=payload, status="accepted")
        db.add(intent)
        task.revision = (task.revision or 1) + 1
        await db.flush()
        db.add(TaskEvent(project_id=task.project_id, task_id=task.id, type="control",
                         message=f"控制指令已接受：{action}",
                         payload={"commandId": command_id, "action": action, "status": "accepted",
                                  "operationId": intent.id}))
        await db.commit()
        intent_id = intent.id
        project_id = task.project_id

    status = "completed"
    error_code = None
    result: dict = {}
    try:
        if action == "pause":
            updated = await engine.pause_task(task_id)
            result = {"taskStatus": updated.status}
        elif action == "resume":
            updated = await engine.resume_task(task_id)
            result = {"taskStatus": updated.status}
        elif action == "cancel":
            # Capture the exact runner that owns the slot before cancelling: the task
            # runner clears its own slot on exit, so looking it up only afterwards can
            # lose the reference and falsely report a confirmed stop.
            active_slots = getattr(engine, "_active", None)
            runner_before = active_slots.get(task_id) if active_slots is not None else None
            updated = await engine.cancel_task(task_id)
            latest_slots = getattr(engine, "_active", None)
            if runner_before is not None:
                runner = runner_before
            elif latest_slots is not None:
                runner = latest_slots.get(task_id)
            else:
                runner = None
            for _ in range(40):
                if runner is None or runner.done():
                    break
                await asyncio.sleep(0.05)
            terminal = updated.status in ("cancelled", "done", "failed")
            stopped = (runner is None or runner.done()) and terminal
            if not stopped:
                status = "stop_unconfirmed"
                result = {"taskStatus": updated.status, "stopped": False,
                          "note": "停止尚未确认；已阻止再次派发，请稍候复查"}
            else:
                result = {"taskStatus": updated.status, "stopped": True}
        else:
            async with engine.sf() as db:
                task = await db.get(Task, task_id)
                if task is None or task.status in TERMINAL:
                    status, error_code = "failed", "terminal_state"
                    result = {"message": "任务已进入终态，插话未送达"}
                else:
                    message = payload["message"]
                    feedback = list(task.feedback or [])
                    feedback.append(f"运行中插话（{command_id}）：{message}")
                    task.feedback = feedback[-12:]
                    db.add(TaskEvent(project_id=task.project_id, task_id=task.id, type="steer",
                                     message="插话已排队，将在下一次安全检查点送入",
                                     payload={"commandId": command_id, "length": len(message),
                                              "status": "queued", "deliver": "checkpoint"}))
                    await db.commit()
                    result = {"taskStatus": task.status, "queued": True,
                              "deliver": "checkpoint", "message": "原生不支持中途注入，将在安全暂停/检查点送入"}
                    # Queued at the next checkpoint; pause the active run so the new
                    # message is evaluated before further progress.
                    if task_id in engine.active_task_ids():
                        updated = await engine.pause_task(task_id)
                        result["taskStatus"] = updated.status
                        result["checkpointPaused"] = True
    except EngineError as exc:
        status, error_code = "failed", exc.code
        result = {"message": str(exc)}
    except Exception:
        status, error_code = "failed", "internal_error"
        result = {"message": "控制执行失败，请稍后重试"}

    async with engine.sf() as db:
        intent = await db.get(ControlIntent, intent_id)
        intent.status = status
        intent.error_code = error_code
        intent.result = result
        intent.finished_at = utcnow()
        task = await db.get(Task, task_id)
        db.add(TaskEvent(project_id=project_id, task_id=task_id, type="control",
                         message=f"控制指令结果：{status}",
                         payload={"commandId": command_id, "action": action, "status": status,
                                  "errorCode": error_code}))
        await db.commit()
        return _view(intent)


async def status(engine, task_id: int, command_id: str) -> dict:
    async with engine.sf() as db:
        intent = await db.scalar(select(ControlIntent).where(
            ControlIntent.task_id == task_id, ControlIntent.command_id == command_id))
        if intent is None:
            raise ControlError(404, "not_found", "控制指令不存在")
        return _view(intent)
