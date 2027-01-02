"""Desktop-owner budget configuration and manual reconciliation.

These are owner-session endpoints (not signed CEO operations). A provider's
declared reservation is conservative bookkeeping, not a guarantee of external
CLI billing. No requests to providers are made by these endpoints.
"""
from __future__ import annotations

from typing import Literal
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, FiniteFloat
from sqlalchemy import select, text, func
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Account, AppSetting, BudgetPolicy, ModelRecord, Project, Provider, Reservation, Role, Task, TaskEvent, TaskRun, UsagePosting, UsageRecord
from ..services import budget, ledger
from ..secrets_store import redact
from ..utils import utcnow
from .deps import get_db

router = APIRouter(prefix="/api/budgets", tags=["budgets"])
SCOPES = {"project": Project, "account": Account, "task": Task, "role": Role, "model": ModelRecord}
BOUND_KEY = "budget_call_bounds_v1"
Units = Literal["tokens", "credits", "usd"]


class PolicyIn(BaseModel):
    scope: Literal["global", "project", "account", "task", "role", "model"]
    scopeId: int | None = None
    unit: Units
    window: Literal["total", "day", "month"] = "total"
    cap: FiniteFloat | None = Field(ge=0, le=1_000_000_000)
    confirmed: bool = False


class BoundIn(BaseModel):
    providerId: int
    bounds: dict[Units, FiniteFloat]
    confirmed: bool = False


class ReconcileIn(BaseModel):
    callId: str = Field(pattern=r"^run-[1-9][0-9]*:(tokens|credits|usd)$")
    actual: FiniteFloat = Field(ge=0, le=1_000_000_000)
    evidence: str = Field(min_length=3, max_length=250)
    confirmed: bool = False


def fail(code, message, status=409):
    raise HTTPException(status_code=status, detail={"code":code,"message":message})


def policy_view(row):
    return {"id":row.id,"scope":row.scope,"scopeId":row.scope_id,"unit":row.unit,"currency":row.currency,
            "window":row.window,"cap":row.cap,"revision":row.revision,"frozen":row.frozen}


@router.get("")
async def view(db: AsyncSession = Depends(get_db)):
    policies = [policy_view(p) for p in await budget._latest_policies(db)]
    pending = list(await db.scalars(select(Reservation).where(
        Reservation.state.in_(budget.ACTIVE_STATES)).order_by(Reservation.id.desc()).limit(1000)))
    groups = {}
    for r in pending:
        row = groups.setdefault(r.call_id, {"callId":r.call_id,"unit":r.unit,"state":r.state,
            "reserved":r.amount,"reported":r.consumed,"scopes":[]})
        row["reserved"] = max(row["reserved"],r.amount)
        row["reported"] = max(row["reported"],r.consumed)
        row["scopes"].append(r.scope)
    setting = await db.get(AppSetting, BOUND_KEY)
    return {"policies":policies,"pending":list(groups.values()),"bounds":setting.value if setting else {},
            "externalHardCap":False}


@router.put("/policies")
async def policy(payload: PolicyIn, db: AsyncSession = Depends(get_db)):
    if not payload.confirmed:
        fail("confirmation_required","请确认预算范围和数值")
    await db.execute(text("BEGIN IMMEDIATE"))
    if payload.scope == "global":
        if payload.scopeId is not None:
            fail("invalid_scope","全局预算无需对象编号",400)
    elif not payload.scopeId or not await db.get(SCOPES[payload.scope],payload.scopeId):
        fail("invalid_scope","预算对象不存在",404)
    try:
        row = await budget.set_policy(db,scope=payload.scope,scope_id=payload.scopeId,unit=payload.unit,
                    currency="USD" if payload.unit=="usd" else None,window=payload.window,cap=payload.cap)
    except budget.BudgetError as exc:
        fail(exc.code,exc.message)
    result=policy_view(row)
    await db.commit()
    return result


@router.put("/bounds")
async def bound(payload: BoundIn, db: AsyncSession = Depends(get_db)):
    if not payload.confirmed:
        fail("confirmation_required","请确认预占估算值不是服务商保证的消费上限")
    if any(not 0 < v <= 10_000_000 for v in payload.bounds.values()):
        fail("invalid_bound","预占估算须为正数",400)
    await db.execute(text("BEGIN IMMEDIATE"))
    provider=await db.get(Provider,payload.providerId)
    if provider is None or provider.is_mock and not get_settings().allow_mock:
        fail("invalid_provider","平台不存在",404)
    setting=await db.get(AppSetting,BOUND_KEY)
    data=dict(setting.value or {}) if setting else {}
    if payload.bounds:
        data[str(provider.id)] = dict(payload.bounds)
    else:
        data.pop(str(provider.id),None)
    if setting:
        setting.value=data
    else:
        db.add(AppSetting(key=BOUND_KEY,value=data))
    await db.commit()
    return {"bounds":data}


