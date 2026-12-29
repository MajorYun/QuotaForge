"""Quota synchronisation service: provider -> unified quota blocks + snapshots."""
from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Account, Provider, QuotaBlock, QuotaSnapshot, UsageRecord
from ..providers.base import CapabilityUnavailable
from ..providers.registry import build_adapter
from ..secrets_store import redact
from ..utils import clip, iso, utcnow
from . import quota_model
from .usage_calc import compute_account_quota

# marks the provider-reported synchronisation source for manual-vs-official checks
SYNC_SOURCES = ("provider_reported",)

_last_sync_error: dict[int, str] = {}

# Per-account runtime context of the app-server that serves the account's quota:
# account_id -> (host key tuple from ``_codex_core.host_key``, pooled slot id or None).
# Server-pushed ``account/rateLimits/updated`` notifications carry no account id,
# so each pooled slot owns a listener bound to the account it was attached for.
_ACCOUNT_HOST: dict[int, tuple[tuple, str | None]] = {}
_dirty_hosts: set[tuple] = set()
_PUSH_CONTEXT: dict[str, Any] = {"sf": None, "bus": None}


def host_cache_key(provider: Provider, account: Account) -> tuple:
    from ..providers._codex_core import host_key

    return host_key(provider, account)


def register_rate_limit_push(account_id: int, key: tuple, slot_id: str | None = None) -> None:
    """Mark an account as listening for pushed rate-limit updates on a pooled slot."""
    _ACCOUNT_HOST[account_id] = (key, slot_id)
    _dirty_hosts.add(key)


def targets_for_host(key: tuple, slot_id: str | None = None) -> list[int]:
    """Accounts served by host ``key`` (optionally narrowed to one pooled slot)."""
    out: list[int] = []
    for acc_id, (k, sid) in list(_ACCOUNT_HOST.items()):
        if k != key:
            continue
        if slot_id is not None and sid != slot_id:
            continue
        out.append(acc_id)
    return out


def bootstrap(session_factory, bus) -> None:
    """Register the runtime session factory + event bus used by push listeners."""
    _PUSH_CONTEXT["sf"] = session_factory
    _PUSH_CONTEXT["bus"] = bus


async def ensure_rate_limit_push(adapter, account_id: int, provider: Provider, account: Account) -> None:
    """Attach a persistence listener to the pooled slot that serves this account.

    Called every time official quota is read. Each slot gets its own listener
    bound to this account, so a slot can never persist its windows onto a
    different account. Updates are saved and broadcast without polling.
    """
    from ..providers._codex_core import get_host

    attach = getattr(adapter, "quota_slot_id", None)
    if attach is None:
        return
    key = host_cache_key(provider, account)
    try:
        slot_id = await attach()
        if slot_id is None:
            return
        register_rate_limit_push(account_id, key, str(slot_id))

        async def _on_push(msg: dict, _key=key, _slot=str(slot_id)) -> None:
            params = (msg or {}).get("params") or {}
            update = params.get("rateLimits")
            if not isinstance(update, dict):
                return
            await persist_rate_limits_push(_key, update, _PUSH_CONTEXT.get("sf"), _PUSH_CONTEXT.get("bus"),
                                           slot_id=_slot)

        get_host(provider, account).add_rate_listener_for_slot(_on_push, str(slot_id))
    except Exception:  # pragma: no cover - listener is best effort
        pass


async def persist_rate_limits_push(key: tuple, merged: dict, session_factory, bus,
                                   slot_id: str | None = None) -> list[int]:
    """Persist a pushed ``account/rateLimits/updated`` update for the account(s)
    served by host ``key`` / pooled slot ``slot_id``. Returns updated account ids."""
    if session_factory is None:
        return []
    target_ids = targets_for_host(key, slot_id)
    if slot_id is None:
        target_ids = [a for a in target_ids if _ACCOUNT_HOST.get(a, (None, None))[1] is None]
    if not target_ids:
        return []
    usage = _usage_from_raw(merged, via="push")
    if usage is None:
        return []
    updated: list[int] = []
    async with session_factory() as db:
        for account_id in target_ids:
            account = await db.get(Account, account_id)
            if account is None:
                continue
            provider = await db.get(Provider, account.provider_id)
            if provider is None:
                continue
            incoming = quota_model.windows_from_provider_usage(usage)
            if not incoming:
                continue
            await _write_blocks(db, account, provider, incoming, snapshot=True, source="provider_reported")
            await _mirror_account_fields(account, incoming, bool(usage.get("exhausted")))
            updated.append(account_id)
        await db.commit()
    for account_id in updated:
        bus.publish("quota_update", {"account_id": account_id, "source": "provider_reported", "reason": "push"})
        bus.publish("account_update", {"account_id": account_id})
    return updated


