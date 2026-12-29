"""Unified quota model helpers (pure functions + thin DB adapters).

A *quota block* is the common representation for every platform's limits:

- ``percent_window``: e.g. Codex 5-hour / weekly usage windows (used%, reset time)
- ``credits``: point balances, expiry, reset credits (e.g. WorkBuddy credits)
- ``tokens``: token-bucket style limits
- ``money``: spend caps / API budget in USD or CNY

Each block carries ``source`` (provider_reported / manual / estimated /
simulated) and ``is_estimated`` so official data, cached data and estimates are
always distinguishable. Unknown balances are represented as ``None`` and never
as zero.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from ..utils import iso, utcnow

KIND_PERCENT = "percent_window"
KIND_CREDITS = "credits"
KIND_TOKENS = "tokens"
KIND_MONEY = "money"


def _parse_ts(value: Any) -> datetime | None:
    """Parse an epoch (seconds or ms) or ISO datetime into naive UTC."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).replace(tzinfo=None) if value.tzinfo else value
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts > 1e11:  # milliseconds
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if text.isdigit():
        try:
            return _parse_ts(float(text))
        except ValueError:
            return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc).replace(tzinfo=None) if parsed.tzinfo else parsed
    except ValueError:
        return None


def block_to_dict(block: Any) -> dict:
    return {
        "block_key": block.block_key,
        "kind": block.kind,
        "label": block.label,
        "unit": block.unit,
        "limit": block.limit_value,
        "used": block.used_value,
        "remaining": block.remaining_value,
        "remaining_percent": block.remaining_percent,
        "window_minutes": block.window_minutes,
        "resets_at": iso(block.resets_at) if block.resets_at else None,
        "expires_at": iso(block.expires_at) if block.expires_at else None,
        "reset_credits_available": block.reset_credits_available,
        "source": block.source,
        "is_estimated": bool(block.is_estimated),
        "is_simulated": bool(block.is_simulated),
        "meta": block.meta or {},
        "updated_at": iso(block.updated_at) if block.updated_at else None,
    }


def windows_from_provider_usage(usage: dict, updated_at: datetime | None = None) -> list[dict]:
    """Convert ``CodexAdapter.get_usage()`` output into quota block dicts."""
    details = usage.get("details") or {}
    blocks: list[dict] = []
    for idx, w in enumerate(details.get("windows") or []):
        if not isinstance(w, dict):
            continue
        limit_id = str(w.get("limit_id") or "codex")
        kind = str(w.get("kind") or "primary")
        block_key = f"{limit_id}:{kind}"
        used = w.get("used_percent")
        remaining_percent = w.get("remaining_percent")
        limit_value = None
        if w.get("kind") == "spend_control" and w.get("limit") not in (None, "unlimited"):
            try:
                limit_value = float(w.get("limit"))
            except (TypeError, ValueError):
                limit_value = None
        blocks.append({
            "block_key": block_key,
            "kind": KIND_PERCENT if kind != "spend_control" else KIND_MONEY,
            "label": w.get("label") or block_key,
            "unit": "percent" if kind != "spend_control" else str(w.get("unit") or "credit"),
            "limit": limit_value,
            "used": used if isinstance(used, (int, float)) else None,
            "remaining": None,
            "remaining_percent": remaining_percent if isinstance(remaining_percent, (int, float)) else None,
            "window_minutes": w.get("window_minutes"),
            "resets_at": _parse_ts(w.get("resets_at")),
            "expires_at": None,
            "reset_credits_available": details.get("reset_credits_available")
            if kind == "primary" else None,
            "source": "provider_reported",
            "is_estimated": False,
            "is_simulated": False,
            "meta": {
                "limit_id": limit_id,
                "kind": kind,
                "used_percent": w.get("used_percent"),
                "used": w.get("used"),
                "limit": w.get("limit"),
                "plan_type": details.get("plan_type"),
            },
        })
    credits = details.get("credits")
    if isinstance(credits, dict) and credits.get("has_credits") and credits.get("balance") is not None:
        try:
            balance = float(credits["balance"])
        except (TypeError, ValueError):
            balance = None
        blocks.append({
            "block_key": "codex:credits",
            "kind": KIND_CREDITS,
            "label": "Codex 点数余额",
            "unit": "credits",
            "limit": None,
            "used": None,
            "remaining": balance,
            "remaining_percent": None,
            "window_minutes": None,
            "resets_at": None,
            "expires_at": None,
            "reset_credits_available": details.get("reset_credits_available"),
            "source": "provider_reported",
            "is_estimated": False,
            "is_simulated": False,
            "meta": {"unlimited": bool(credits.get("unlimited"))},
        })
    return blocks