@router.post("/reconcile")
async def reconcile(payload: ReconcileIn, db: AsyncSession = Depends(get_db)):
    if not payload.confirmed or redact(payload.evidence)!=payload.evidence:
        fail("confirmation_required","请核对服务商实际用量后确认；证据说明不要含凭据")
    await db.execute(text("BEGIN IMMEDIATE"))
    rows=list(await db.scalars(select(Reservation).where(Reservation.call_id==payload.callId)))
    if not rows:
        fail("not_found","预占记录不存在",404)
    if all(r.state=="settled" for r in rows):
        if all(abs(r.consumed-payload.actual)<1e-9 for r in rows):
            return {"status":"settled","duplicate":True,"actual":payload.actual}
        fail("settled_conflict","预占已经结算，不能重复改写")
    if any(r.state not in budget.ACTIVE_STATES for r in rows):
        fail("invalid_state","预占状态不一致，需要人工核对")
    rid=int(payload.callId.split(":")[0].removeprefix("run-")); unit=payload.callId.split(":")[-1]
    run=await db.get(TaskRun,rid)
    if not run or run.status=="running":
        fail("run_active","运行仍在进行或不可确认终止，禁止结算")
    task=await db.get(Task,run.task_id)
    if not task:
        fail("task_missing","任务记录不存在")
    model=await db.get(ModelRecord,run.model_id) if run.model_id else None
    obs=select(func.coalesce(func.sum(UsagePosting.delta),0.0)).where(
        UsagePosting.run_id==rid,UsagePosting.unit==unit)
    if unit=="tokens":
        obs=obs.where(~UsagePosting.metric.in_(("cache_read_tokens","cache_read","reasoning")),UsagePosting.basis!="thread_total")
    legacy={"credits":UsageRecord.credits,"tokens":UsageRecord.tokens_in+UsageRecord.tokens_out,"usd":UsageRecord.cost_usd}[unit]
    legacy_total=float(await db.scalar(select(func.coalesce(func.sum(legacy),0)).where(UsageRecord.run_id==rid)) or 0)
    posted=float(await db.scalar(obs) or 0)
    known=max(legacy_total,posted,*(r.consumed for r in rows))
    if payload.actual < known - 1e-9:
        fail("reconciliation_conflict","实际量低于已经记录的用量；需保留记录并另行核对冲正")
    # Append a manual observation representing the delta missing from the new
    # ledger; max(legacy, ledger) is the historical cross-check used by budgets.
    await ledger.record_observation(db,dict(call_id=f"run-{rid}",run_id=rid,task_id=task.id,
        project_id=task.project_id,account_id=run.account_id,model_id=run.model_id,role_id=run.role_id,
        provider_id=model.provider_id if model else None,metric="cost_usd" if unit=="usd" else unit,
        unit=unit,currency="USD" if unit=="usd" else None,basis="delta",value=max(0,payload.actual-posted),
        event_key="owner-reconcile:"+payload.callId,source="manual",confidence="manual_verified"))
    for r in rows:
        r.state="settled";r.consumed=payload.actual;r.note="owner_verified"
    await db.flush()
    # An overage does not erase the cap. Unfreeze only buckets with no unresolved overage.
    for r in rows:
        key=await db.get(BudgetPolicy,r.policy_id)
        if key is None:
            continue
        bucket=list(await db.scalars(select(BudgetPolicy).where(BudgetPolicy.scope==key.scope,
            BudgetPolicy.scope_id==key.scope_id,BudgetPolicy.unit==key.unit,
            BudgetPolicy.currency==key.currency,BudgetPolicy.window==key.window)))
        outstanding=await db.scalar(select(Reservation.id).where(Reservation.policy_id.in_([p.id for p in bucket]),
            Reservation.state=="reconciling").limit(1))
        if outstanding is None:
            for p in bucket:
                p.frozen=False
    db.add(TaskEvent(project_id=task.project_id,task_id=task.id,run_id=rid,type="usage",
        message="用户核对预占实际用量",payload={"callId":payload.callId,"actual":payload.actual,"unit":unit,
                                                 "evidence":payload.evidence,"source":"manual"}))
    await db.commit()
    return {"status":"settled","actual":payload.actual,"duplicate":False}