def _usage_from_raw(result: dict, via: str = "") -> dict | None:
    """Normalise a raw ``account/rateLimits/read`` payload / merged update into the
    adapter ``get_usage`` shape. Returns None when no windows are available."""
    from ..providers.codex_appserver import normalize_rate_limits

    normalized = normalize_rate_limits(result)
    if not normalized.get("available") or not normalized.get("windows"):
        return None
    windows = normalized.get("windows") or []
    vals = [w["remaining_percent"] for w in windows
            if w.get("remaining_percent") is not None and w.get("kind") in ("primary", "secondary")]
    remaining = min(vals) if vals else None
    details = {**normalized, "source": "provider_reported"}
    if via:
        details["via"] = via
    return {
        "kind": "windows", "unit": "percent",
        "remaining_percent": remaining,
        "exhausted": remaining is not None and remaining <= 0,
        "details": details,
    }


async def sync_slot_result(db: AsyncSession, account: Account, provider: Provider, result: dict) -> dict:
    """Persist an already-read ``account/rateLimits/read`` payload for one account.

    Used by the shared app-server pool: a pooled process belongs to one account,
    so its rate limits apply only to that account; others must never inherit them.
    """
    usage = _usage_from_raw(result)
    if usage is None:
        return {"ok": False, "reason": "empty", "message": "官方额度接口未返回可用窗口",
                "blocks": await list_blocks_dicts(db, account.id)}
    incoming = quota_model.windows_from_provider_usage(usage)
    _last_sync_error.pop(account.id, None)
    await _write_blocks(db, account, provider, incoming, snapshot=True, source="provider_reported")
    await _mirror_account_fields(account, incoming, bool(usage.get("exhausted")))
    return {"ok": True, "reason": "synced", "message": "已同步官方额度",
            "blocks": [quota_model.block_to_dict(b) for b in await list_blocks_rows(db, account.id)]}


async def _mirror_account_fields(account: Account, incoming: list[dict], exhausted: bool) -> None:
    """Keep the legacy account-level summary in step with the slot's quota blocks."""
    pct = [b for b in incoming if b.get("kind") == quota_model.KIND_PERCENT and isinstance(b.get("remaining_percent"), (int, float))]
    account.quota_source = "provider_reported"
    account.quota_updated_at = utcnow()
    if pct:
        account.quota_unit = "percent"
        account.quota_type = "subscription_windows" if getattr(account, "auth_mode", "") != "api_key" else "api_windows"
        account.quota_limit = 100.0
    if exhausted and account.status not in ("disabled", "auth_expired"):
        account.status = "quota_exceeded"
        account.status_detail = "官方额度窗口已用尽，等待重置或调整任务分工"
    elif account.status == "quota_exceeded" and not exhausted:
        account.status = "active"
        account.status_detail = "官方额度已恢复"
    elif account.status in ("unknown", "unavailable") and not exhausted:
        account.status = "active"
        account.status_detail = "官方额度查询成功"


def _set_block(row: QuotaBlock, data: dict, now) -> None:
    row.label = str(data.get("label") or row.label or data.get("block_key") or "")
    row.kind = str(data.get("kind") or row.kind or quota_model.KIND_CREDITS)
    row.unit = str(data.get("unit") or row.unit or "credits")
    row.limit_value = data.get("limit")
    row.used_value = data.get("used")
    row.remaining_value = data.get("remaining")
    row.remaining_percent = data.get("remaining_percent")
    row.window_minutes = data.get("window_minutes")
    row.resets_at = data.get("resets_at")
    row.expires_at = data.get("expires_at")
    row.reset_credits_available = data.get("reset_credits_available")
    row.source = str(data.get("source") or "provider_reported")
    row.is_estimated = bool(data.get("is_estimated"))
    row.is_simulated = bool(data.get("is_simulated"))
    row.meta = data.get("meta") or {}
    row.updated_at = now


