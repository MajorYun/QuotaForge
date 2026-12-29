"""Usage statistics, manual usage records, dashboard and settings endpoints."""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..command_guard import ALLOWED_BINARIES
from ..config import get_settings
from ..events import bus
from ..models import (
    Account,
    AppSetting,
    Approval,
    Artifact,
    ModelRecord,
    Plan,
    Project,
    Provider,
    Role,
    Task,
    Team,
    UsageRecord,
)
from ..schemas import SettingsUpdate, UsageManualCreate
from ..serializers import account_to_dict, artifact_to_dict, event_to_dict, task_to_dict, usage_to_dict
from ..services.seed import DEFAULT_SETTINGS
from ..services.usage_calc import aggregate_usage, compute_account_quota
from ..utils import clip, iso, utcnow
from .deps import get_bus, get_db, get_engine

router = APIRouter(prefix="/api", tags=["usage"])


def _public_settings() -> dict:
    s = get_settings()
    return {
        "host": s.host, "port": s.port, "data_dir": str(s.data_dir),
        "workspace_dir": str(s.workspace_dir), "version": s.version,
        "secret_backend": s.secret_backend,
        "default_max_parallel": s.max_parallel,
        "default_require_merge_approval": s.require_merge_approval,
        "default_verify_timeout_seconds": s.verify_timeout_seconds,
        "command_allowlist": sorted(ALLOWED_BINARIES),
    }


async def _runtime_settings(db: AsyncSession) -> dict:
    out: dict[str, Any] = {}
    for key, default in DEFAULT_SETTINGS.items():
        row = await db.get(AppSetting, key)
        value = row.value if row is not None else default
        if isinstance(value, dict) and "value" in value:
            value = value["value"]
        out[key] = value
    return out


@router.post("/quota/sync")
async def sync_all_quotas(account_id: Optional[int] = Query(default=None), db: AsyncSession = Depends(get_db)):
    """Manually refresh official quota for all accounts (or one account)."""
    from ..services import quota_service

    results = await quota_service.sync_all(db, account_ids=[account_id] if account_id is not None else None)
    for item in results:
        if item.get("ok"):
            bus.publish("quota_update", {"account_id": item["account_id"], "source": "provider_reported"})
            bus.publish("account_update", {"account_id": item["account_id"]})
    out = []
    for item in results:
        entry = dict(item)
        if item.get("ok"):
            entry["blocks"] = await quota_service.list_blocks_dicts(db, item["account_id"])
        out.append(entry)
    return {"results": out}


@router.get("/quota/blocks")
async def list_quota_blocks(db: AsyncSession = Depends(get_db)):
    """All quota blocks grouped by account (unified model)."""
    from ..services import quota_service

    accounts = (await db.execute(select(Account).order_by(Account.id))).scalars().all()
    providers = {p.id: p for p in (await db.execute(select(Provider))).scalars().all()}
    out = []
    for a in accounts:
        p = providers.get(a.provider_id)
        quota = await quota_service.quota_view(db, a)
        out.append({
            "account_id": a.id, "account_label": a.label,
            "provider_id": a.provider_id, "provider_kind": p.kind if p else None,
            "provider_name": p.display_name if p else None, "is_mock": bool(p.is_mock) if p else False,
            "quota": quota,
        })
    return {"accounts": out}


@router.get("/settings")
async def get_app_settings(db: AsyncSession = Depends(get_db)):
    runtime = await _runtime_settings(db)
    return {"runtime": runtime, "static": _public_settings()}


@router.patch("/settings")
async def update_app_settings(payload: SettingsUpdate, db: AsyncSession = Depends(get_db),
                              engine=Depends(get_engine)):
    fields = payload.model_dump(exclude_unset=True)
    for key, value in fields.items():
        if value is None:
            continue
        if key not in DEFAULT_SETTINGS:
            continue
        row = await db.get(AppSetting, key)
        if row is None:
            db.add(AppSetting(key=key, value=value))
        else:
            row.value = value
            row.updated_at = utcnow()
    await db.commit()
    runtime = await _runtime_settings(db)
    bus.publish("settings_update", {"runtime": runtime})
    engine.notify()
    return {"runtime": runtime, "static": _public_settings()}


