"""Desktop lifecycle state: visible ⇄ tray → draining → exited.

Backend owns the authoritative quit/tray state; the Tauri shell mirrors it. New scheduling is
frozen before draining, active tasks are waited for or safely stopped, account state is settled,
and an unconfirmed stop is reported explicitly (never a fake offline/exited state). Quit and
update installation share one mutex so they can never race each other.
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from sqlalchemy import func, select

from ..models import AppSetting, Reservation
from ..utils import iso, utcnow

CLOSE_BEHAVIORS = ("exit", "tray")
QUIT_MODES = ("wait", "stop", "cancel")
PHASES = ("visible", "tray", "draining", "exited")


class LifecycleError(RuntimeError):
    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **self.extra}


async def get_close_behavior(db: Any) -> str:
    row = await db.get(AppSetting, "close_behavior")
    value = row.value if row is not None else "exit"
    if isinstance(value, dict) and "value" in value:
        value = value["value"]
    return value if value in CLOSE_BEHAVIORS else "exit"


class LifecycleController:
    def __init__(self, engine: Any, bus: Any, settings: Any) -> None:
        self.engine = engine
        self.bus = bus
        self.settings = settings
        self.phase = "visible"
        self.tray_visible = False
        self.tray_available = False
        self.quit_mode: str | None = None
        self.quit_confirmed = False
        self.update_reserved = False
        self.last_receipt: dict | None = None
        self.last_error: dict | None = None
        self._lock = asyncio.Lock()
        self._quit_seq = 0

    # ------------------------------------------------------------------
    # snapshot
    # ------------------------------------------------------------------
    def _engine_state(self) -> str:
        if getattr(self.engine, "_stop", None) is not None and self.engine._stop.is_set():
            return "frozen"
        if getattr(self.engine, "_dispatch_frozen", False):
            return "frozen"
        return "running" if self.engine.active_task_ids() else "idle"

    async def snapshot(self, db: Any) -> dict:
        active_ids = list(self.engine.active_task_ids())
        active_tasks: list[dict] = []
        if active_ids:
            from ..models import Task

            rows = (await db.execute(select(Task).where(Task.id.in_(active_ids)))).scalars().all()
            active_tasks = [{"id": t.id, "title": t.title, "status": t.status} for t in rows]
            active_ids = [t["id"] for t in active_tasks] or active_ids
        pending_reservations = 0
        try:
            pending_reservations = int(await db.scalar(
                select(func.count(Reservation.id)).where(Reservation.state == "reserved")) or 0)
        except Exception:
            pending_reservations = 0
        engine_state = self._engine_state()
        if self.last_error:
            tray_status = "error"
        elif active_ids:
            tray_status = "running"
        elif engine_state == "frozen" or self.phase == "draining":
            tray_status = "paused"
        else:
            tray_status = "idle"
        return {
            "phase": self.phase,
            "trayVisible": self.tray_visible,
            "trayAvailable": self.tray_available,
            "trayStatus": tray_status,
            "trayLabel": {
                "idle": "空闲", "running": f"运行中（{len(active_ids)} 个活动任务）",
                "paused": "已暂停调度", "error": "异常（需要处理）",
            }[tray_status],
            "closeBehavior": await get_close_behavior(db),
            "engineState": engine_state,
            "activeTaskIds": active_ids,
            "activeTasks": active_tasks,
            "pendingReservations": pending_reservations,
            "quitMode": self.quit_mode,
            "quitConfirmed": self.quit_confirmed,
            "updateReserved": self.update_reserved,
            "lastError": self.last_error,
            "lastReceipt": self.last_receipt,
            "updatedAt": iso(utcnow()),
        }

    # ------------------------------------------------------------------
    # update mutex
    # ------------------------------------------------------------------
    async def reserve_update(self) -> bool:
        async with self._lock:
            if self.update_reserved:
                return False
            if self.phase in ("draining", "exited"):
                return False
            ok = await self.engine.reserve_update()
            if ok:
                self.update_reserved = True
            return ok

    async def release_update(self) -> None:
        async with self._lock:
            self.update_reserved = False

    async def abort_update(self) -> None:
        """Release the update reservation after a failed pre-install step and resume dispatch."""
        async with self._lock:
            self.update_reserved = False
            fn = getattr(self.engine, "release_update_reservation", None)
            if fn is not None:
                await fn()

    # ------------------------------------------------------------------
    # tray
    # ------------------------------------------------------------------
    async def set_tray(self, db: Any, *, action: str, tray_available: bool) -> dict:
        if action not in ("hide", "restore", "probe"):
            raise LifecycleError(400, "invalid_tray_action", "托盘操作只能是 hide、restore 或 probe")
        self.tray_available = bool(tray_available)
        if action == "probe":
            return await self.snapshot(db)
        async with self._lock:
            if action == "hide":
                if self.phase == "exited":
                    raise LifecycleError(409, "already_exited", "应用已退出，不能隐藏窗口")
                if self.phase == "draining":
                    raise LifecycleError(409, "draining", "正在退出，不能隐藏到托盘")
                if not self.tray_available:
                    self.last_error = {"code": "tray_unavailable", "message": "系统托盘不可用，窗口保持可见"}
                    raise LifecycleError(409, "tray_unavailable", "系统托盘不可用，窗口保持可见（不会隐藏到不可恢复状态）")
                self.phase = "tray"
                self.tray_visible = True
                self.last_error = None
            else:
                if self.phase == "tray":
                    self.phase = "visible"
                elif self.phase == "visible":
                    self.phase = "visible"
                self.tray_visible = False
            self.bus.publish("lifecycle", {"phase": self.phase, "trayVisible": self.tray_visible})
            return await self.snapshot(db)

    # ------------------------------------------------------------------
    # quit flow
    # ------------------------------------------------------------------
    async def _stop_active(self, timeout: float = 8.0) -> None:
        """Ask active runners to stop at a safe checkpoint boundary (shutdown semantics)."""
        fn = getattr(self.engine, "stop_active_for_shutdown", None)
        if fn is not None:
            await fn(timeout=timeout)
            return
        for tid in list(self.engine.active_task_ids()):
            runner = self.engine._active.get(tid)
            if runner is not None and not runner.done():
                runner.cancel()
        active = list(self.engine._active.values())
        if active:
            try:
                await asyncio.wait_for(asyncio.gather(*active, return_exceptions=True), timeout=timeout)
            except asyncio.TimeoutError:
                pass

    async def _wait_idle(self, wait_seconds: float) -> list[int]:
        deadline = time.monotonic() + max(0.0, wait_seconds)
        active = list(self.engine.active_task_ids())
        while active and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
            active = list(self.engine.active_task_ids())
        return active

    async def _pending_writes(self, db: Any) -> int:
        try:
            return int(await db.scalar(
                select(func.count(Reservation.id)).where(Reservation.state == "reserved")) or 0)
        except Exception:
            return 0

    async def quit_intent(self, db: Any, *, mode: str, wait_seconds: float = 0.0) -> dict:
        if mode not in QUIT_MODES:
            raise LifecycleError(400, "invalid_quit_mode", "退出模式只能是 wait、stop 或 cancel")
        wait_seconds = max(0.0, min(float(wait_seconds or 0.0), 120.0))
        async with self._lock:
            self._quit_seq += 1
            quit_id = f"quit-{self._quit_seq}-{int(time.time() * 1000)}"
            if mode == "cancel":
                if self.update_reserved:
                    raise LifecycleError(409, "update_in_progress", "更新进行中，不能同时处理退出")
                if self.phase != "draining":
                    raise LifecycleError(409, "not_draining", "当前没有待确认的退出流程")
                self.engine.unfreeze_dispatch()
                self.phase = "tray" if self.tray_visible else "visible"
                self.quit_mode = None
                self.quit_confirmed = False
                self.last_error = None
                receipt = {"quitId": quit_id, "mode": "cancel", "cancelled": True, "confirmed": False,
                           "phase": self.phase, "message": "已取消退出，调度已恢复"}
                self.last_receipt = receipt
                self.bus.publish("lifecycle", {"phase": self.phase, "cancelled": True})
                snap = await self.snapshot(db)
                return {**snap, "cancelled": True, "confirmed": False, "quitId": quit_id,
                        "message": receipt["message"]}

            if self.phase == "exited":
                return {**(await self.snapshot(db)), "confirmed": True, "alreadyExited": True,
                        "quitId": quit_id, "message": "应用已处于退出状态"}
            if self.update_reserved:
                raise LifecycleError(409, "update_in_progress", "更新进行中，不能同时退出")
            if self.phase == "draining" and self.quit_mode == mode and mode == "wait" and wait_seconds <= 0:
                return {**(await self.snapshot(db)), "confirmed": False, "quitId": quit_id,
                        "message": self._busy_message(self.engine.active_task_ids())}

            await self.engine.freeze_dispatch()
            self.quit_mode = mode
            self.phase = "draining"
            self.quit_confirmed = False
            self.last_error = None
            self.bus.publish("lifecycle", {"phase": "draining", "mode": mode})
            active = list(self.engine.active_task_ids())
            if active and mode == "stop":
                await self._stop_active()
                active = await self._wait_idle(wait_seconds if wait_seconds > 0 else 0.0)
            elif active and mode == "wait":
                active = await self._wait_idle(wait_seconds)
            else:
                active = list(self.engine.active_task_ids())

            if active:
                self.quit_confirmed = False
                self.last_error = {
                    "code": "stop_unconfirmed",
                    "message": self._busy_message(active),
                    "activeTaskIds": active,
                }
                receipt = {
                    "quitId": quit_id, "mode": mode, "confirmed": False, "phase": "draining",
                    "reason": "active_tasks", "activeTaskIds": active,
                    "message": self._busy_message(active), "retryable": True, "at": iso(utcnow()),
                }
                self.last_receipt = receipt
                self.bus.publish("lifecycle", {"phase": "draining", **receipt})
                snap = await self.snapshot(db)
                return {**snap, "confirmed": False, "quitId": quit_id, "reason": "active_tasks",
                        "activeTaskIds": active, "message": receipt["message"], "retryable": True}

            pending = await self._pending_writes(db)
            if pending > 0:
                self.quit_confirmed = False
                message = f"仍有 {pending} 笔未决预算预留，账目尚未落盘，暂不退出"
                self.last_error = {"code": "pending_writes", "message": message}
                receipt = {
                    "quitId": quit_id, "mode": mode, "confirmed": False, "phase": "draining",
                    "reason": "pending_writes", "pendingReservations": pending,
                    "message": message, "retryable": True, "at": iso(utcnow()),
                }
                self.last_receipt = receipt
                self.bus.publish("lifecycle", {"phase": "draining", **receipt})
                snap = await self.snapshot(db)
                return {**snap, "confirmed": False, "quitId": quit_id, "reason": "pending_writes",
                        "pendingReservations": pending, "message": message, "retryable": True}

            self.phase = "exited"
            self.tray_visible = False
            self.quit_confirmed = True
            stop = getattr(self.engine, "stop", None)
            if stop is not None:
                await stop()
            receipt = {
                "quitId": quit_id, "mode": mode, "confirmed": True, "phase": "exited",
                "reason": None, "activeTaskIds": [], "pendingReservations": 0,
                "message": "已确认无活动任务与未决账目，已释放调度与端口，可安全退出",
                "at": iso(utcnow()),
            }
            self.last_receipt = receipt
            self.bus.publish("lifecycle", {"phase": "exited", "confirmed": True})
            snap = await self.snapshot(db)
            snap["phase"] = "exited"
            snap["engineState"] = "frozen"
            return {**snap, "confirmed": True, "quitId": quit_id, "message": receipt["message"]}

    @staticmethod
    def _busy_message(active: list[int]) -> str:
        if active:
            return f"仍有 {len(active)} 个活动任务（ID: {', '.join(str(x) for x in active)}）未确认停止；已冻结新调度，请等待完成、安全停止或取消退出"
        return "仍有未确认的停机状态"
