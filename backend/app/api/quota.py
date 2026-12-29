"""Unified quota center: unified quota blocks, platform capability state and usage ledger.

Honesty rules (no fabricated balances):

* Numbers only appear when a source actually reported them: provider-reported
  quota blocks (e.g. Codex App Server rate-limit windows), manual limits minus
  locally recorded usage, or clearly labelled simulated data from the mock
  provider. Everything else stays ``null`` with a state.
* Real quotas are recorded as unified ``QuotaBlock`` rows by
  ``quota_service``; the centre joins those blocks, snapshots and usage records.
* Platforms that do not expose a feature (credit packs, reset rights,
  subscription plans, ...) are reported as ``unsupported``, never guessed.
* Usage records keep their own source (simulated / manual / provider_reported /
  estimated).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Account, ModelRecord, Project, Provider, QuotaBlock, QuotaSnapshot, Role, Task, UsageRecord
from ..providers.registry import build_adapter
from ..services import quota_model, quota_service
from ..services.usage_calc import aggregate_usage, compute_account_quota
from ..utils import iso, utcnow
from .deps import get_db

router = APIRouter(prefix="/api", tags=["quota"])

SOURCE_STATES = ("official", "estimated", "cached", "simulated", "unknown", "unsupported")


async def _capabilities(provider: Provider) -> dict[str, str]:
    try:
        adapter = build_adapter(provider)
        return await adapter.get_capabilities()
    except Exception:
        return {}


def _block_state(block: dict | None) -> str:
    if not block:
        return "unknown"
    source = str(block.get("source") or "")
    if block.get("is_simulated") or source == "simulated":
        return "simulated"
    if block.get("is_estimated") or source == "estimated":
        return "estimated"
    if source == "manual":
        return "official"
    if source == "provider_reported":
        return "official"
    return "unknown"


def _block_public(block: dict) -> dict:
    return {
        "block_key": block.get("block_key"),
        "kind": block.get("kind"),
        "label": block.get("label") or block.get("block_key") or "",
        "unit": block.get("unit"),
        "limit": block.get("limit"),
        "used": block.get("used"),
        "remaining": block.get("remaining"),
        "remaining_percent": block.get("remaining_percent"),
        "window_minutes": block.get("window_minutes"),
        "resets_at": block.get("resets_at"),
        "expires_at": block.get("expires_at"),
        "reset_credits_available": block.get("reset_credits_available"),
        "source": block.get("source"),
        "is_estimated": bool(block.get("is_estimated")),
        "is_simulated": bool(block.get("is_simulated")),
        "source_state": _block_state(block),
        "meta": block.get("meta") or {},
        "updated_at": block.get("updated_at"),
    }


def _source_state(quota: dict, provider: Provider | None, caps: dict[str, str]) -> str:
    """official | estimated | cached | unknown | unsupported."""
    blocks = quota.get("blocks") or []
    if provider is not None and provider.is_mock:
        return "simulated"
    if blocks:
        states = {_block_state(b) for b in blocks}
        if "official" in states:
            return "official"
        if "estimated" in states:
            return "estimated"
        if "simulated" in states:
            return "simulated"
    get_usage = caps.get("get_usage", "unavailable")
    if get_usage != "available":
        if quota.get("limit") is not None and quota.get("source") in ("manual", "provider_reported"):
            return "official"
        return "unsupported"
    if quota.get("unknown"):
        return "unsupported"
    if quota.get("is_estimated") or quota.get("source") == "estimated":
        return "estimated"
    if quota.get("remaining") is not None:
        return "official"
    return "unknown"


def _source_detail(quota: dict, provider: Provider | None, caps: dict[str, str], state: str) -> str:
    kind = provider.kind if provider else "unknown"
    get_usage = caps.get("get_usage", "unavailable")
    if provider is not None and provider.is_mock:
        return "模拟平台：额度与用量均为模拟数据，不代表任何真实平台"
    if state == "official" and any(_block_state(b) == "official" for b in (quota.get("blocks") or [])):
        return "官方额度：由平台适配器上报并记录为额度块与快照"
    if state == "official":
        return "手动额度：剩余 = 手动上限 − 本地已记录用量（手动补录优先于平台上报）"
    if state == "estimated":
        return "部分用量为估算，剩余额度仅供参考"
    if state == "unsupported":
        if get_usage != "available":
            if kind == "workbuddy":
                return "CodeBuddy CLI 不提供实时积分余额查询；可在官方控制台查看并手动补录"
            if kind == "openai_compatible":
                return "OpenAI 兼容接口标准不返回账户余额；仅能记录本次响应上报的用量"
            if kind == "codex":
                return "Codex 额度依赖 Codex App Server 实时读取；当前登录或订阅未返回额度窗口"
            return "当前平台不支持实时查询余额"
        return {"codex": "Codex CLI 不提供实时余额或五小时/周窗口查询；请在官方订阅页面查看"}.get(
            kind, "当前平台不支持实时查询余额")
    if quota.get("limit") is None and not quota.get("blocks"):
        return "尚未同步到官方额度，也未设置手动额度上限；剩余额度未知"
    return "额度信息以本地数据库与平台适配器为准"


def _window_key(window: dict) -> str:
    minutes = window.get("window_minutes")
    if isinstance(minutes, (int, float)):
        if minutes <= 300:
            return "5h"
        if minutes >= 10080:
            return "weekly"
        if minutes >= 1440:
            return f"{int(round(minutes / 1440))}d"
        return f"{int(round(minutes / 60))}h"
    return str(window.get("block_key") or window.get("kind") or "window")


def _account_windows(blocks: list[dict]) -> list[dict[str, Any]]:
    """Percentage windows reported for one account, from its quota blocks."""
    out: list[dict[str, Any]] = []
    for b in blocks:
        if b.get("kind") != quota_model.KIND_PERCENT:
            continue
        rp = b.get("remaining_percent")
        used = b.get("used")
        if used is None:
            used = (b.get("meta") or {}).get("used_percent")
        out.append({
            "key": _window_key(b),
            "block_key": b.get("block_key"),
            "label": b.get("label") or b.get("block_key"),
            "kind": (b.get("meta") or {}).get("kind") or "window",
            "supported": True,
            "reported": rp is not None or used is not None,
            "remaining_percent": rp,
            "used_percent": used,
            "window_minutes": b.get("window_minutes"),
            "resets_at": b.get("resets_at"),
            "reset_credits_available": b.get("reset_credits_available"),
            "source_state": _block_state(b),
            "limit_id": (b.get("meta") or {}).get("limit_id"),
            "note": None,
        })
    out.sort(key=lambda w: (w.get("window_minutes") if isinstance(w.get("window_minutes"), (int, float)) else 10 ** 9))
    return out


def _platform_windows(kind: str, caps: dict[str, str], accounts: list[dict]) -> list[dict[str, Any]]:
    """Capability view of subscription windows. Numbers only appear when reported."""
    get_usage = caps.get("get_usage", "unavailable")
    reported: list[dict[str, Any]] = []
    for acct in accounts:
        reported.extend(acct.get("windows") or [])
    if reported:
        return reported
    if kind == "mock":
        return [
            {
                "key": "simulated", "label": "模拟平台（不区分真实窗口）", "supported": True,
                "reported": False, "remaining_percent": None, "resets_at": None,
                "source_state": "simulated",
                "note": "模拟平台：用于演示界面结构，所有数字均为模拟",
            }
        ]
    if kind == "codex":
        note = ("Codex 通过官方 App Server 读取五小时/周窗口；添加登录账号并同步后在此显示"
                if get_usage == "available" else "Codex CLI 未提供窗口余量读取")
        return [
            {"key": "5h", "label": "五小时窗口", "supported": get_usage == "available", "reported": False,
             "remaining_percent": None, "resets_at": None, "note": note},
            {"key": "weekly", "label": "每周窗口", "supported": get_usage == "available", "reported": False,
             "remaining_percent": None, "resets_at": None, "note": note},
        ]
    if kind == "workbuddy":
        note = "CodeBuddy CLI 未提供窗口余量读取；WorkBuddy 积分以后续官方积分接口为准"
        return [
            {"key": "5h", "label": "五小时窗口", "supported": False, "reported": False,
             "remaining_percent": None, "resets_at": None, "note": note},
            {"key": "weekly", "label": "每周窗口", "supported": False, "reported": False,
             "remaining_percent": None, "resets_at": None, "note": note},
        ]
    if kind == "openai_compatible":
        return [{"key": "api", "label": "按量计费（无订阅窗口）", "supported": False, "reported": False,
                 "remaining_percent": None, "resets_at": None, "note": "API 计费没有订阅窗口"}]
    return []


def _feature_state(kind: str, caps: dict[str, str], accounts: list[dict], feature: str) -> str:
    if kind == "mock":
        return "simulated"
    blocks = [b for a in accounts for b in (a.get("blocks") or [])]
    if feature == "windows":
        if any(b.get("kind") == quota_model.KIND_PERCENT for b in blocks):
            return "supported"
        return "supported" if caps.get("get_usage") == "available" else "unsupported"
    if feature == "credit_balance":
        if kind == "codex" and any(b.get("kind") == quota_model.KIND_CREDITS for b in blocks):
            return "supported"
        return "unsupported"
    if feature == "reset_rights":
        if any(b.get("reset_credits_available") is not None for b in blocks):
            return "supported"
        return "unsupported"
    if feature == "subscription_tier":
        if any((b.get("meta") or {}).get("plan_type") for b in blocks):
            return "supported"
        return "unsupported"
    return "unsupported"


def _platform_summaries(
    providers: list[Provider],
    caps_by_provider: dict[int, dict[str, str]],
    account_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in providers:
        caps = caps_by_provider.get(p.id, {})
        p_accounts = [x for x in account_items if x["provider_id"] == p.id]
        blocks = [b for a in p_accounts for b in (a.get("blocks") or [])]
        feature_status = {
            feature: _feature_state(p.kind, caps, p_accounts, feature)
            for feature in ("windows", "credit_balance", "reset_rights", "credit_packs",
                            "credit_expiry", "free_model_quota", "subscription_tier")
        }
        notes: list[str] = []
        if p.is_mock:
            notes.append("模拟平台：用于演示界面结构，所有数字均为模拟")
        else:
            if p.kind == "codex" and caps.get("get_usage") == "available":
                notes.append("Codex 官方 App Server 已接入：登录并同步后读取五小时/周窗口、点数与重置权益")
            elif caps.get("get_usage") == "available":
                notes.append(f"{p.display_name} 已将 get_usage 标记为可用")
            else:
                notes.append(f"{p.display_name} 当前适配器不支持官方额度查询（get_usage 不可用）")
            unsupported = [name for name in ("credit_packs", "credit_expiry", "free_model_quota")
                           if feature_status[name] == "unsupported"]
            if unsupported:
                notes.append("积分包 / 赠送 / 到期 / 免费模型额度等需要官方账户接口，当前后端未接入，界面如实标注为不支持")
        out.append({
            "id": p.id, "kind": p.kind, "name": p.name, "display_name": p.display_name,
            "is_mock": p.is_mock, "enabled": p.enabled, "status": p.status,
            "status_detail": p.status_detail, "capabilities": caps,
            "get_usage_supported": caps.get("get_usage") == "available",
            "account_count": len(p_accounts),
            "windows": _platform_windows(p.kind, caps, p_accounts),
            "feature_status": feature_status,
            "feature_note": "；".join(notes),
            "plan_type": next(((b.get("meta") or {}).get("plan_type") for b in blocks
                               if (b.get("meta") or {}).get("plan_type")), None),
            "last_sync_at": max((x.get("last_sync_at") or "" for x in p_accounts), default="") or None,
            "records_total": sum(1 for x in p_accounts if x["recent_records"] > 0),
            "total_recent_records": sum(x["recent_records"] for x in p_accounts),
        })
    return out


@router.get("/quota/filters")
async def quota_filters(db: AsyncSession = Depends(get_db)):
    providers = list((await db.execute(select(Provider).order_by(Provider.id))).scalars().all())
    accounts = list((await db.execute(select(Account).order_by(Account.id))).scalars().all())
    models = list((await db.execute(select(ModelRecord).order_by(ModelRecord.id))).scalars().all())
    roles = list((await db.execute(select(Role).order_by(Role.id))).scalars().all())
    projects = list((await db.execute(select(Project).order_by(Project.id))).scalars().all())
    caps_by_provider = {p.id: await _capabilities(p) for p in providers}
    empty_items = [{"provider_id": a.provider_id, "recent_records": 0} for a in accounts]
    return {
        "platforms": _platform_summaries(providers, caps_by_provider, empty_items),
        "accounts": [{"id": a.id, "label": a.label, "provider_id": a.provider_id} for a in accounts],
        "models": [{"id": m.id, "key": m.model_key, "name": m.display_name, "provider_id": m.provider_id} for m in models],
        "agents": [{"id": r.id, "key": r.template_key, "name": r.name} for r in roles],
        "projects": [{"id": p.id, "name": p.name} for p in projects],
    }


def _quota_with_blocks(quota: dict, blocks: list[dict]) -> dict:
    merged = dict(quota)
    merged["blocks"] = blocks
    return merged


@router.get("/quota/center")
async def quota_center(db: AsyncSession = Depends(get_db)):
    providers = list((await db.execute(select(Provider).order_by(Provider.id))).scalars().all())
    accounts = list((await db.execute(select(Account).order_by(Account.id))).scalars().all())
    models = list((await db.execute(select(ModelRecord))).scalars().all())
    records = list((await db.execute(select(UsageRecord).order_by(UsageRecord.recorded_at.desc(), UsageRecord.id.desc()))).scalars().all())
    block_rows = list((await db.execute(select(QuotaBlock))).scalars().all())
    snapshot_rows = list((await db.execute(select(QuotaSnapshot))).scalars().all())
    by_account: dict[int, list[UsageRecord]] = defaultdict(list)
    for r in records:
        if r.account_id is not None:
            by_account[r.account_id].append(r)
    blocks_by_account: dict[int, list[dict]] = defaultdict(list)
    for row in block_rows:
        item = quota_model.block_to_dict(row)
        item["updated_at"] = iso(row.updated_at) if row.updated_at else None
        blocks_by_account[row.account_id].append(item)
    for items in blocks_by_account.values():
        items.sort(key=lambda b: (b.get("kind") or "", b.get("window_minutes") if b.get("window_minutes") is not None else 10 ** 9, b.get("block_key") or ""))

    snapshots_by_account: dict[int, list[QuotaSnapshot]] = defaultdict(list)
    for snap in snapshot_rows:
        snapshots_by_account[snap.account_id].append(snap)

    caps_by_provider: dict[int, dict[str, str]] = {}
    for p in providers:
        caps_by_provider[p.id] = await _capabilities(p)

    account_items: list[dict[str, Any]] = []
    for a in accounts:
        p = next((x for x in providers if x.id == a.provider_id), None)
        caps = caps_by_provider.get(a.provider_id, {})
        blocks = blocks_by_account.get(a.id, [])
        quota = quota_model.account_quota_view(blocks, a, by_account.get(a.id, []))
        state = _source_state(quota, p, caps)
        windows = _account_windows(blocks)
        last_sync_error = quota_service._last_sync_error.get(a.id)
        snaps = snapshots_by_account.get(a.id, [])
        last_sync = max((s.captured_at for s in snaps), default=None)
        low = bool(quota.get("low"))
        expiring = bool(quota.get("expiring"))
        account_items.append({
            "account_id": a.id, "label": a.label, "provider_id": a.provider_id,
            "provider_name": p.display_name if p else None, "provider_kind": p.kind if p else None,
            "is_mock": bool(p.is_mock) if p else False,
            "status": a.status, "status_detail": a.status_detail,
            "quota_type": a.quota_type, "auth_mode": a.auth_mode,
            "limit": quota["limit"], "used": quota["used"], "remaining": quota["remaining"],
            "unit": quota["unit"], "source": quota["source"], "is_estimated": quota["is_estimated"],
            "exhausted": quota["exhausted"], "unknown": quota["unknown"],
            "updated_at": iso(quota["updated_at"]) if quota["updated_at"] else None,
            "last_sync_at": iso(last_sync) if last_sync else None,
            "last_sync_error": last_sync_error,
            "source_state": state, "source_detail": _source_detail(quota, p, caps, state),
            "low": low, "expiring": expiring, "expiring_blocks": quota.get("expiring_blocks") or [],
            "next_reset_at": quota.get("next_reset_at"), "next_expiry_at": quota.get("next_expiry_at"),
            "get_usage_supported": caps.get("get_usage") == "available",
            "blocks": [_block_public(b) for b in blocks],
            "windows": windows,
            "models": [
                {"id": m.id, "model_key": m.model_key, "display_name": m.display_name}
                for m in models if m.provider_id == a.provider_id
            ],
            "recent_records": len(by_account.get(a.id, [])),
        })

    platforms = _platform_summaries(providers, caps_by_provider, account_items)

    now = utcnow()
    since_30 = now - timedelta(days=30)
    recent = [r for r in records if r.recorded_at and r.recorded_at >= since_30]
    trend: dict[str, dict[str, Any]] = {}
    for r in recent:
        day = r.recorded_at.strftime("%Y-%m-%d")
        bucket = trend.setdefault(day, {"date": day, "records": 0, "credits": 0.0, "cost_usd": 0.0, "has_cost": False, "tokens_total": 0, "simulated": 0, "estimated": 0})
        bucket["records"] += 1
        bucket["credits"] += float(r.credits or 0)
        bucket["tokens_total"] += int(r.tokens_in or 0) + int(r.tokens_out or 0)
        if r.cost_usd is not None:
            bucket["has_cost"] = True
            bucket["cost_usd"] += float(r.cost_usd)
        if r.source == "simulated":
            bucket["simulated"] += 1
        if r.is_estimated:
            bucket["estimated"] += 1
    trend_list = []
    for day in sorted(trend):
        b = trend[day]
        b["credits"] = round(b["credits"], 4)
        b["cost_usd"] = round(b["cost_usd"], 6) if b["has_cost"] else None
        b.pop("has_cost", None)
        trend_list.append(b)

    alerts: list[dict[str, Any]] = []
    for item in account_items:
        if item["status"] in ("auth_expired", "unavailable"):
            alerts.append({"level": "danger", "account_id": item["account_id"], "title": f"{item['label']}：账号不可用", "detail": item["status_detail"] or item["status"]})
        elif item["exhausted"]:
            alerts.append({"level": "danger", "account_id": item["account_id"], "title": f"{item['label']}：额度已用尽", "detail": item["status_detail"] or "剩余额度为 0，相关任务会暂停"})
        elif item["expiring"]:
            names = "、".join(b.get("label") or b.get("block_key") for b in item["blocks"] if b.get("block_key") in (item.get("expiring_blocks") or []))
            alerts.append({"level": "warn", "account_id": item["account_id"], "title": f"{item['label']}：有额度即将到期", "detail": f"即将到期：{names or '积分/额度包'}，到期时间 {item.get('next_expiry_at') or '未知'}"})
        elif item["low"]:
            if item["remaining"] is not None and item["limit"] is not None:
                detail = f"剩余 {item['remaining']} {item['unit']} / 上限 {item['limit']}（≤15%）"
            else:
                detail = "存在剩余百分比 ≤ 15% 的额度窗口"
            alerts.append({"level": "warn", "account_id": item["account_id"], "title": f"{item['label']}：额度偏低", "detail": detail})
        elif item["source_state"] == "unsupported":
            alerts.append({"level": "info", "account_id": item["account_id"], "title": f"{item['label']}：平台不支持实时余额查询", "detail": item["source_detail"]})
        elif item["source_state"] == "unknown":
            alerts.append({"level": "info", "account_id": item["account_id"], "title": f"{item['label']}：额度未知", "detail": item["source_detail"]})
        if item.get("last_sync_error"):
            alerts.append({"level": "warn", "account_id": item["account_id"], "title": f"{item['label']}：官方额度同步失败", "detail": item["last_sync_error"]})

    return {
        "generated_at": iso(now),
        "accounts": account_items,
        "platforms": platforms,
        "trend": trend_list,
        "alerts": alerts,
        "totals": aggregate_usage(records),
        "record_count": len(records),
        "record_with_estimates": sum(1 for r in records if r.is_estimated or r.source == "simulated"),
        "note": "所有额度信息以本地数据库与平台适配器为准：未知即显示未知，估算与模拟均单独标注，绝不相加不同单位。",
    }


@router.get("/quota/snapshots")
async def quota_snapshots(
    account_id: int | None = Query(default=None),
    block_key: str | None = Query(default=None),
    limit: int = Query(default=120, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """Quota block snapshots (history) captured by the sync service."""
    q = select(QuotaSnapshot).order_by(QuotaSnapshot.id.desc()).limit(limit)
    if account_id is not None:
        q = q.where(QuotaSnapshot.account_id == account_id)
    if block_key:
        q = q.where(QuotaSnapshot.block_key == block_key)
    rows = list((await db.execute(q)).scalars().all())
    items = [{
        "id": r.id, "account_id": r.account_id, "provider_id": r.provider_id, "block_key": r.block_key,
        "captured_at": iso(r.captured_at), "source": r.source, "data": r.data or {},
    } for r in rows]
    items.reverse()
    return {"items": items, "count": len(items)}


@router.get("/quota/detail")
async def quota_detail(
    limit: int = Query(default=300, ge=1, le=1000),
    platform: str | None = Query(default=None),
    account: int | None = Query(default=None),
    model: int | None = Query(default=None),
    role: int | None = Query(default=None),
    project: int | None = Query(default=None),
    agent: str | None = Query(default=None, description="角色 key：developer / reviewer / qa ..."),
    from_: str | None = Query(default=None, alias="from"),
    to: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    providers = {p.id: p for p in (await db.execute(select(Provider))).scalars().all()}
    accounts = {a.id: a for a in (await db.execute(select(Account))).scalars().all()}
    models = {m.id: m for m in (await db.execute(select(ModelRecord))).scalars().all()}
    roles = {r.id: r for r in (await db.execute(select(Role))).scalars().all()}
    projects = {p.id: p for p in (await db.execute(select(Project))).scalars().all()}
    tasks = {t.id: t for t in (await db.execute(select(Task))).scalars().all()}

    def parse_dt(raw: str | None) -> datetime | None:
        if not raw:
            return None
        try:
            value = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    start, end = parse_dt(from_), parse_dt(to)
    if end is not None and len((to or "").strip()) == 10:
        end = end + timedelta(days=1)

    rows = list((await db.execute(select(UsageRecord).order_by(UsageRecord.recorded_at.desc(), UsageRecord.id.desc()).limit(2000))).scalars().all())
    out: list[dict[str, Any]] = []
    matched = 0
    for r in rows:
        acct = accounts.get(r.account_id) if r.account_id else None
        prov = providers.get(r.provider_id or (acct.provider_id if acct else None) or -1)
        role = roles.get(r.role_id) if r.role_id else None
        model = models.get(r.model_id) if r.model_id else None
        task = tasks.get(r.task_id) if r.task_id else None
        if platform and (prov is None or (platform.isdigit() and prov.id != int(platform)) or (not platform.isdigit() and prov.kind != platform)):
            continue
        if account is not None and r.account_id != account:
            continue
        if model is not None and r.model_id != model:
            continue
        if role is not None and r.role_id != role:
            continue
        if agent and (role is None or role.template_key != agent):
            continue
        if project is not None and r.project_id != project:
            continue
        if start is not None and (r.recorded_at is None or r.recorded_at < start):
            continue
        if end is not None and (r.recorded_at is None or r.recorded_at >= end):
            continue
        matched += 1
        if len(out) >= limit:
            continue
        out.append({
            "id": r.id, "recorded_at": iso(r.recorded_at),
            "project_id": r.project_id, "project_name": projects[r.project_id].name if r.project_id in projects else None,
            "task_id": r.task_id, "task_title": task.title if task else None,
            "agent_key": role.template_key if role else None, "agent_name": role.name if role else None,
            "account_id": r.account_id, "account_label": acct.label if acct else None,
            "provider_id": prov.id if prov else None, "provider_name": prov.display_name if prov else None,
            "provider_kind": prov.kind if prov else None, "is_mock": bool(prov.is_mock) if prov else False,
            "model_id": r.model_id, "model_key": model.model_key if model else None,
            "model_name": model.display_name if model else None,
            "tokens_in": r.tokens_in, "tokens_out": r.tokens_out, "credits": r.credits, "cost_usd": r.cost_usd,
            "unit": r.unit, "source": r.source, "is_estimated": r.is_estimated, "note": r.note,
        })
    return {
        "records": out, "total_matched": matched, "truncated": matched > limit,
        "filters": {
            "platforms": [{"id": p.id, "kind": p.kind, "name": p.display_name} for p in providers.values()],
            "accounts": [{"id": a.id, "label": a.label, "provider_id": a.provider_id} for a in accounts.values()],
            "models": [{"id": m.id, "key": m.model_key, "name": m.display_name, "provider_id": m.provider_id} for m in models.values()],
            "roles": sorted({(r.template_key, r.name) for r in roles.values()}, key=lambda x: x[0]),
            "projects": [{"id": p.id, "name": p.name} for p in projects.values()],
        },
    }
