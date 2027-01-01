"""Team, role template and role versioning endpoints."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select, text, delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..events import bus
from ..models import Account, ModelRecord, Provider, Role, RoleVersion, Task, Team, Project, Plan, TaskRun, UsageRecord
from ..schemas import RoleBindingIn, RoleCopy, RoleCreate, RoleUpdate, TeamCreate, TeamUpdate
from ..serializers import role_to_dict, team_to_dict
from ..services.prompts import ROLE_TEMPLATES, ROLE_TEMPLATE_BY_KEY, TASK_STATUSES, SECURITY_TEMPLATE
from ..utils import utcnow
from .deps import get_db

ACTIVE_TASK_STATUSES = ("pending", "running", "auditing", "awaiting_approval", "rework", "paused",
                        "quota_exceeded", "blocked")

router = APIRouter(prefix="/api", tags=["teams"])

TEMPLATE_PREFS = {
    "architect": ["architecture", "planning", "review"],
    "art_director": ["design", "image"],
    "developer": ["code"],
    "qa": ["testing"],
    "reviewer": ["audit", "review"],
    "release_engineer": ["docs"],
    "custom": [],
}


def pick_model(models: list[ModelRecord], template_key: str) -> ModelRecord | None:
    prefs = set(TEMPLATE_PREFS.get(template_key, []))
    best: ModelRecord | None = None
    best_score = -1
    for m in models:
        if not m.available:
            continue
        score = len(set(m.capabilities or []) & prefs)
        if score > best_score:
            best, best_score = m, score
    return best


def role_snapshot(r: Role) -> dict:
    return {
        "name": r.name, "title": r.title, "description": r.description, "system_prompt": r.system_prompt,
        "template_key": r.template_key, "provider_id": r.provider_id, "account_id": r.account_id,
        "model_id": r.model_id, "reasoning_level": r.reasoning_level,
        "allowed_tools": list(r.allowed_tools or []), "permissions": dict(r.permissions or {}),
        "budget_limit": r.budget_limit, "max_concurrency": r.max_concurrency,
    }


async def role_payload(db: AsyncSession, r: Role) -> dict:
    provider = await db.get(Provider, r.provider_id) if r.provider_id else None
    account = await db.get(Account, r.account_id) if r.account_id else None
    model = await db.get(ModelRecord, r.model_id) if r.model_id else None
    data = role_to_dict(r, provider, account, model)
    data["account_id"] = r.account_id
    data["model_id"] = r.model_id
    return data


async def team_payload(db: AsyncSession, team: Team) -> dict:
    roles = (await db.execute(select(Role).where(Role.team_id == team.id).order_by(Role.id))).scalars().all()
    return team_to_dict(team, [await role_payload(db, r) for r in roles])


async def _validate_binding(db: AsyncSession, provider_id: Any, account_id: Any, model_id: Any):
    vals = [provider_id, account_id, model_id]
    if all(v is None for v in vals):
        return None, None, None
    if any(v is None for v in vals):
        raise HTTPException(status_code=400, detail="角色绑定需同时指定平台、账号和模型（或全部留空）")
    provider = await db.get(Provider, provider_id)
    account = await db.get(Account, account_id)
    model = await db.get(ModelRecord, model_id)
    if provider is None:
        raise HTTPException(status_code=400, detail="绑定的平台不存在")
    if account is None or account.provider_id != provider_id:
        raise HTTPException(status_code=400, detail="绑定的账号不存在或不属于该平台")
    if model is None or model.provider_id != provider_id:
        raise HTTPException(status_code=400, detail="绑定的模型不存在或不属于该平台")
    return provider.id, account.id, model.id


async def _resolve_binding_input(db: AsyncSession, template_key: str, b: RoleBindingIn):
    provider_id, account_id, model_id = b.provider_id, b.account_id, b.model_id
    if account_id is not None:
        account = await db.get(Account, account_id)
        if account is None:
            raise HTTPException(status_code=400, detail=f"账号 {account_id} 不存在")
        if provider_id is None:
            provider_id = account.provider_id
        elif provider_id != account.provider_id:
            raise HTTPException(status_code=400, detail="账号不属于指定平台")
    if provider_id is not None and model_id is None:
        provider = await db.get(Provider, provider_id)
        if provider is None:
            raise HTTPException(status_code=400, detail=f"平台 {provider_id} 不存在")
        models = (await db.execute(select(ModelRecord).where(ModelRecord.provider_id == provider_id))).scalars().all()
        picked = pick_model(list(models), template_key)
        model_id = picked.id if picked else None
    return await _validate_binding(db, provider_id, account_id, model_id)


@router.get("/role-templates")
async def role_templates():
    return {"templates": [*ROLE_TEMPLATES, SECURITY_TEMPLATE]}


@router.get("/teams")
async def list_teams(include_archived: bool = False, db: AsyncSession = Depends(get_db)):
    stmt = select(Team).order_by(Team.id)
    if not include_archived:
        stmt = stmt.where(Team.archived_at.is_(None))
    teams = (await db.execute(stmt)).scalars().all()
    return {"teams": [await team_payload(db, t) for t in teams]}


@router.post("/teams", status_code=201)
async def create_team(payload: TeamCreate, db: AsyncSession = Depends(get_db)):
    # A team may be created empty or with unbound roles. Model/account selection
    # is always explicit via ``bindings``; never inferred from a single account.
    if payload.account_id is not None:
        raise HTTPException(status_code=400, detail="创建团队不再按账号自动选择模型，请显式提供 bindings 或留空后配置")
    team = Team(name=payload.name.strip(), description=payload.description or "", revision=1)
    db.add(team)
    await db.flush()

    binding_overrides = {b.template_key: b for b in payload.bindings}
    templates = [] if payload.empty_roles else list(ROLE_TEMPLATES)
    if "security_engineer" in binding_overrides and "security_engineer" not in {t["template_key"] for t in templates}:
        templates.append(SECURITY_TEMPLATE)
    for tpl in templates:
        key = tpl["template_key"]
        binding = (None, None, None)
        if key in binding_overrides:
            binding = await _resolve_binding_input(db, key, binding_overrides[key])
        role = Role(
            team_id=team.id, template_key=key, name=tpl["name"], title=tpl["title"],
            description=tpl["description"], system_prompt=tpl["system_prompt"],
            provider_id=binding[0], account_id=binding[1], model_id=binding[2],
            reasoning_level=tpl["reasoning_level"], allowed_tools=list(tpl["allowed_tools"]),
            permissions=dict(tpl["permissions"]), budget_limit=tpl["budget_limit"],
            max_concurrency=tpl["max_concurrency"], is_builtin=True, version=1,
        )
        db.add(role)
        await db.flush()
        db.add(RoleVersion(role_id=role.id, version=1, snapshot=role_snapshot(role), note="内置模板初始化"))
    await db.commit()
    bus.publish("team_update", {"team_id": team.id})
    return await team_payload(db, team)


@router.get("/teams/{team_id}")
async def get_team(team_id: int, db: AsyncSession = Depends(get_db)):
    team = await db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="团队不存在")
    return await team_payload(db, team)


@router.patch("/teams/{team_id}")
async def update_team(team_id: int, payload: TeamUpdate, db: AsyncSession = Depends(get_db)):
    team = await db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="团队不存在")
    if team.archived_at is not None:
        raise HTTPException(status_code=409, detail="团队已归档，请先恢复后再修改")
    if payload.expected_revision is not None and payload.expected_revision != team.revision:
        raise HTTPException(status_code=409, detail="团队版本已变化，请刷新后重试")
    if payload.name is not None:
        team.name = payload.name.strip()
    if payload.description is not None:
        team.description = payload.description
    team.revision += 1
    await db.commit()
    bus.publish("team_update", {"team_id": team.id})
    return await team_payload(db, team)


async def _team_impact(db: AsyncSession, team: Team) -> dict:
    role_ids = select(Role.id).where(Role.team_id == team.id)
    project_ids = list(await db.scalars(select(Project.id).where(Project.team_id == team.id).order_by(Project.id)))
    active_tasks = list(await db.scalars(
        select(Task.id).where(Task.team_id == team.id, Task.status.in_(ACTIVE_TASK_STATUSES)).order_by(Task.id)))
    task_count = int(await db.scalar(select(func.count(Task.id)).where(Task.team_id == team.id)) or 0)
    plan_count = int(await db.scalar(select(func.count(Plan.id)).where(Plan.team_id == team.id)) or 0)
    run_count = int(await db.scalar(select(func.count(TaskRun.id)).where(TaskRun.role_id.in_(role_ids))) or 0)
    usage_count = int(await db.scalar(select(func.count(UsageRecord.id)).where(UsageRecord.role_id.in_(role_ids))) or 0)
    role_version_count = int(await db.scalar(select(func.count(RoleVersion.id)).where(RoleVersion.role_id.in_(role_ids))) or 0)
    return {
        "team_id": team.id, "revision": team.revision, "archived": team.archived_at is not None,
        "projects": project_ids, "project_count": len(project_ids),
        "active_tasks": active_tasks, "active_task_count": len(active_tasks),
        "task_count": task_count, "plan_count": plan_count, "run_count": run_count,
        "usage_count": usage_count, "role_version_count": role_version_count,
        "has_history": bool(task_count or plan_count or run_count or usage_count or role_version_count > len(
            list(await db.scalars(select(Role.id).where(Role.team_id == team.id))))),
    }


@router.get("/teams/{team_id}/impact")
async def team_impact(team_id: int, db: AsyncSession = Depends(get_db)):
    team = await db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="团队不存在")
    return await _team_impact(db, team)


@router.post("/teams/{team_id}/archive")
async def archive_team(team_id: int, db: AsyncSession = Depends(get_db)):
    await db.execute(text("BEGIN IMMEDIATE"))
    team = await db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="团队不存在")
    if team.archived_at is not None:
        raise HTTPException(status_code=409, detail="团队已归档")
    impact = await _team_impact(db, team)
    if impact["projects"]:
        raise HTTPException(status_code=409, detail={
            "code": "team_has_projects", "message": "团队仍绑定项目，请先迁移或解绑项目",
            "projects": impact["projects"]})
    if impact["active_tasks"]:
        raise HTTPException(status_code=409, detail={
            "code": "team_has_active_tasks", "message": "团队仍有在途任务，请等待完成或先安全停止",
            "tasks": impact["active_tasks"]})
    team.archived_at = utcnow()
    team.revision += 1
    await db.commit()
    bus.publish("team_update", {"team_id": team.id, "archived": True})
    return await team_payload(db, team)


@router.post("/teams/{team_id}/restore")
async def restore_team(team_id: int, db: AsyncSession = Depends(get_db)):
    await db.execute(text("BEGIN IMMEDIATE"))
    team = await db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="团队不存在")
    if team.archived_at is None:
        raise HTTPException(status_code=409, detail="团队未归档")
    team.archived_at = None
    team.revision += 1
    await db.flush()
    issues = []
    for role in (await db.scalars(select(Role).where(Role.team_id == team.id).order_by(Role.id))):
        if role.account_id is None or role.model_id is None:
            issues.append({"role_id": role.id, "role_name": role.name, "reason": "未绑定账号和模型"})
            continue
        account = await db.get(Account, role.account_id)
        model = await db.get(ModelRecord, role.model_id)
        provider = await db.get(Provider, role.provider_id) if role.provider_id else None
        if (not provider or not provider.enabled or account is None or account.provider_id != provider.id
                or account.status != "active" or model is None or model.provider_id != provider.id or not model.available):
            issues.append({"role_id": role.id, "role_name": role.name, "reason": "原绑定账号或模型已不可用，请重新配置"})
    await db.commit()
    bus.publish("team_update", {"team_id": team.id, "archived": False})
    payload = await team_payload(db, team)
    payload["binding_issues"] = issues
    return payload


@router.delete("/teams/{team_id}")
async def delete_team(team_id: int, db: AsyncSession = Depends(get_db)):
    # SQLite: serialize reference checks and deletion with project/task creation.
    await db.execute(text("BEGIN IMMEDIATE"))
    team = await db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="团队不存在")
    role_ids = select(Role.id).where(Role.team_id == team_id)
    if await db.scalar(select(Project.id).where(Project.team_id == team_id)):
        raise HTTPException(409, "仍有项目绑定此团队，请先在项目设置中迁移到其他团队。不会自动解绑。")
    for model, condition in (
        (Plan, Plan.team_id == team_id),
        (Task, (Task.team_id == team_id) | Task.role_id.in_(role_ids)),
        (TaskRun, TaskRun.role_id.in_(role_ids)),
        (UsageRecord, UsageRecord.role_id.in_(role_ids)),
        (RoleVersion, RoleVersion.role_id.in_(role_ids) & (RoleVersion.version > 1)),
    ):
        if await db.scalar(select(model.id).where(condition).limit(1)):
            raise HTTPException(409, "存在计划、任务、运行、用量或角色版本历史，请保留旧团队，为新工作另建团队。")
    await db.execute(delete(RoleVersion).where(RoleVersion.role_id.in_(role_ids)))
    await db.execute(delete(Role).where(Role.team_id == team_id))
    await db.delete(team)
    await db.commit()
    bus.publish("team_update", {"team_id": team_id, "deleted": True})
    return {"ok": True}


@router.post("/teams/{team_id}/preflight")
async def team_preflight(team_id: int, payload: dict | None = None, db: AsyncSession = Depends(get_db)):
    from ..services.requirements import preflight
    team = await db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="团队不存在")
    if team.archived_at is not None:
        raise HTTPException(status_code=409, detail="团队已归档，无法派发新任务")
    data = payload or {}
    return await preflight(db, team, data.get("taskType"), data.get("risk"),
                           data.get("paths") or data.get("files"), data.get("tools"))


@router.post("/teams/{team_id}/roles", status_code=201)
async def create_role(team_id: int, payload: RoleCreate, db: AsyncSession = Depends(get_db)):
    team = await db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="团队不存在")
    if team.archived_at is not None:
        raise HTTPException(status_code=409, detail="团队已归档，请先恢复后再添加角色")
    if not payload.system_prompt.strip():
        raise HTTPException(status_code=400, detail="系统提示词不能为空")
    binding = await _validate_binding(db, payload.provider_id, payload.account_id, payload.model_id)
    template_key = payload.template_key if payload.template_key in ROLE_TEMPLATE_BY_KEY else "custom"
    tpl = ROLE_TEMPLATE_BY_KEY.get(template_key)
    role = Role(
        team_id=team_id, template_key=template_key, name=payload.name.strip(),
        title=payload.title or (tpl["title"] if tpl else "Custom Role"),
        description=payload.description or (tpl["description"] if tpl else ""),
        system_prompt=payload.system_prompt, provider_id=binding[0], account_id=binding[1], model_id=binding[2],
        reasoning_level=payload.reasoning_level, allowed_tools=payload.allowed_tools,
        permissions=payload.permissions, budget_limit=payload.budget_limit,
        max_concurrency=payload.max_concurrency, is_builtin=False, version=1,
    )
    db.add(role)
    await db.flush()
    db.add(RoleVersion(role_id=role.id, version=1, snapshot=role_snapshot(role), note="创建自定义角色"))
    await db.commit()
    bus.publish("team_update", {"team_id": team_id})
    return await role_payload(db, role)


@router.get("/roles/{role_id}")
async def get_role(role_id: int, db: AsyncSession = Depends(get_db)):
    role = await db.get(Role, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    return await role_payload(db, role)


@router.patch("/roles/{role_id}")
async def update_role(role_id: int, payload: RoleUpdate, db: AsyncSession = Depends(get_db)):
    role = await db.get(Role, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    if role.team_id and (await db.get(Team, role.team_id)).archived_at is not None:
        raise HTTPException(status_code=409, detail="团队已归档，请先恢复后再修改角色")
    fields = payload.model_dump(exclude_unset=True)
    note = fields.pop("note", "") or "更新角色配置"
    clear_binding = bool(fields.pop("clear_binding", False))
    if "system_prompt" in fields and fields["system_prompt"] is not None:
        if not str(fields["system_prompt"]).strip():
            raise HTTPException(status_code=400, detail="系统提示词不能为空")
        role.system_prompt = fields.pop("system_prompt")
    if clear_binding:
        role.provider_id = role.account_id = role.model_id = None
        for k in ("provider_id", "account_id", "model_id"):
            fields.pop(k, None)
    elif any(fields.get(k) is not None for k in ("provider_id", "account_id", "model_id")):
        binding = await _validate_binding(
            db,
            fields.pop("provider_id", None) or role.provider_id,
            fields.pop("account_id", None) or role.account_id,
            fields.pop("model_id", None) or role.model_id,
        )
        role.provider_id, role.account_id, role.model_id = binding
        for k in ("provider_id", "account_id", "model_id"):
            fields.pop(k, None)
    else:
        for k in ("provider_id", "account_id", "model_id"):
            fields.pop(k, None)
    for key in ("name", "title", "description", "reasoning_level", "allowed_tools", "permissions",
                "budget_limit", "max_concurrency"):
        if key in fields and fields[key] is not None:
            setattr(role, key, fields[key])
    role.version += 1
    db.add(RoleVersion(role_id=role.id, version=role.version, snapshot=role_snapshot(role), note=note))
    await db.commit()
    bus.publish("team_update", {"team_id": role.team_id})
    return await role_payload(db, role)


@router.post("/roles/{role_id}/copy", status_code=201)
async def copy_role(role_id: int, payload: RoleCopy, db: AsyncSession = Depends(get_db)):
    src = await db.get(Role, role_id)
    if src is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    target_team_id = payload.team_id or src.team_id
    team = await db.get(Team, target_team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="目标团队不存在")
    if team.archived_at is not None:
        raise HTTPException(status_code=409, detail="目标团队已归档")
    role = Role(
        team_id=target_team_id, template_key=src.template_key,
        name=payload.name or f"{src.name}（副本）", title=src.title, description=src.description,
        system_prompt=src.system_prompt, provider_id=src.provider_id, account_id=src.account_id,
        model_id=src.model_id, reasoning_level=src.reasoning_level, allowed_tools=list(src.allowed_tools or []),
        permissions=dict(src.permissions or {}), budget_limit=src.budget_limit,
        max_concurrency=src.max_concurrency, is_builtin=src.is_builtin, version=1,
    )
    db.add(role)
    await db.flush()
    db.add(RoleVersion(role_id=role.id, version=1, snapshot=role_snapshot(role), note=f"复制自角色 #{src.id}"))
    await db.commit()
    bus.publish("team_update", {"team_id": target_team_id})
    return await role_payload(db, role)


@router.delete("/roles/{role_id}")
async def delete_role(role_id: int, db: AsyncSession = Depends(get_db)):
    role = await db.get(Role, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    active = await db.scalar(select(func.count(Task.id)).where(
        Task.role_id == role_id, Task.status.notin_(["done", "failed", "cancelled", "draft"])))
    if active:
        raise HTTPException(status_code=409, detail="角色仍被进行中的任务使用，无法删除")
    team_id = role.team_id
    await db.delete(role)
    await db.commit()
    bus.publish("team_update", {"team_id": team_id})
    return {"ok": True}


@router.get("/roles/{role_id}/versions")
async def role_versions(role_id: int, db: AsyncSession = Depends(get_db)):
    role = await db.get(Role, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    versions = (await db.execute(select(RoleVersion).where(RoleVersion.role_id == role_id)
                                 .order_by(RoleVersion.version.desc()))).scalars().all()
    return {"role_id": role_id, "current_version": role.version,
            "versions": [{"id": v.id, "version": v.version, "note": v.note,
                          "created_at": v.created_at.isoformat() + "Z", "snapshot": v.snapshot} for v in versions]}


@router.post("/roles/{role_id}/versions/{version}/restore")
async def restore_role_version(role_id: int, version: int, db: AsyncSession = Depends(get_db)):
    role = await db.get(Role, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    rv = await db.scalar(select(RoleVersion).where(RoleVersion.role_id == role_id, RoleVersion.version == version))
    if rv is None:
        raise HTTPException(status_code=404, detail="版本不存在")
    snap = rv.snapshot or {}
    for key in ("name", "title", "description", "system_prompt", "reasoning_level", "allowed_tools",
                "permissions", "budget_limit", "max_concurrency", "provider_id", "account_id", "model_id"):
        if key in snap:
            setattr(role, key, snap[key])
    role.version += 1
    db.add(RoleVersion(role_id=role.id, version=role.version, snapshot=role_snapshot(role),
                       note=f"恢复到版本 v{version}"))
    await db.commit()
    bus.publish("team_update", {"team_id": role.team_id})
    return await role_payload(db, role)
