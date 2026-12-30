"""Security centre endpoints (trusted sources, audit events, operation approvals)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from fastapi.responses import JSONResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ..services import security_audit as svc
from ..utils import iso, utcnow
from .deps import get_db

router = APIRouter(prefix="/api/security", tags=["security"])


@router.get("/overview")
async def security_overview(db: AsyncSession = Depends(get_db)):
    return await svc.security_overview(db)


@router.get("/sources")
async def list_sources(db: AsyncSession = Depends(get_db)):
    return await svc.list_sources(db)


@router.post("/sources", status_code=201)
async def create_source(payload: svc.SourceCreate, db: AsyncSession = Depends(get_db)):
    return await svc.create_source(payload, db)


@router.patch("/sources/{source_id}")
async def update_source(source_id: int, payload: svc.SourceUpdate, db: AsyncSession = Depends(get_db)):
    return await svc.update_source(source_id, payload, db)


@router.post("/sources/{source_id}/approve")
async def approve_source(source_id: int, db: AsyncSession = Depends(get_db)):
    return await svc.approve_source(source_id, db)


@router.post("/sources/{source_id}/disable")
async def disable_source(source_id: int, db: AsyncSession = Depends(get_db)):
    return await svc.disable_source(source_id, db)


@router.post("/sources/{source_id}/revoke")
async def revoke_source_trust(source_id: int, db: AsyncSession = Depends(get_db)):
    return await svc.revoke_source_trust(source_id, db)


@router.post("/sources/{source_id}/quarantine")
async def quarantine_source(source_id: int, db: AsyncSession = Depends(get_db)):
    """Quarantine a source: block enabling immediately, lock it and keep evidence."""
    return await svc.quarantine_source(source_id, db)


@router.get("/events")
async def list_events(
    db: AsyncSession = Depends(get_db),
    kind: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    query: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    before_id: int | None = Query(default=None, ge=1),
):
    return await svc.list_events(db=db, kind=kind, severity=severity, query=query, limit=limit, before_id=before_id)


@router.get("/events/export")
async def export_events(
    db: AsyncSession = Depends(get_db),
    kind: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    query: str | None = Query(default=None),
    limit: int = Query(default=1000, ge=1, le=5000),
    format: str = Query(default="json"),
):
    """Export filtered audit events (redacted) as CSV or JSON."""
    fmt = (format or "json").strip().lower()
    if fmt not in ("csv", "json"):
        raise HTTPException(status_code=400, detail="format 仅支持 csv 或 json")
    rows = await svc.export_events(db=db, kind=kind, severity=severity, query=query, limit=limit)
    if fmt == "csv":
        content = "\ufeff" + svc.events_to_csv(rows)
        return Response(
            content=content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="security-events.csv"'},
        )
    return JSONResponse(
        {"exported_at": iso(utcnow()), "count": len(rows), "events": rows},
        headers={"Content-Disposition": 'attachment; filename="security-events.json"'},
    )


@router.post("/events", status_code=201)
async def append_event(payload: svc.EventCreate, db: AsyncSession = Depends(get_db)):
    return await svc.append_event(payload, db)


@router.get("/approvals")
async def list_approvals(
    db: AsyncSession = Depends(get_db),
    state: str | None = Query(default=None),
    action: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
):
    return await svc.list_approvals(db=db, state=state, action=action, limit=limit)


@router.post("/approvals", status_code=201)
async def create_approval(payload: svc.ApprovalCreate, db: AsyncSession = Depends(get_db)):
    return await svc.create_approval(payload, db)


@router.post("/approvals/{approval_id}/decide")
async def decide_approval(approval_id: int, payload: svc.ApprovalDecide, db: AsyncSession = Depends(get_db)):
    return await svc.decide_approval(approval_id, payload, db)


@router.get("/sources/{source_id}/versions")
async def source_versions(source_id: int, db: AsyncSession = Depends(get_db)):
    return await svc.list_source_versions(db, source_id)


@router.get("/sources/{source_id}/diff")
async def source_diff(
    source_id: int,
    from_version: int = Query(ge=1),
    to_version: int = Query(ge=1),
    db: AsyncSession = Depends(get_db),
):
    return await svc.diff_source_versions(db, source_id, from_version, to_version)


class SourceRollbackIn(BaseModel):
    to_version: int = Field(ge=1)


@router.post("/sources/{source_id}/rollback")
async def source_rollback(source_id: int, payload: SourceRollbackIn, db: AsyncSession = Depends(get_db)):
    """Rollback source metadata to a previous snapshot (never changes review/locked state)."""
    return await svc.rollback_source(db, source_id, payload.to_version)


@router.get("/sources/{source_id}/files")
async def source_files(source_id: int, db: AsyncSession = Depends(get_db)):
    """File inventory for local-directory / installed-skill sources."""
    return await svc.source_local_files(db, source_id)