# ---------------------------------------------------------------------------
# usage
# ---------------------------------------------------------------------------
@router.get("/usage/summary")
async def usage_summary(project_id: int | None = None, db: AsyncSession = Depends(get_db)):
    q = select(UsageRecord)
    if project_id is not None:
        q = q.where(UsageRecord.project_id == project_id)
    records = list((await db.execute(q)).scalars().all())
    totals = aggregate_usage(records)

    providers = {p.id: p for p in (await db.execute(select(Provider))).scalars().all()}
    accounts = {a.id: a for a in (await db.execute(select(Account))).scalars().all()}
    roles = {r.id: r for r in (await db.execute(select(Role))).scalars().all()}
    teams = {t.id: t for t in (await db.execute(select(Team))).scalars().all()}
    projects = {p.id: p for p in (await db.execute(select(Project))).scalars().all()}
    models = {m.id: m for m in (await db.execute(select(ModelRecord))).scalars().all()}

    def label_for(group: str, key: Any) -> str:
        if group == "provider":
            p = providers.get(key)
            return f"{p.display_name}{'（模拟）' if p.is_mock else ''}" if p else "未知平台"
        if group == "account":
            a = accounts.get(key)
            if not a:
                return "未知账号"
            p = providers.get(a.provider_id)
            return f"{a.label} · {p.display_name if p else ''}".strip()
        if group == "role":
            r = roles.get(key)
            if not r:
                return "未知角色"
            t = teams.get(r.team_id) if r.team_id else None
            return f"{r.name} · {t.name}" if t else r.name
        if group == "project":
            p = projects.get(key)
            return p.name if p else "未归属项目"
        if group == "model":
            m = models.get(key)
            return m.model_key if m else "未知模型"
        return str(key)

    groups_out = []
    for group in ("provider", "account", "role", "project", "model"):
        buckets: dict[Any, list[UsageRecord]] = {}
        for r in records:
            key = getattr(r, f"{group}_id")
            buckets.setdefault(key, []).append(r)
        items = []
        for key, recs in buckets.items():
            agg = aggregate_usage(recs)
            items.append({"key": key, "label": label_for(group, key), **agg,
                          "is_estimated": any(x.is_estimated for x in recs)})
        items.sort(key=lambda x: (-(x["credits"] or 0), -(x["tokens_total"] or 0)))
        groups_out.append({"group": group, "items": items})

    accounts_out = []
    for a in accounts.values():
        all_recs = list((await db.execute(select(UsageRecord).where(UsageRecord.account_id == a.id))).scalars().all())
        quota = compute_account_quota(a, all_recs)
        accounts_out.append({
            "account_id": a.id, "label": a.label,
            "provider": (providers.get(a.provider_id).display_name if providers.get(a.provider_id) else None),
            "is_mock": bool(providers.get(a.provider_id).is_mock) if providers.get(a.provider_id) else False,
            "status": a.status, "quota": {
                "limit": quota["limit"], "used": quota["used"], "remaining": quota["remaining"],
                "unit": quota["unit"], "source": quota["source"], "is_estimated": quota["is_estimated"],
                "updated_at": iso(quota["updated_at"]) if quota["updated_at"] else None,
                "unknown": quota["unknown"], "exhausted": quota["exhausted"],
            },
        })

    return {
        "totals": totals,
        "groups": groups_out,
        "accounts": accounts_out,
        "records_with_estimates": sum(1 for r in records if r.is_estimated),
        "note": "余额未知时显示为未知，不以 0 代替；模拟与估算数据均有来源标记",
    }


