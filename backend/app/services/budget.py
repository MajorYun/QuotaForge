"""Hard budget policies and upper-bound reservations across four layers.

All buckets are fail-closed: a cap of 0 is a hard stop, a missing policy layer
is unconfigured (null), and money buckets cannot mix currencies without an
explicit reliable conversion (which is not attempted here).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import BudgetPolicy, Reservation, UsagePosting

ORDERED_SCOPES = ("task", "account", "project", "global", "role", "model", "grant")
ACTIVE_STATES = ("reserved", "dispatched", "partial", "reconciling")


class BudgetError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _window_start(window: str, now: datetime) -> datetime | None:
    if window in ("total", "task"):
        return None
    if window == "day":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if window == "month":
        return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return None


async def set_policy(db: AsyncSession, *, scope: str, scope_id, unit: str, window: str = "total",
                     cap: float | None, currency: str | None = None) -> BudgetPolicy:
    if scope not in ORDERED_SCOPES:
        raise BudgetError("invalid_scope", "不支持的预算层级")
    if cost_invalid := (cap is None or not isinstance(cap, (int, float)) or isinstance(cap, bool) or cap < 0):
        if cost_invalid:
            raise BudgetError("invalid_cap", "预算上限必须是非负数；null 表示未配置，请删除策略")
    latest = await db.scalar(
        select(BudgetPolicy).where(BudgetPolicy.scope == scope, BudgetPolicy.scope_id == str(scope_id or ""),
                                   BudgetPolicy.unit == unit, BudgetPolicy.currency == currency,
                                   BudgetPolicy.window == window).order_by(BudgetPolicy.revision.desc()).limit(1))
    row = BudgetPolicy(scope=scope, scope_id=str(scope_id or ""), unit=unit, currency=currency,
                       window=window, cap=float(cap), revision=(latest.revision + 1) if latest else 1)
    db.add(row)
    await db.flush()
    return row


async def _latest_policies(db: AsyncSession) -> list[BudgetPolicy]:
    rows = list(await db.scalars(select(BudgetPolicy).order_by(BudgetPolicy.revision.desc())))
    seen = set()
    latest = []
    for row in rows:
        key = (row.scope, row.scope_id, row.unit, row.currency, row.window)
        if key in seen:
            continue
        seen.add(key)
        latest.append(row)
    return latest


def _apply_context(policies: list[BudgetPolicy], context: dict) -> list[BudgetPolicy]:
    applicable = []
    for policy in policies:
        if policy.scope not in context:
            continue
        expected = str(context[policy.scope] if context[policy.scope] is not None else "")
        if policy.scope == "global":
            expected = ""
        if policy.scope_id == expected:
            applicable.append(policy)
    return applicable


async def _settled(db: AsyncSession, policy: BudgetPolicy, now: datetime) -> float:
    stmt = select(func.coalesce(func.sum(UsagePosting.delta), 0.0)).where(
        UsagePosting.unit == policy.unit, UsagePosting.currency.is_(None) if policy.currency is None
        else UsagePosting.currency == policy.currency)
    column = {"task": UsagePosting.task_id, "account": UsagePosting.account_id,
              "project": UsagePosting.project_id, "role": UsagePosting.role_id,
              "model": UsagePosting.model_id}.get(policy.scope)
    if column is not None:
        try:
            stmt = stmt.where(column == int(policy.scope_id))
        except (TypeError, ValueError):
            return 0.0
    elif policy.scope == "grant":
        return 0.0
    start = _window_start(policy.window, now)
    if start is not None:
        stmt = stmt.where(UsagePosting.created_at >= start)
    return float(await db.scalar(stmt) or 0.0)


async def _outstanding(db: AsyncSession, policy: BudgetPolicy) -> float:
    stmt = select(func.coalesce(func.sum(Reservation.amount - Reservation.consumed), 0.0)).where(
        Reservation.policy_id == policy.id, Reservation.state.in_(ACTIVE_STATES))
    return float(await db.scalar(stmt) or 0.0)


async def applicable_policies(db: AsyncSession, context: dict) -> list[BudgetPolicy]:
    """Latest policy revision per bucket that applies to the given context."""
    return _apply_context(await _latest_policies(db), context)


async def check_caps(db: AsyncSession, context: dict, *, now: datetime | None = None) -> None:
    """Fail-closed dispatch preflight: zero cap, frozen bucket or exhausted budget."""
    now = now or datetime.utcnow()
    for policy in _apply_context(await _latest_policies(db), context):
        if policy.frozen:
            raise BudgetError("budget_frozen", f"预算桶已冻结（{policy.scope}），需人工对账")
        if policy.cap is None:
            continue
        if policy.cap == 0:
            raise BudgetError("budget_zero_cap", f"预算上限为 0（{policy.scope}），已硬性停止")
        settled = await _settled(db, policy, now)
        outstanding = await _outstanding(db, policy)
        if settled + outstanding >= policy.cap - 1e-9:
            raise BudgetError(
                "budget_exceeded",
                f"预算已用尽：{policy.scope} 已用 {settled:g}，未结 {outstanding:g}，上限 {policy.cap:g}")


async def reserve(db: AsyncSession, *, call_id: str, upper_bound: float, unit: str = "credits",
                  currency: str | None = None, context: dict | None = None,
                  now: datetime | None = None, expires_at: datetime | None = None) -> dict:
    """Atomically reserve the worst-case upper bound against every applicable layer."""
    if not call_id or not isinstance(upper_bound, (int, float)) or isinstance(upper_bound, bool) or upper_bound < 0:
        raise BudgetError("invalid_reservation", "预占金额无效")
    now = now or datetime.utcnow()
    context = context or {}
    await db.execute(text("BEGIN IMMEDIATE"))
    try:
        existing = list(await db.scalars(select(Reservation).where(Reservation.call_id == call_id)))
        if existing:
            result = {"call_id": call_id, "duplicate": True, "state": existing[0].state, "reservations": [
                {"policyId": r.policy_id, "scope": r.scope, "amount": r.amount,
                 "consumed": r.consumed, "state": r.state} for r in existing]}
            await db.commit()
            return result
        policies = _apply_context(await _latest_policies(db), context)
        # Cross-currency money policies cannot be auto-paid without a reliable rate.
        if any(p.unit == "money" and p.currency != currency for p in policies):
            raise BudgetError("currency_mismatch", "存在不同币种的金额上限，缺少可靠换算，禁止自动付费")
        bucket = [p for p in policies if p.unit == unit and p.currency == currency]
        checks = []
        for policy in bucket:
            if policy.cap is None:
                continue
            if policy.cap == 0:
                raise BudgetError("budget_zero_cap", "预算上限为 0，已硬性停止")
            if policy.frozen:
                raise BudgetError("budget_frozen", "预算桶因异常偏差已冻结")
            settled = await _settled(db, policy, now)
            outstanding = await _outstanding(db, policy)
            checks.append((policy, settled, outstanding))
            if settled + outstanding + upper_bound > policy.cap + 1e-9:
                raise BudgetError(
                    "budget_exceeded",
                    f"预算不足：{policy.scope} 已用 {settled:g}，未结 {outstanding:g}，本次上界 {upper_bound:g}，上限 {policy.cap:g}")
        created = []
        for policy, settled, outstanding in checks:
            row = Reservation(call_id=call_id, policy_id=policy.id, scope=policy.scope,
                              scope_id=policy.scope_id, unit=unit, currency=currency,
                              amount=float(upper_bound), state="reserved", expires_at=expires_at)
            db.add(row)
            created.append((row, policy, settled, outstanding))
        await db.flush()
        result = {"call_id": call_id, "duplicate": False, "state": "reserved", "reservations": []}
        for row, policy, settled, outstanding in created:
            result["reservations"].append({
                "policyId": policy.id, "scope": policy.scope, "scopeId": policy.scope_id,
                "amount": row.amount, "settledBefore": settled, "outstandingBefore": outstanding,
                "cap": policy.cap, "state": row.state,
            })
        await db.commit()
        return result
    except Exception:
        await db.rollback()
        raise


async def mark_dispatched(db: AsyncSession, call_id: str) -> int:
    await db.execute(text("BEGIN IMMEDIATE"))
    rows = list(await db.scalars(select(Reservation).where(
        Reservation.call_id == call_id, Reservation.state == "reserved")))
    for row in rows:
        row.state = "dispatched"
    await db.commit()
    return len(rows)


async def settle(db: AsyncSession, call_id: str, actual: float, *, final: bool = True) -> dict:
    """Apply actual usage to reservations; overage freezes the bucket."""
    if actual < 0:
        raise BudgetError("invalid_actual", "实际用量不能为负")
    await db.execute(text("BEGIN IMMEDIATE"))
    rows = list(await db.scalars(select(Reservation).where(
        Reservation.call_id == call_id, Reservation.state.in_(("reserved", "dispatched", "partial", "reconciling")))))
    if not rows:
        await db.commit()
        return {"call_id": call_id, "updated": 0, "overage": False}
    overage = False
    for row in rows:
        if row.state == "reconciling":
            overage = True
            continue
        if actual > row.amount + 1e-9:
            row.consumed = actual
            row.state = "reconciling"
            row.note = "overage"
            policy = await db.get(BudgetPolicy, row.policy_id)
            if policy:
                policy.frozen = True
            overage = True
            continue
        row.consumed = max(row.consumed, float(actual))
        if final:
            row.state = "settled"
        else:
            row.state = "partial"
    await db.commit()
    return {"call_id": call_id, "updated": len(rows), "overage": overage}


async def release(db: AsyncSession, call_id: str, reason: str = "not_sent") -> int:
    """Release only provably unspent reservations (never after dispatch)."""
    await db.execute(text("BEGIN IMMEDIATE"))
    rows = list(await db.scalars(select(Reservation).where(
        Reservation.call_id == call_id, Reservation.state == "reserved")))
    for row in rows:
        row.state = "released"
        row.note = reason
    await db.commit()
    return len(rows)


async def reservation_status(db: AsyncSession, call_id: str) -> list[dict]:
    rows = list(await db.scalars(select(Reservation).where(Reservation.call_id == call_id)))
    return [{"policyId": r.policy_id, "scope": r.scope, "scopeId": r.scope_id,
             "amount": r.amount, "consumed": r.consumed, "state": r.state, "note": r.note} for r in rows]
