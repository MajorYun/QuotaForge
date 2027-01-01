"""Append-only usage ledger with idempotent posting and watermark semantics.

Rules implemented from P0-07:
* Observations are append-only; postings are derived and can be rebuilt.
* ``delta`` without a stable event key cannot be deduplicated safely: it is
  kept for review and never counted in confirmed totals.
* Cumulative counters (session/thread/request totals) use a high-watermark per
  identity; out-of-order or duplicate values add zero. Only an explicit new
  epoch resets the baseline.
* Missing values stay NULL (never coerced to 0) and are marked pending review.
"""
from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import UsageObservation, UsagePosting, UsageSessionAlias

BASES = ("delta", "request_total", "session_total", "thread_total", "balance_snapshot")
CUMULATIVE = {"request_total", "session_total", "thread_total"}
SOURCES = ("provider_reported", "manual", "estimated", "legacy_unknown")


def _dt(value):
    if value is None or isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _dedupe_key(data: dict) -> str | None:
    event_key = data.get("event_key")
    if not event_key:
        return None
    parts = [
        str(data.get("session_ref") or ""), str(event_key), str(data.get("metric")),
        str(data.get("basis")), str(data.get("epoch") or ""), str(data.get("call_id") or ""),
    ]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()


async def resolve_session(db: AsyncSession, session_ref: str | None) -> str | None:
    if not session_ref:
        return session_ref
    alias = await db.scalar(select(UsageSessionAlias).where(UsageSessionAlias.provisional == session_ref))
    return alias.stable if alias else session_ref


async def register_session_alias(db: AsyncSession, provisional: str, stable: str) -> UsageSessionAlias:
    existing = await db.scalar(select(UsageSessionAlias).where(UsageSessionAlias.provisional == provisional))
    if existing:
        existing.stable = stable
    else:
        existing = UsageSessionAlias(provisional=provisional, stable=stable)
        db.add(existing)
    # Re-link prior observations/postings so the next cumulative event continues
    # from the same watermark instead of resetting the baseline.
    from sqlalchemy import update
    await db.execute(update(UsageObservation).where(UsageObservation.session_ref == provisional)
                     .values(session_ref=stable))
    await db.execute(update(UsagePosting).where(UsagePosting.session_ref == provisional)
                     .values(session_ref=stable))
    await db.flush()
    return existing


async def _previous_max(db: AsyncSession, data: dict) -> float | None:
    basis = data["basis"]
    conditions = [
        UsageObservation.basis == basis,
        UsageObservation.metric == data["metric"],
        UsageObservation.unit == data.get("unit", "tokens"),
        UsageObservation.epoch == (data.get("epoch") or ""),
        UsageObservation.status.in_(("posted", "baseline", "ignored_decrease", "duplicate_value")),
    ]
    if basis == "request_total":
        conditions.append(UsageObservation.call_id == data.get("call_id"))
    else:
        conditions.append(UsageObservation.session_ref == data.get("session_ref"))
    if data.get("currency") is None:
        conditions.append(UsageObservation.currency.is_(None))
    else:
        conditions.append(UsageObservation.currency == data.get("currency"))
    return await db.scalar(select(func.max(UsageObservation.value)).where(*conditions))


def _posting_from(obs: UsageObservation, delta: float, note: str = "") -> UsagePosting:
    return UsagePosting(
        observation_id=obs.id, call_id=obs.call_id, task_id=obs.task_id, run_id=obs.run_id,
        project_id=obs.project_id, role_id=obs.role_id, provider_id=obs.provider_id,
        account_id=obs.account_id, model_id=obs.model_id, session_ref=obs.session_ref,
        metric=obs.metric, delta=delta, unit=obs.unit, currency=obs.currency, basis=obs.basis,
        source=obs.source, confidence=obs.confidence, price_version=obs.price_version, note=note,
        created_at=obs.observed_at or obs.created_at or datetime.utcnow(),
    )