@router.get("/usage/records")
async def usage_records(limit: int = Query(default=100, le=500), project_id: int | None = None,
                        account_id: int | None = None, db: AsyncSession = Depends(get_db)):
    q = select(UsageRecord)
    if project_id is not None:
        q = q.where(UsageRecord.project_id == project_id)
    if account_id is not None:
        q = q.where(UsageRecord.account_id == account_id)
    rows = (await db.execute(q.order_by(UsageRecord.id.desc()).limit(limit))).scalars().all()
    tasks = {t.id: t for t in (await db.execute(select(Task))).scalars().all()}
    roles = {r.id: r for r in (await db.execute(select(Role))).scalars().all()}
    accounts = {a.id: a for a in (await db.execute(select(Account))).scalars().all()}
    projects = {p.id: p for p in (await db.execute(select(Project))).scalars().all()}
    out = []
    for r in rows:
        d = usage_to_dict(r)
        d["task_title"] = tasks[r.task_id].title if r.task_id in tasks else None
        d["role_name"] = roles[r.role_id].name if r.role_id in roles else None
        d["account_label"] = accounts[r.account_id].label if r.account_id in accounts else None
        d["project_name"] = projects[r.project_id].name if r.project_id in projects else None
        out.append(d)
    return {"records": out}


@router.post("/usage/records", status_code=201)
async def add_manual_usage(payload: UsageManualCreate, db: AsyncSession = Depends(get_db)):
    if payload.account_id is None and payload.project_id is None:
        raise HTTPException(status_code=400, detail="手动用量必须至少关联一个账号或项目")
    account = None
    if payload.account_id is not None:
        account = await db.get(Account, payload.account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="账号不存在")
    project = None
    if payload.project_id is not None:
        project = await db.get(Project, payload.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="项目不存在")
    role = None
    if payload.role_id is not None:
        role = await db.get(Role, payload.role_id)
        if role is None:
            raise HTTPException(status_code=404, detail="角色不存在")
    if payload.credits < 0 or (payload.cost_usd is not None and payload.cost_usd < 0):
        raise HTTPException(status_code=400, detail="用量数值不能为负")
    unit = payload.unit or (account.quota_unit if account is not None else "credits")
    rec = UsageRecord(
        project_id=payload.project_id, task_id=payload.task_id, provider_id=account.provider_id if account else None,
        account_id=payload.account_id, role_id=payload.role_id, model_id=role.model_id if role else None,
        tokens_in=max(0, payload.tokens_in), tokens_out=max(0, payload.tokens_out),
        credits=float(payload.credits or 0.0),
        cost_usd=(float(payload.cost_usd) if payload.cost_usd is not None else None),
        unit=unit, source="manual", is_estimated=False, note=clip(payload.note or "用户手动补录", 380),
        recorded_at=utcnow(),
    )
    db.add(rec)
    if account is not None:
        account.quota_source = "manual"
        account.quota_updated_at = utcnow()
        await db.flush()
        recs = (await db.execute(select(UsageRecord).where(UsageRecord.account_id == account.id))).scalars().all()
        quota = compute_account_quota(account, recs)
        if account.status == "quota_exceeded" and quota["remaining"] is not None and quota["remaining"] > 0:
            account.status = "active"
            account.status_detail = "补录用量后额度仍有余额，已恢复可用状态"
    await db.commit()
    bus.publish("usage", {"record": usage_to_dict(rec), "account_id": payload.account_id,
                          "project_id": payload.project_id})
    return usage_to_dict(rec)