async def _write_blocks(db: AsyncSession, account: Account, provider: Provider | None,
                        incoming: list[dict], *, snapshot: bool = True, source: str = "provider_reported") -> dict:
    now = utcnow()
    existing = (await db.execute(select(QuotaBlock).where(QuotaBlock.account_id == account.id))).scalars().all()
    by_key = {row.block_key: row for row in existing}
    plan = quota_model.apply_blocks(by_key, incoming, now)
    for item in plan["create"]:
        row = QuotaBlock(account_id=account.id, block_key=item["block_key"], kind=item.get("kind") or "credits",
                         label=item.get("label") or "", unit=item.get("unit") or "credits", source=item.get("source") or source)
        _set_block(row, item, now)
        db.add(row)
    for item in plan["update"]:
        _set_block(by_key[item["block_key"]], item, now)
    for row in plan["stale"]:
        row.meta = {**(row.meta or {}), "stale": True}
        row.updated_at = now
    if snapshot and incoming:
        for item in incoming:
            db.add(QuotaSnapshot(
                account_id=account.id, provider_id=provider.id if provider is not None else None,
                block_key=item.get("block_key"), captured_at=now,
                source=str(item.get("source") or source),
                data={k: (iso(v) if hasattr(v, "isoformat") else v) for k, v in item.items() if k != "meta"} | {"meta": item.get("meta") or {}},
            ))
    await db.flush()
    return {"created": len(plan["create"]), "updated": len(plan["update"]), "stale": len(plan["stale"])}


async def replace_blocks(db: AsyncSession, account: Account, provider: Provider | None, incoming: list[dict],
                         *, source: str = "manual", snapshot: bool = True, keep_stale: bool = False) -> dict:
    """Replace an account's blocks with a new definition (manual/estimated/simulated sources)."""
    if not keep_stale:
        existing = (await db.execute(select(QuotaBlock).where(QuotaBlock.account_id == account.id))).scalars().all()
        for row in existing:
            if row.block_key not in {b["block_key"] for b in incoming}:
                await db.delete(row)
        await db.flush()
    for item in incoming:
        item.setdefault("source", source)
    return await _write_blocks(db, account, provider, incoming, snapshot=snapshot, source=source)


async def sync_account_usage(db: AsyncSession, account: Account, provider: Provider) -> dict:
    """Call the provider adapter's real quota query and persist the result."""
    adapter = build_adapter(provider, account)
    caps = await adapter.get_capabilities()
    if caps.get("get_usage") != "available":
        return {"ok": False, "reason": "unavailable", "message": f"{provider.display_name} 不支持官方额度查询",
                "blocks": await list_blocks_dicts(db, account.id)}
    try:
        usage = await adapter.get_usage()
        await ensure_rate_limit_push(adapter, account.id, provider, account)
    except CapabilityUnavailable as exc:
        _last_sync_error[account.id] = str(exc)
        return {"ok": False, "reason": "unavailable", "message": str(exc),
                "blocks": await list_blocks_dicts(db, account.id)}
    except Exception as exc:  # network / protocol errors
        _last_sync_error[account.id] = str(exc)
        return {"ok": False, "reason": "error", "message": redact(str(exc))[:400],
                "blocks": await list_blocks_dicts(db, account.id)}
    _last_sync_error.pop(account.id, None)
    incoming = quota_model.windows_from_provider_usage(usage)
    if not incoming:
        return {"ok": False, "reason": "empty", "message": "官方额度接口未返回可用窗口",
                "blocks": await list_blocks_dicts(db, account.id)}
    written = await _write_blocks(db, account, provider, incoming, snapshot=True, source="provider_reported")
    exhausted = any(b.get("remaining_percent") is not None and b["remaining_percent"] <= 0 for b in incoming
                    if b.get("kind") == quota_model.KIND_PERCENT) or bool(usage.get("exhausted"))
    await _mirror_account_fields(account, incoming, exhausted)
    if written:
        register_rate_limit_push(account.id, host_cache_key(provider, account))
    return {"ok": True, "reason": "synced", "message": "已同步官方额度",
            "blocks": [quota_model.block_to_dict(b) for b in await list_blocks_rows(db, account.id)]}


async def list_blocks_rows(db: AsyncSession, account_id: int) -> list[QuotaBlock]:
    rows = (await db.execute(select(QuotaBlock).where(QuotaBlock.account_id == account_id))).scalars().all()
    return sorted(rows, key=lambda r: (r.kind, r.window_minutes if r.window_minutes is not None else 10 ** 9, r.block_key))


async def list_blocks_dicts(db: AsyncSession, account_id: int) -> list[dict]:
    return [quota_model.block_to_dict(b) for b in await list_blocks_rows(db, account_id)]


