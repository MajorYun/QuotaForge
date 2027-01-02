"""B5 harness endpoints: capability matrix, tool catalog/authorization, evidence,
snapshots, review decisions, session bindings and third-party supply review.

All endpoints are read-mostly and never expose credentials, raw provider config
or private conversation text. Refusals carry stable machine-readable codes.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import (
    Account,
    Evidence,
    Project,
    Provider,
    Role,
    RunSnapshot,
    SupplyReview,
    Task,
    TaskRun,
)
from ..providers.registry import build_adapter
from ..secrets_store import redact_obj
from ..services import capability_matrix, effort, review as review_service, sessions
from ..services import supply_chain, tools as tools_service
from ..utils import iso, utcnow
from .deps import get_db, get_engine

router = APIRouter(prefix="/api", tags=["harness"])


# ---------------------------------------------------------------------------
# capability matrix
# ---------------------------------------------------------------------------
@router.get("/capabilities/matrix")
async def capabilities_matrix(kind: str | None = None, provider_id: int | None = None,
                              account_id: int | None = None, db: AsyncSession = Depends(get_db)):
    if kind is not None and kind not in capability_matrix.kinds():
        raise HTTPException(status_code=400, detail=f"未知平台类型：{kind}")
    live: dict[str, str] | None = None
    live_kind: str | None = None
    live_error: str | None = None
    if provider_id is not None:
        provider = await db.get(Provider, provider_id)
        if provider is None:
            raise HTTPException(status_code=404, detail="平台不存在")
        account = await db.get(Account, account_id) if account_id is not None else None
        if account_id is not None and (account is None or account.provider_id != provider.id):
            raise HTTPException(status_code=400, detail="账号不存在或不属于该平台")
        try:
            adapter = build_adapter(provider, account)
            raw = await adapter.get_capabilities()
            live = {str(k): str(v) for k, v in (raw or {}).items()}
            live_kind = provider.kind
        except Exception as exc:  # noqa: BLE001 - capability probe must not leak details
            live_error = str(type(exc).__name__)
    observed_at = iso(utcnow())
    kinds = [kind] if kind else capability_matrix.kinds()
    matrices = []
    for item in kinds:
        use_live = live if live_kind == item else None
        matrix = capability_matrix.public_matrix(item, use_live, observed_at if use_live else None)
        if use_live is None and live_error:
            matrix["probeError"] = live_error
        matrices.append(matrix)
    return {"matrices": matrices, "observedAt": observed_at, "probed": live is not None}


# ---------------------------------------------------------------------------
# tool catalog and call-time authorization
# ---------------------------------------------------------------------------
def _project_policy(allow_write: bool, allow_commands: bool, allow_network: bool, allow_browser: bool) -> dict:
    return {"allowWrite": allow_write, "allowCommands": allow_commands,
            "allowNetwork": allow_network, "allowBrowser": allow_browser}


@router.get("/tools/catalog")
async def tools_catalog(project_id: int | None = None, task_id: int | None = None,
                        role_id: int | None = None, provider_id: int | None = None,
                        platform_kind: str | None = None, scope: str | None = None,
                        allow_write: bool = True, allow_commands: bool = True,
                        allow_network: bool = True, allow_browser: bool = False,
                        db: AsyncSession = Depends(get_db)):
    task: Task | None = None
    role: Role | None = None
    if task_id is not None:
        task = await db.get(Task, task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if project_id is not None and task.project_id != project_id:
            raise HTTPException(status_code=400, detail="任务不属于指定项目")
        project_id = task.project_id
        if role_id is None and task.role_id is not None:
            role = await db.get(Role, task.role_id)
    if role_id is not None:
        role = await db.get(Role, role_id)
        if role is None:
            raise HTTPException(status_code=404, detail="角色不存在")
    if role is None and project_id is not None:
        project = await db.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="项目不存在")
        if project.team_id is not None:
            role = await db.scalar(
                select(Role).where(Role.team_id == project.team_id, Role.template_key == "developer").limit(1)
            )
    provider = await db.get(Provider, provider_id) if provider_id is not None else None
    if provider_id is not None and provider is None:
        raise HTTPException(status_code=404, detail="平台不存在")
    kind = provider.kind if provider is not None else (platform_kind or "mock")
    if platform_kind is not None and provider is not None and platform_kind != provider.kind:
        raise HTTPException(status_code=400, detail="platform_kind 与平台记录不一致")
    grant = {"ops": scope.split(",")} if scope else None
    entries = tools_service.catalog(
        platform_kind=kind, role=role, task=task,
        project_policy=_project_policy(allow_write, allow_commands, allow_network, allow_browser),
        grant=grant, provider_enabled=bool(provider.enabled) if provider is not None else True,
    )
    if scope:
        entries = [e for e in entries if e["name"] in set(scope.split(","))]
    allowed = [e["name"] for e in entries if e["allowed"]]
    denied = [{"name": e["name"], "reason": e["reason"]} for e in entries if not e["allowed"]]
    return {"platformKind": kind, "tools": entries, "allowed": allowed, "denied": denied,
            "counts": {"total": len(entries), "allowed": len(allowed), "denied": len(denied)},
            "observedAt": iso(utcnow())}


class AuthorizeIn(BaseModel):
    platform_kind: str | None = None
    provider_id: int | None = None
    role_id: int | None = None
    task_id: int | None = None
    tool: str = Field(min_length=1, max_length=60)
    args: dict = Field(default_factory=dict)
    grant: dict | None = None
    project_policy: dict | None = None
    provider_enabled: bool = True


@router.post("/tools/authorize")
async def tools_authorize(payload: AuthorizeIn, db: AsyncSession = Depends(get_db)):
    task = await db.get(Task, payload.task_id) if payload.task_id is not None else None
    if payload.task_id is not None and task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    role = None
    if payload.role_id is not None:
        role = await db.get(Role, payload.role_id)
        if role is None:
            raise HTTPException(status_code=404, detail="角色不存在")
    elif task is not None and task.role_id is not None:
        role = await db.get(Role, task.role_id)
    provider = None
    if payload.provider_id is not None:
        provider = await db.get(Provider, payload.provider_id)
        if provider is None:
            raise HTTPException(status_code=404, detail="平台不存在")
    kind = provider.kind if provider is not None else (payload.platform_kind or "mock")
    enabled = bool(provider.enabled) if provider is not None else payload.provider_enabled
    try:
        result = tools_service.authorize_call(
            platform_kind=kind, role=role, task=task, tool=payload.tool, args=payload.args,
            project_policy=payload.project_policy, grant=payload.grant, provider_enabled=enabled,
        )
    except tools_service.ToolDenied as exc:
        raise HTTPException(status_code=403, detail={
            "code": exc.code, "message": str(exc), "tool": exc.tool or payload.tool}) from exc
    return {"authorized": True, "platformKind": kind, "checkedAt": iso(utcnow()),
            **result, "previewOnly": True}


# ---------------------------------------------------------------------------
# task evidence, reviews, snapshots, sessions
# ---------------------------------------------------------------------------
async def _task_or_404(db: AsyncSession, task_id: int) -> Task:
    task = await db.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


def _evidence_view(row: Evidence) -> dict[str, Any]:
    return {
        "id": row.id, "taskId": row.task_id, "runId": row.run_id, "reviewId": row.review_id,
        "kind": row.kind, "path": row.path, "sha256": row.sha256, "size": row.size,
        "command": row.command, "exitCode": row.exit_code, "summary": row.summary,
        "source": row.source, "payload": redact_obj(row.payload or {}),
        "createdAt": iso(row.created_at),
    }


def _snapshot_view(row: RunSnapshot) -> dict[str, Any]:
    return {
        "id": row.id, "runId": row.run_id, "taskId": row.task_id, "phase": row.phase,
        "providerKind": row.provider_kind, "providerId": row.provider_id, "accountId": row.account_id,
        "modelKey": row.model_key, "roleId": row.role_id, "tier": row.tier,
        "params": redact_obj(row.params or {}), "guard": redact_obj(row.guard or {}),
        "manifest": row.manifest or {}, "callId": row.call_id,
        "sessionBindingId": row.session_binding_id, "planDigest": row.plan_digest,
        "createdAt": iso(row.created_at),
    }


@router.get("/tasks/{task_id}/evidence")
async def task_evidence(task_id: int, kind: str | None = None, limit: int = Query(default=100, ge=1, le=300),
                        db: AsyncSession = Depends(get_db)):
    await _task_or_404(db, task_id)
    stmt = select(Evidence).where(Evidence.task_id == task_id)
    if kind:
        stmt = stmt.where(Evidence.kind == kind)
    rows = (await db.execute(stmt.order_by(Evidence.id.desc()).limit(limit))).scalars().all()
    return {"taskId": task_id, "evidence": [_evidence_view(r) for r in rows]}


@router.get("/tasks/{task_id}/reviews")
async def task_reviews(task_id: int, db: AsyncSession = Depends(get_db), engine=Depends(get_engine)):
    task = await _task_or_404(db, task_id)
    decisions = await review_service.list_decisions(db, task_id)
    role = await db.get(Role, task.role_id) if task.role_id else None
    classification = engine._classify_task(task, role) if role is not None else {"task_type": "", "risk": ""}
    task_type = str(classification.get("task_type") or "")
    risk = str(classification.get("risk") or "")
    return {
        "taskId": task_id, "reviews": decisions, "classification": classification,
        "dualReviewRequired": review_service.dual_review_required(
            task_type, risk, governance=(task_type == "governance")),
        "latest": decisions[-1] if decisions else None,
        "securityReview": next((d for d in reversed(decisions) if d["role"] == review_service.SECURITY_ROLE), None),
        "codeReview": next((d for d in reversed(decisions) if d["role"] == review_service.CODE_ROLE), None),
    }


@router.get("/tasks/{task_id}/snapshot")
async def task_snapshot(task_id: int, run_id: int | None = None, phase: str | None = None,
                        db: AsyncSession = Depends(get_db)):
    await _task_or_404(db, task_id)
    stmt = select(RunSnapshot).where(RunSnapshot.task_id == task_id)
    if run_id is not None:
        stmt = stmt.where(RunSnapshot.run_id == run_id)
    if phase is not None:
        stmt = stmt.where(RunSnapshot.phase == phase)
    row = await db.scalar(stmt.order_by(RunSnapshot.id.desc()).limit(1))
    if row is None:
        raise HTTPException(status_code=404, detail="该任务尚无运行快照")
    return {"taskId": task_id, "snapshot": _snapshot_view(row)}


@router.get("/tasks/{task_id}/sessions")
async def task_sessions(task_id: int, db: AsyncSession = Depends(get_db)):
    await _task_or_404(db, task_id)
    return {"taskId": task_id, "bindings": await sessions.list_bindings(db, task_id=task_id)}


# ---------------------------------------------------------------------------
# third-party supply chain review (P1-05)
# ---------------------------------------------------------------------------
def _supply_http(exc: supply_chain.SupplyError) -> HTTPException:
    return HTTPException(status_code=exc.http_status, detail={"code": exc.code, "message": exc.message})


@router.get("/supply/reviews")
async def supply_list(db: AsyncSession = Depends(get_db)):
    return {"reviews": await supply_chain.list_reviews(db), "policyVersion": supply_chain.POLICY_VERSION,
            "states": list(supply_chain.STATES)}


@router.post("/supply/reviews", status_code=201)
async def supply_review(payload: dict, db: AsyncSession = Depends(get_db)):
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="请求体必须是 JSON 对象")
    allowed = {"kind", "name", "source", "version", "commit", "checksum", "artifactDigest", "license",
               "dependencies", "hooks", "processes", "permissions", "dataScope", "targetScope",
               "signature", "signatureState", "policyVersion", "stars", "badges"}
    unknown = set(payload) - allowed
    if unknown:
        raise HTTPException(status_code=400, detail=f"未知字段：{', '.join(sorted(unknown))}")
    for key in ("dependencies", "hooks", "permissions"):
        if key in payload and payload[key] is not None and not isinstance(payload[key], list):
            raise HTTPException(status_code=400, detail=f"{key} 必须是列表")
    try:
        result = await supply_chain.review(db, payload)
    except supply_chain.SupplyError as exc:
        raise _supply_http(exc) from exc
    await db.commit()
    return result


@router.get("/supply/reviews/{review_id}")
async def supply_get(review_id: int, db: AsyncSession = Depends(get_db)):
    row = await db.get(SupplyReview, review_id)
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "审核记录不存在"})
    return {"review": supply_chain.view(row)}


@router.post("/supply/reviews/{review_id}/approve")
async def supply_approve(review_id: int, payload: dict | None = None, db: AsyncSession = Depends(get_db)):
    body = payload or {}
    try:
        result = await supply_chain.approve(db, review_id, str(body.get("approvedBy") or "user"))
    except supply_chain.SupplyError as exc:
        raise _supply_http(exc) from exc
    await db.commit()
    return {"review": result}


@router.post("/supply/reviews/{review_id}/enable")
async def supply_enable(review_id: int, payload: dict | None = None, db: AsyncSession = Depends(get_db)):
    body = payload or {}
    try:
        result = await supply_chain.enable(db, review_id, grant=body.get("grant"),
                                           actual_digest=body.get("actualDigest"))
    except supply_chain.SupplyError as exc:
        await db.commit()
        raise _supply_http(exc) from exc
    await db.commit()
    return {"review": result}


@router.post("/supply/reviews/{review_id}/revoke")
async def supply_revoke(review_id: int, payload: dict | None = None, db: AsyncSession = Depends(get_db)):
    body = payload or {}
    try:
        result = await supply_chain.revoke(db, review_id, str(body.get("reason") or "revoked"))
    except supply_chain.SupplyError as exc:
        raise _supply_http(exc) from exc
    await db.commit()
    return {"review": result}


@router.post("/supply/check-enable")
async def supply_check_enable(payload: dict, db: AsyncSession = Depends(get_db)):
    item_key = str(payload.get("itemKey") or "").strip()
    if not item_key:
        raise HTTPException(status_code=400, detail={"code": "invalid_item_key", "message": "缺少 itemKey"})
    result = await supply_chain.check_enable(db, item_key, grant=payload.get("grant"),
                                             actual_digest=payload.get("actualDigest"))
    await db.commit()
    return result


@router.post("/supply/check-url")
async def supply_check_url(payload: dict):
    url = str(payload.get("url") or "")
    if not url:
        raise HTTPException(status_code=400, detail={"code": "url_missing", "message": "缺少 url"})
    target = payload.get("target")
    if target:
        allowed = payload.get("allowedHosts")
        return supply_chain.redirect_allowed(url, str(target),
                                             tuple(allowed) if isinstance(allowed, list) and allowed else None)
    return supply_chain.check_url(url)


# ---------------------------------------------------------------------------
# lightweight read helpers used by tests/UI
# ---------------------------------------------------------------------------
@router.get("/harness/status")
async def harness_status(db: AsyncSession = Depends(get_db)):
    """Summarize what the harness exposes without leaking configuration."""
    kinds = capability_matrix.kinds()
    return {
        "platforms": kinds, "policyVersion": supply_chain.POLICY_VERSION,
        "tiers": list(effort.DEFAULT_TIER_ORDER), "efforts": list(effort.EFFORT_ORDER),
        "observedAt": iso(utcnow()),
    }
