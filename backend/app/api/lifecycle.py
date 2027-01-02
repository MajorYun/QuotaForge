"""Desktop lifecycle, tray state and signed-update gate endpoints (P1-08/P1-09)."""
from __future__ import annotations

import asyncio
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..services import update_gate
from ..services.lifecycle import LifecycleController, LifecycleError
from .deps import get_bus, get_db, get_engine

router = APIRouter(prefix="/api", tags=["lifecycle"])


def _controller(request: Request) -> LifecycleController:
    state = request.app.state
    engine = state.engine
    current = getattr(state, "lifecycle", None)
    if current is None or current.engine is not engine:
        current = LifecycleController(engine, state.bus, get_settings())
        state.lifecycle = current
    return current


class TrayIn(BaseModel):
    action: str = Field(pattern="^(hide|restore|probe)$")
    trayAvailable: bool = False


class QuitIn(BaseModel):
    mode: str = Field(pattern="^(wait|stop|cancel)$")
    waitSeconds: float = Field(default=0.0, ge=0, le=120)


class UpdateCheckIn(BaseModel):
    networkMode: str = Field(default="direct", pattern="^(direct|system)$")
    channel: str = Field(default="stable", pattern="^(stable|preview)$")
    arch: str = Field(default="x64", pattern="^(x64|arm64)$")
    currentVersion: Optional[str] = None


class UpdateConfirmIn(BaseModel):
    channel: str = Field(pattern="^(stable|preview)$")
    offer: dict
    arch: str = Field(default="x64", pattern="^(x64|arm64)$")
    currentVersion: Optional[str] = None


class UpdateVerifyIn(UpdateConfirmIn):
    confirmationId: str = Field(min_length=1, max_length=80)


class UpdateTransitionIn(BaseModel):
    event: str = Field(min_length=1, max_length=40)
    detail: Optional[dict] = None


class UpdateHealthIn(BaseModel):
    expectedVersion: str = Field(min_length=1, max_length=60)
    previous: dict = Field(default_factory=dict)
    bindHost: Optional[str] = None
    bindPort: Optional[int] = None


@router.get("/lifecycle/state")
async def lifecycle_state(request: Request, db: AsyncSession = Depends(get_db)):
    return await _controller(request).snapshot(db)


@router.post("/lifecycle/tray")
async def lifecycle_tray(payload: TrayIn, request: Request, db: AsyncSession = Depends(get_db)):
    controller = _controller(request)
    try:
        return await controller.set_tray(db, action=payload.action, tray_available=payload.trayAvailable)
    except LifecycleError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from None


@router.post("/lifecycle/quit")
async def lifecycle_quit(payload: QuitIn, request: Request, db: AsyncSession = Depends(get_db)):
    controller = _controller(request)
    try:
        return await controller.quit_intent(db, mode=payload.mode, wait_seconds=payload.waitSeconds)
    except LifecycleError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from None


# ---------------------------------------------------------------------------
# update gate
# ---------------------------------------------------------------------------

@router.get("/updates/status")
async def update_status(request: Request, db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    cache_all: dict = await update_gate._get_setting(db, update_gate.CACHE_SETTING, {})
    state = await update_gate.current_state(db)
    capability = update_gate.channel_capability(settings)
    return {
        "state": state.get("state", "idle"),
        "history": state.get("history", []),
        "detail": state.get("detail", {}),
        "channels": list(update_gate.CHANNELS),
        "repository": update_gate.REPO,
        "releasePage": update_gate.RELEASES_HTML,
        "install": capability,
        "cache": cache_all if isinstance(cache_all, dict) else {},
        "confirmation": await update_gate._get_setting(db, update_gate.CONFIRM_SETTING, {}),
        "version": settings.version,
    }


@router.post("/updates/check")
async def update_check(payload: UpdateCheckIn, request: Request, db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    current = payload.currentVersion or settings.version
    lock = getattr(request.app.state, "update_check_lock", None)
    if lock is None:
        lock = asyncio.Lock()
        request.app.state.update_check_lock = lock
    if lock.locked():
        raise HTTPException(status_code=409, detail={
            "code": "update_check_busy", "message": "已有更新检查正在进行，请稍后再试"})
    async with lock:
        try:
            result = await update_gate.check_update(
                db, channel=payload.channel, current_version=current, arch=payload.arch, settings=settings,
                network_mode=payload.networkMode)
        except update_gate.UpdateGateError as exc:
            raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from None
        request.app.state.update_last = result
        return result


@router.post("/updates/confirm")
async def update_confirm(payload: UpdateConfirmIn, db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    current = payload.currentVersion or settings.version
    try:
        return await update_gate.confirm_offer(
            db, channel=payload.channel, offer=payload.offer, current_version=current,
            arch=payload.arch, settings=settings)
    except update_gate.UpdateGateError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from None


@router.post("/updates/verify-install")
async def update_verify_install(payload: UpdateVerifyIn, db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    current = payload.currentVersion or settings.version
    return await update_gate.verify_before_install(
        db, channel=payload.channel, offer=payload.offer, confirmation_id=payload.confirmationId,
        current_version=current, arch=payload.arch, settings=settings)


@router.post("/updates/transition")
async def update_transition(payload: UpdateTransitionIn, db: AsyncSession = Depends(get_db)):
    try:
        return await update_gate.transition(db, payload.event, payload.detail)
    except update_gate.UpdateGateError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from None


@router.post("/updates/backup")
async def update_backup(request: Request, db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    controller = _controller(request)
    current = str((await update_gate.current_state(db)).get("state") or "idle")
    if current not in ("available", "confirmed"):
        raise HTTPException(status_code=409, detail={
            "code": "invalid_transition",
            "message": f"当前更新状态（{current}）不能开始安装前备份，请先检查并确认报价"})
    if current == "available":
        raise HTTPException(status_code=409, detail={
            "code": "not_confirmed", "message": "安装前必须先由用户确认当前报价"})
    if not await controller.reserve_update():
        raise HTTPException(status_code=409, detail={
            "code": "update_busy", "message": "仍有活动任务或退出流程进行中，无法进入安装前备份"})
    try:
        fingerprint = await update_gate.database_fingerprint(db)
        await update_gate.transition(db, "downloading")
        await update_gate.transition(db, "verified")
        await update_gate.transition(db, "draining")
        db_path = settings.data_dir / "quotaforge.db"
        backup = update_gate.backup_before_update(settings.data_dir, db_path, fingerprint)
        await update_gate.transition(db, "backed_up", {"backupPath": backup["backupPath"]})
        return backup
    except update_gate.UpdateGateError as exc:
        await controller.abort_update()
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from None
    except Exception as exc:  # noqa: BLE001
        await controller.abort_update()
        raise HTTPException(status_code=500, detail={
            "code": "backup_failed", "message": f"备份失败：{type(exc).__name__}"}) from None


@router.post("/updates/verify-restore")
async def update_verify_restore(backupPath: str, manifestPath: Optional[str] = None):
    from pathlib import Path

    db_path = Path(backupPath)
    manifest = Path(manifestPath) if manifestPath else db_path.with_suffix(".json")
    return update_gate.verify_restore(db_path, manifest)


@router.post("/updates/health-check")
async def update_health_check(payload: UpdateHealthIn, request: Request, db: AsyncSession = Depends(get_db)):
    settings = get_settings()
    return await update_gate.post_update_health(
        db, expected_version=payload.expectedVersion, app_version=settings.version,
        pre=payload.previous, bind_host=payload.bindHost or settings.host,
        bind_port=payload.bindPort if payload.bindPort is not None else settings.port,
        settings=settings)
