"""Pure functions for quota / usage accounting (unit-tested, no I/O)."""
from __future__ import annotations

from typing import Any, Iterable


def amount_in_account_unit(record: Any, unit: str) -> float:
    """Convert a usage record into the account's quota unit."""
    def _get(obj: Any, key: str, default=None):
        return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)

    unit = (unit or "credits").lower()
    if unit == "usd":
        value = _get(record, "cost_usd", None)
        return float(value) if value is not None else 0.0
    if unit in ("tokens", "token"):
        return float((_get(record, "tokens_in", 0) or 0) + (_get(record, "tokens_out", 0) or 0))
    return float(_get(record, "credits", 0.0) or 0.0)


def compute_account_quota(account: Any, records: Iterable[Any]) -> dict:
    """Compute used/remaining for an account.

    ``remaining`` is ``None`` whenever the limit is unknown – it is never
    reported as 0 for an unknown balance.
    """
    def _get(obj: Any, key: str, default=None):
        return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)

    unit = _get(account, "quota_unit", "credits") or "credits"
    limit = _get(account, "quota_limit", None)
    manual = _get(account, "quota_used_manual", None)
    recs = list(records)

    recorded = round(sum(amount_in_account_unit(r, unit) for r in recs), 6)
    base = float(manual) if manual is not None else 0.0
    used = round(base + recorded, 6)

    if limit is None:
        remaining = None
    else:
        remaining = round(float(limit) - used, 6)

    sources = {str(_get(r, "source", "") or "") for r in recs}
    sources.discard("")
    if manual is not None and float(manual) > 0:
        sources.add("manual")
    if not sources:
        source = str(_get(account, "quota_source", "unknown") or "unknown")
    elif "simulated" in sources:
        source = "simulated"
    elif "manual" in sources and ("provider_reported" in sources or "estimated" in sources):
        source = "mixed"
    elif "manual" in sources:
        source = "manual"
    elif "estimated" in sources:
        source = "estimated"
    else:
        source = "provider_reported"

    is_estimated = bool(
        any(bool(_get(r, "is_estimated", False)) for r in recs) or source in ("simulated", "estimated")
    )

    updated = _get(account, "quota_updated_at", None)
    for r in recs:
        ts = _get(r, "recorded_at", None)
        if ts is not None and (updated is None or ts > updated):
            updated = ts

    low = remaining is not None and remaining <= 0
    return {
        "limit": limit,
        "used": used,
        "remaining": remaining,
        "unit": unit,
        "source": source,
        "is_estimated": is_estimated,
        "updated_at": updated,
        "exhausted": bool(low),
        "unknown": limit is None,
    }


def aggregate_usage(records: Iterable[Any]) -> dict:
    """Sum usage records into additive buckets."""
    tokens_in = tokens_out = 0
    credits = 0.0
    cost = 0.0
    has_cost = False
    count = 0
    for r in records:
        count += 1
        def _get(key, default=None):
            return r.get(key, default) if isinstance(r, dict) else getattr(r, key, default)
        tokens_in += int(_get("tokens_in", 0) or 0)
        tokens_out += int(_get("tokens_out", 0) or 0)
        credits += float(_get("credits", 0.0) or 0.0)
        c = _get("cost_usd", None)
        if c is not None:
            has_cost = True
            cost += float(c)
    return {
        "records": count,
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "tokens_total": tokens_in + tokens_out,
        "credits": round(credits, 4),
        "cost_usd": round(cost, 6) if has_cost else None,
    }