def apply_blocks(existing_by_key: dict[str, Any], incoming: list[dict], now: datetime | None = None) -> dict:
    """Decide create / update / stale key handling for incoming quota blocks."""
    now = now or utcnow()
    seen: set[str] = set()
    result = {"create": [], "update": [], "stale": []}
    for block in incoming:
        key = block["block_key"]
        seen.add(key)
        if key in existing_by_key:
            result["update"].append(block)
        else:
            result["create"].append(block)
    for key in existing_by_key:
        if key not in seen:
            result["stale"].append(existing_by_key[key])
    return result


def account_quota_view(blocks: Iterable[Any], account: Any, records: Iterable[Any] = ()) -> dict:
    """Build the unified ``quota`` object returned to the UI/engine.

    Keeps the legacy fields (``limit`` / ``used`` / ``remaining`` / ``unit`` /
    ``source`` / ``is_estimated``) for existing consumers, enriched with
    ``blocks`` (windows / credits / expiry) and a derived status.
    """
    block_list = [b if isinstance(b, dict) else block_to_dict(b) for b in blocks]
    records = list(records)

    def _get(obj: Any, key: str, default=None):
        return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)

    # legacy scalar summary (manual limit/used flow)
    from .usage_calc import compute_account_quota  # local import to avoid a cycle at import time

    legacy = compute_account_quota(account, records)
    unit = _get(account, "quota_unit", "credits") or "credits"
    limit = legacy["limit"]
    used = legacy["used"]
    remaining = legacy["remaining"]
    source = legacy["source"]
    is_estimated = legacy["is_estimated"]
    exhausted = legacy["exhausted"]
    unknown = legacy["unknown"]
    updated = legacy["updated_at"]

    pct_blocks = [b for b in block_list if b.get("kind") == KIND_PERCENT]
    low_blocks: list[str] = []
    expiry_blocks: list[str] = []
    soonest_reset = None
    soonest_expiry = None
    now = utcnow()

    for b in block_list:
        rp = b.get("remaining_percent")
        if b.get("kind") == KIND_PERCENT and isinstance(rp, (int, float)):
            if rp <= 0:
                exhausted = True
            if rp <= 15:
                low_blocks.append(b["block_key"])
            r = _parse_ts(b.get("resets_at"))
            if r is not None and (soonest_reset is None or r < soonest_reset):
                soonest_reset = r
        exp = _parse_ts(b.get("expires_at"))
        if exp is not None:
            days = (exp - now).total_seconds() / 86400.0
            if 0 <= days <= 14:
                expiry_blocks.append(b["block_key"])
            if soonest_expiry is None or exp < soonest_expiry:
                soonest_expiry = exp
        b_source = str(b.get("source") or "")
        if b_source == "simulated" or b.get("is_simulated"):
            source = "simulated"
            is_estimated = True
        elif b.get("is_estimated"):
            is_estimated = True
        ts = _parse_ts(b.get("updated_at"))
        if ts is not None and (updated is None or ts > updated):
            updated = ts

    if pct_blocks and source in ("unknown",):
        source = "provider_reported"
    if block_list:
        unknown = False
    if pct_blocks:
        # expose the tightest remaining percentage from official windows; the
        # synced account-level ``quota_limit=100`` must not hide the real windows
        values = [b.get("remaining_percent") for b in pct_blocks if isinstance(b.get("remaining_percent"), (int, float))]
        if values:
            primary = next((b for b in pct_blocks if (b.get("meta") or {}).get("kind") == "primary"), pct_blocks[0])
            remaining = min(values)
            unit = "percent"
            limit = 100.0
            if (primary.get("meta") or {}).get("used_percent") is not None:
                used = float((primary.get("meta") or {}).get("used_percent"))

    return {
        "limit": limit,
        "used": used,
        "remaining": remaining,
        "unit": unit,
        "source": source,
        "is_estimated": is_estimated,
        "updated_at": updated,
        "exhausted": bool(exhausted),
        "unknown": bool(unknown and not block_list),
        "blocks": block_list,
        "low": bool(low_blocks) or (isinstance(remaining, (int, float)) and remaining <= 15
                                    and source != "simulated"),
        "expiring": bool(expiry_blocks),
        "expiring_blocks": expiry_blocks,
        "next_reset_at": iso(soonest_reset) if soonest_reset else None,
        "next_expiry_at": iso(soonest_expiry) if soonest_expiry else None,
    }


def snapshot_row(account_id: int, provider_id: int | None, data: dict, source: str) -> dict:
    return {
        "account_id": account_id,
        "provider_id": provider_id,
        "block_key": data.get("block_key"),
        "captured_at": utcnow(),
        "source": source,
        "data": data,
    }