async def record_observation(db: AsyncSession, data: dict, *, commit: bool = False) -> dict:
    """Append one observation and, when provable, its incremental posting."""
    basis = data.get("basis", "delta")
    metric = data.get("metric")
    if basis not in BASES:
        raise ValueError(f"不支持的量纲基准: {basis}")
    if not metric or not isinstance(metric, str):
        raise ValueError("缺少 metric")
    unit = data.get("unit") or ("credits" if metric in ("credits", "session_credits") else "tokens")
    source = data.get("source") or "provider_reported"
    if source not in SOURCES:
        raise ValueError("未知来源")
    session_ref = await resolve_session(db, data.get("session_ref"))
    normalized = {**data, "basis": basis, "metric": metric, "unit": unit, "source": source,
                  "session_ref": session_ref, "epoch": str(data.get("epoch") or "")}
    dedupe = _dedupe_key(normalized)
    if dedupe:
        existing = await db.scalar(select(UsageObservation).where(UsageObservation.idempotency_key == dedupe))
        if existing:
            posting = await db.scalar(select(UsagePosting).where(UsagePosting.observation_id == existing.id))
            return {"observation_id": existing.id, "posting_id": posting.id if posting else None,
                    "delta": 0.0, "duplicate": True, "status": existing.status}

    value = normalized.get("value")
    value = float(value) if value is not None else None
    if value is not None and value < 0:
        raise ValueError("用量数值不能为负")

    status = "posted"
    delta = 0.0
    reason = ""
    note = ""
    if basis == "balance_snapshot":
        status = "snapshot"
    elif value is None:
        status = "pending_review"
        reason = "missing_value"
    elif basis == "delta":
        if dedupe is None and normalized.get("basis") == "delta" and not normalized.get("event_key"):
            # Unkeyed deltas cannot be deduplicated; keep them out of confirmed totals.
            status = "pending_review"
            reason = "unkeyed_delta"
        else:
            delta = value
    else:
        previous = await _previous_max(db, normalized)
        if previous is None:
            status = "baseline" if value > 0 else "posted"
            delta = 0.0
            note = "first cumulative value establishes baseline"
        elif value > previous:
            delta = value - previous
        elif value == previous:
            status = "duplicate_value"
            delta = 0.0
        else:
            status = "ignored_decrease"
            delta = 0.0
            reason = "counter_decrease_ignored"

    obs = UsageObservation(
        call_id=normalized.get("call_id"), task_id=normalized.get("task_id"),
        run_id=normalized.get("run_id"), project_id=normalized.get("project_id"),
        role_id=normalized.get("role_id"), provider_id=normalized.get("provider_id"),
        account_id=normalized.get("account_id"), model_id=normalized.get("model_id"),
        attempt=normalized.get("attempt"), phase=normalized.get("phase"),
        session_ref=session_ref, provider_request_id=normalized.get("provider_request_id"),
        event_key=normalized.get("event_key"), seq=normalized.get("seq"),
        epoch=normalized.get("epoch") or "", observed_at=_dt(normalized.get("observed_at")),
        duration_ms=normalized.get("duration_ms"), metric=metric, value=value, unit=unit,
        currency=normalized.get("currency"), basis=basis, source=source,
        confidence=normalized.get("confidence") or ("reported" if source == "provider_reported" else "unknown"),
        price_version=normalized.get("price_version"), idempotency_key=dedupe,
        status=status, reason=reason,
    )
    db.add(obs)
    await db.flush()
    posting = None
    if status == "posted" and value is not None:
        posting = _posting_from(obs, delta, note)
        db.add(posting)
        await db.flush()
    elif status == "baseline":
        posting = _posting_from(obs, 0.0, note)
        db.add(posting)
        await db.flush()
    if commit:
        await db.commit()
    return {
        "observation_id": obs.id, "posting_id": posting.id if posting else None,
        "delta": delta, "duplicate": False, "status": status, "reason": reason or None,
    }


async def summary(db: AsyncSession, *, task_id: int | None = None, account_id: int | None = None,
                  project_id: int | None = None) -> dict:
    """Aggregate confirmed postings only; expose pending observations separately."""
    stmt = select(
        UsagePosting.metric, UsagePosting.unit, UsagePosting.currency, UsagePosting.basis,
        UsagePosting.source, func.sum(UsagePosting.delta), func.count(UsagePosting.id),
    ).group_by(UsagePosting.metric, UsagePosting.unit, UsagePosting.currency,
               UsagePosting.basis, UsagePosting.source)
    for column, value in (("task_id", task_id), ("account_id", account_id), ("project_id", project_id)):
        if value is not None:
            stmt = stmt.where(getattr(UsagePosting, column) == value)
    rows = (await db.execute(stmt)).all()
    confirmed: dict[tuple, float] = {}
    counts: dict[tuple, int] = {}
    for metric, unit, currency, basis, source, total, count in rows:
        key = (metric, unit, currency, source)
        confirmed[key] = confirmed.get(key, 0.0) + float(total or 0.0)
        counts[key] = counts.get(key, 0) + int(count)
    pending_stmt = select(func.count(UsageObservation.id)).where(UsageObservation.status == "pending_review")
    pending_value = select(func.sum(UsageObservation.value)).where(UsageObservation.status == "pending_review")
    for column, value in (("task_id", task_id), ("account_id", account_id), ("project_id", project_id)):
        if value is not None:
            pending_stmt = pending_stmt.where(getattr(UsageObservation, column) == value)
            pending_value = pending_value.where(getattr(UsageObservation, column) == value)
    return {
        "confirmed": [
            {"metric": k[0], "unit": k[1], "currency": k[2], "source": k[3],
             "total": round(v, 9), "postings": counts.get(k, 0)}
            for k, v in sorted(confirmed.items(), key=lambda item: str(item[0]))
        ],
        "pending": {"observations": int(await db.scalar(pending_stmt) or 0),
                    "reportedValue": await db.scalar(pending_value)},
    }


async def rebuild_postings(db: AsyncSession) -> int:
    """Rebuild every posting from immutable observations (idempotent)."""
    await db.execute(UsagePosting.__table__.delete())
    observations = (await db.scalars(select(UsageObservation).order_by(UsageObservation.id))).all()
    watermarks: dict[tuple, float] = {}
    count = 0
    for obs in observations:
        delta = 0.0
        if obs.status in ("pending_review", "snapshot", "ignored_decrease"):
            continue
        if obs.basis in CUMULATIVE:
            ident = (obs.basis, obs.metric, obs.unit, obs.currency, obs.epoch,
                     obs.call_id if obs.basis == "request_total" else obs.session_ref)
            previous = watermarks.get(ident)
            if obs.value is None:
                continue
            if previous is None:
                watermarks[ident] = obs.value
            elif obs.value > previous:
                delta = obs.value - previous
                watermarks[ident] = obs.value
        elif obs.basis == "delta" and obs.value is not None:
            delta = obs.value
        posting = _posting_from(obs, delta, "rebuilt")
        db.add(posting)
        count += 1
    await db.flush()
    return count