async def quota_view(db: AsyncSession, account: Account) -> dict:
    """Unified quota view for one account (blocks + legacy summary)."""
    blocks = await list_blocks_dicts(db, account.id)
    records = (await db.execute(select(UsageRecord).where(UsageRecord.account_id == account.id))).scalars().all()
    view = quota_model.account_quota_view(blocks, account, records)
    view["last_sync_error"] = _last_sync_error.get(account.id)
    return view


async def quotas_for_accounts(db: AsyncSession, accounts: list[Account]) -> dict[int, dict]:
    out: dict[int, dict] = {}
    for account in accounts:
        out[account.id] = await quota_view(db, account)
    return out


async def account_snapshots(db: AsyncSession, account_id: int, block_key: str | None = None,
                            limit: int = 200) -> list[dict]:
    q = select(QuotaSnapshot).where(QuotaSnapshot.account_id == account_id)
    if block_key:
        q = q.where(QuotaSnapshot.block_key == block_key)
    rows = (await db.execute(q.order_by(QuotaSnapshot.id.desc()).limit(limit))).scalars().all()
    out = []
    for row in rows:
        out.append({
            "id": row.id,
            "account_id": row.account_id,
            "block_key": row.block_key,
            "captured_at": iso(row.captured_at),
            "source": row.source,
            "data": row.data or {},
        })
    out.reverse()
    return out


async def purge_old_snapshots(db: AsyncSession, keep_days: int = 60) -> int:
    from datetime import timedelta

    cutoff = utcnow() - timedelta(days=keep_days)
    res = await db.execute(delete(QuotaSnapshot).where(QuotaSnapshot.captured_at < cutoff))
    return int(res.rowcount or 0)


async def sync_all(db: AsyncSession, *, account_ids: list[int] | None = None) -> list[dict]:
    """Sync every account that declares official quota support (startup / manual refresh)."""
    accounts = (await db.execute(select(Account).order_by(Account.id))).scalars().all()
    if account_ids is not None:
        wanted = set(account_ids)
        accounts = [a for a in accounts if a.id in wanted]
    results = []
    for account in accounts:
        if account.status in ("disabled",):
            results.append({"account_id": account.id, "label": account.label, "ok": False, "reason": "disabled",
                            "message": "账号已停用，跳过同步"})
            continue
        provider = await db.get(Provider, account.provider_id)
        if provider is None or provider.is_mock:
            results.append({"account_id": account.id, "label": account.label, "ok": False, "reason": "skipped",
                            "message": "模拟平台不参与官方额度同步"})
            continue
        result = await sync_account_usage(db, account, provider)
        results.append({"account_id": account.id, "label": account.label, **{k: v for k, v in result.items() if k != "blocks"}})
    await db.commit()
    return results


async def sync_in_background(session_factory, bus, account_ids: list[int] | None = None) -> list[dict]:
    async with session_factory() as db:
        results = await sync_all(db, account_ids=account_ids)
    for item in results:
        if item.get("ok"):
            bus.publish("quota_update", {"account_id": item["account_id"], "source": "provider_reported"})
    return results


async def sync_after_run(session_factory, bus, account_id: int | None, provider_id: int | None) -> dict:
    """Refresh official quota blocks after a task/audit run ends (real providers only)."""
    if account_id is None:
        return {"ok": False, "reason": "skipped"}
    try:
        async with session_factory() as db:
            account = await db.get(Account, account_id)
            if account is None:
                return {"ok": False, "reason": "missing"}
            provider = await db.get(Provider, account.provider_id)
            if provider is None or provider.is_mock:
                return {"ok": False, "reason": "mock_skipped"}
            caps = await build_adapter(provider, account).get_capabilities()
            if caps.get("get_usage") != "available":
                return {"ok": False, "reason": "unavailable"}
            result = await sync_account_usage(db, account, provider)
            await db.commit()
        if result.get("ok"):
            bus.publish("quota_update", {"account_id": account_id, "source": "provider_reported",
                                         "reason": "after_run"})
        return result
    except Exception as exc:  # never let a quota refresh break a run
        return {"ok": False, "reason": "error", "message": redact(str(exc))[:300]}


def record_credit_usage_estimate(blocks: list[dict], tokens_in: int, tokens_out: int) -> float | None:
    """Estimate credits from tokens if the account carries a token->credit rate."""
    for b in blocks:
        rate = (b.get("meta") or {}).get("credits_per_1k_tokens")
        if rate:
            return round((tokens_in + tokens_out) / 1000.0 * float(rate), 4)
    return None