def pick_scheduling_block(blocks: Iterable[Any]) -> dict | None:
    """Pick the quota block that should govern scheduling for an account.

    Priority: an explicit percentage window (tightest remaining), then a
    credits/money/tokens block with a numeric remaining value. Returns None
    when the account's quota is unknown (the scheduler must not assume 0).
    """
    block_list = [b if isinstance(b, dict) else block_to_dict(b) for b in blocks]
    pct = [b for b in block_list if b.get("kind") == KIND_PERCENT and isinstance(b.get("remaining_percent"), (int, float))]
    if pct:
        return min(pct, key=lambda b: (b["remaining_percent"], b.get("window_minutes") or 10 ** 9))
    for kind in (KIND_CREDITS, KIND_MONEY, KIND_TOKENS):
        candidates = [b for b in block_list if b.get("kind") == kind and isinstance(b.get("remaining"), (int, float))]
        if candidates:
            return candidates[0]
    return None


# ---------------------------------------------------------------------------
# scheduling priority (pure)
# ---------------------------------------------------------------------------
ROLE_TIER = {
    "architect": "high", "art_director": "high", "reviewer": "high", "release_engineer": "high",
    "developer": "mid", "qa": "mid",
}
MONEY_UNITS = ("usd", "cny", "usd_estimated", "money")


def is_money_block(block: dict | None, unit: str = "") -> bool:
    if not block:
        return unit in MONEY_UNITS
    return block.get("kind") == KIND_MONEY or block.get("unit") in MONEY_UNITS


def account_priority(
    *,
    blocks: list[dict],
    model_capabilities: list[str] | None,
    model_context_window: int | None,
    role_key: str,
    task_complexity: str,  # simple | standard | complex
    now: datetime,
    is_mock: bool = False,
    is_api_money: bool = False,
) -> float:
    """Rank how suitable an account is for a task (higher = better).

    Rules (all derived from the requirement):
    - suitable model capability: high-complexity tasks favour models advertising
      reasoning/planning/audit/review; execution tasks favour coding/tools;
    - prefer legal resources that are about to expire / reset while still
      having remaining quota;
    - prefer subscription quota (percent windows / credits) over money-billed
      API resources for execution work;
    - high-tier roles (architect / reviewer / art director / release) prefer
      high-capability models, execution roles prefer cost-effective ones;
    - avoid near-exhausted resources; unknown quota is neutral (never 0).
    """
    caps = {str(c).lower() for c in (model_capabilities or [])}
    role_tier = ROLE_TIER.get(role_key, "mid")
    score = 0.0

    # --- model capability suitability
    wants_strong = task_complexity == "complex" or role_tier == "high"
    strong_markers = {"reasoning", "planning", "audit", "review", "architecture", "long_context"}
    exec_markers = {"code_execution", "repo_edit", "tools", "coding"}
    if wants_strong:
        score += 3.0 if caps & strong_markers else 0.0
        score += 1.0 if caps & exec_markers else 0.0
        score += 1.5 if (model_context_window or 0) >= 200_000 else 0.0
    else:
        score += 2.0 if caps & exec_markers else 0.0
        score += 0.5 if caps & strong_markers else 0.0
    if task_complexity == "simple":
        score += 0.5 if not caps & strong_markers else 0.0

    # --- resource suitability
    block = pick_scheduling_block(blocks)
    if block is None:
        score += 0.0  # unknown quota: neutral
    else:
        if block.get("kind") == KIND_PERCENT:
            rp = float(block.get("remaining_percent") or 0)
            score += 2.0 + rp / 50.0
            resets = _parse_ts(block.get("resets_at"))
            if resets is not None and rp < 95:
                hours = (resets - now).total_seconds() / 3600.0
                if 0 <= hours <= 6:
                    score += 3.0 - min(hours, 6) * 0.25  # about to reset: use it up
            if rp <= 10:
                score -= 3.0
        elif block.get("kind") == KIND_CREDITS:
            remaining = block.get("remaining")
            if isinstance(remaining, (int, float)):
                score += 2.0 + (1.0 if remaining > 100 else remaining / 100.0)
            expires = _parse_ts(block.get("expires_at"))
            if expires is not None:
                days = (expires - now).total_seconds() / 86400.0
                if 0 <= days <= 14:
                    score += 4.0 - days * 0.2  # expiring credits are used first
                if days < 0:
                    score -= 5.0
        elif block.get("kind") == KIND_MONEY:
            score += 0.5
            if is_api_money or block.get("unit") in MONEY_UNITS:
                score -= 1.0 if role_tier == "mid" else 0.0

    if is_api_money and role_tier == "mid" and not wants_strong:
        score -= 0.5
    if is_mock:
        score -= 1.0  # mock is never preferred over real resources
    return round(score, 3)