# ---------------------------------------------------------------------------
# dashboard
# ---------------------------------------------------------------------------
@router.get("/dashboard")
async def dashboard(db: AsyncSession = Depends(get_db), engine=Depends(get_engine)):
    task_rows = (await db.execute(select(Task.status, func.count(Task.id)).group_by(Task.status))).all()
    by_status = {row[0]: int(row[1]) for row in task_rows}
    accounts = (await db.execute(select(Account))).scalars().all()
    providers = {p.id: p for p in (await db.execute(select(Provider))).scalars().all()}
    projects = (await db.execute(select(Project).order_by(Project.id.desc()))).scalars().all()
    teams = (await db.execute(select(Team))).scalars().all()
    roles = (await db.execute(select(Role))).scalars().all()
    role_by_id = {r.id: r for r in roles}
    project_by_id = {p.id: p for p in projects}
    account_by_id = {a.id: a for a in accounts}
    model_by_id = {m.id: m for m in (await db.execute(select(ModelRecord))).scalars().all()}

    quotas = []
    for a in accounts:
        recs = (await db.execute(select(UsageRecord).where(UsageRecord.account_id == a.id))).scalars().all()
        quota = compute_account_quota(a, recs)
        quotas.append({
            "account_id": a.id, "label": a.label, "status": a.status,
            "provider": providers[a.provider_id].display_name if a.provider_id in providers else None,
            "is_mock": bool(providers[a.provider_id].is_mock) if a.provider_id in providers else False,
            "limit": quota["limit"], "used": quota["used"], "remaining": quota["remaining"],
            "unit": quota["unit"], "source": quota["source"], "is_estimated": quota["is_estimated"],
            "unknown": quota["unknown"], "updated_at": iso(quota["updated_at"]) if quota["updated_at"] else None,
        })

    recent_tasks = (await db.execute(select(Task).order_by(Task.updated_at.desc(), Task.id.desc()).limit(8))).scalars().all()
    recent_artifacts = (await db.execute(select(Artifact).order_by(Artifact.id.desc()).limit(8))).scalars().all()
    drafts = (await db.execute(select(Plan).where(Plan.status == "draft").order_by(Plan.id.desc()).limit(5))).scalars().all()
    attention = list((await db.execute(select(Task).where(Task.status.in_(["awaiting_approval", "quota_exceeded", "blocked", "failed"]))
                                       .order_by(Task.updated_at.desc()).limit(10))).scalars().all())
    records = list((await db.execute(select(UsageRecord))).scalars().all())
    totals = aggregate_usage(records)
    mock_records = sum(1 for r in records if r.source == "simulated")

    def task_brief(t: Task) -> dict:
        role = role_by_id.get(t.role_id)
        proj = project_by_id.get(t.project_id)
        acct = account_by_id.get(t.assigned_account_id)
        mdl = model_by_id.get(t.assigned_model_id)
        return task_to_dict(t, role=role, project=proj, account=acct, model=mdl)

    return {
        "version": get_settings().version,
        "active_runs": len(engine.active_task_ids()),
        "counts": {
            "projects": len(projects), "teams": len(teams), "tasks_total": sum(by_status.values()),
            "tasks_by_status": by_status,
            "providers_enabled": sum(1 for p in providers.values() if p.enabled),
            "providers_total": len(providers),
            "accounts_total": len(accounts),
            "accounts_by_status": {s: sum(1 for a in accounts if a.status == s)
                                   for s in sorted({a.status for a in accounts})},
            "plans_draft": len(drafts),
        },
        "quotas": quotas,
        "recent_tasks": [task_brief(t) for t in recent_tasks],
        "recent_artifacts": [artifact_to_dict(a) for a in recent_artifacts],
        "draft_plans": [{"id": p.id, "project_id": p.project_id, "requirement": p.requirement,
                         "summary": p.summary, "created_at": iso(p.created_at)} for p in drafts],
        "attention": [task_brief(t) for t in attention],
        "usage": {"totals": totals, "mock_records": mock_records,
                  "by_provider": _group_totals(records, "provider_id", providers, "display_name")},
    }


def _group_totals(records: list[UsageRecord], field: str, lookup: dict, label_attr: str) -> list[dict]:
    buckets: dict[Any, list[UsageRecord]] = {}
    for r in records:
        buckets.setdefault(getattr(r, field), []).append(r)
    out = []
    for key, recs in buckets.items():
        obj = lookup.get(key)
        out.append({"key": key, "label": getattr(obj, label_attr, "未知") if obj is not None else "未知",
                    **aggregate_usage(recs)})
    out.sort(key=lambda x: -(x["credits"] or 0))
    return out
