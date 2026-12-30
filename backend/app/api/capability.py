"""Capability centre endpoints: experts, skills and development tools.

Every payload is honest about what the backend can really do:

* Experts are roles (``roles`` table) + the executable role templates
  (``services.prompts.ROLE_TEMPLATES``). Categories without a template are
  labelled ``source="template_missing"`` instead of being invented.
* Skills are a read-only registry (``services.capability.SKILLS_REGISTRY``) until
  installation endpoints exist; install/update/rollback are reported as
  ``unavailable``.
* Development tools expose what the workbench already supports (file tree,
  editor, terminal, search, diff, git, worktree, tests, logs) with explicit
  capability flags derived from real endpoints.
"""
from __future__ import annotations

from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MCPServer, Role, RoleVersion, SkillRecord, Task, TaskEvent, Team
from ..serializers import role_to_dict
from ..services import capability as cap
from ..services import skill_manager as skm
from ..services.prompts import ROLE_TEMPLATES
from ..utils import iso
from .deps import get_db
from .teams import role_snapshot

router = APIRouter(prefix="/api", tags=["capability"])


# ---------------------------------------------------------------------------
# Experts (roles + templates)
# ---------------------------------------------------------------------------
def _expert_from_template(tpl: dict[str, Any]) -> dict[str, Any]:
    cats = cap.categories_for_template(tpl["template_key"])
    return {
        "id": tpl["template_key"],
        "kind": "template",
        "role_id": None,
        "template_key": tpl["template_key"],
        "name": tpl["name"],
        "title": tpl["title"],
        "description": tpl.get("description", ""),
        "categories": cats,
        "category_labels": [cap.category_label(c) for c in cats],
        "allowed_tools": list(tpl.get("allowed_tools") or []),
        "permissions": dict(tpl.get("permissions") or {}),
        "reasoning_level": tpl.get("reasoning_level", "medium"),
        "budget_limit": tpl.get("budget_limit"),
        "max_concurrency": tpl.get("max_concurrency", 1),
        "source": "builtin_template",
        "builtin": True,
        "favorite": False,
        "mcp_servers": [],
        "system_prompt": tpl.get("system_prompt", ""),
        "version": 1,
    }


def _expert_from_role(role: Role, team_name: str | None = None) -> dict[str, Any]:
    perms = dict(role.permissions or {})
    declared = perms.get("category")
    if isinstance(declared, str) and declared in {c["key"] for c in cap.EXPERT_CATEGORIES}:
        cats = [declared]
    else:
        cats = cap.categories_for_template(role.template_key)
    if not cats:
        cats = ["custom"]
    return {
        "id": f"role-{role.id}",
        "kind": "custom" if not role.is_builtin else "team_role",
        "role_id": role.id,
        "team_id": role.team_id,
        "team_name": team_name,
        "template_key": role.template_key,
        "name": role.name,
        "title": role.title,
        "description": role.description,
        "categories": cats,
        "category_labels": [cap.category_label(c) for c in cats if c != "custom"] or ["自定义"],
        "allowed_tools": list(role.allowed_tools or []),
        "permissions": dict(role.permissions or {}),
        "reasoning_level": role.reasoning_level,
        "budget_limit": role.budget_limit,
        "max_concurrency": role.max_concurrency,
        "source": "role",
        "builtin": bool(role.is_builtin),
        "favorite": bool(role.favorite),
        "mcp_servers": [t[4:] for t in (role.allowed_tools or []) if isinstance(t, str) and t.startswith("mcp:")],
        "system_prompt": role.system_prompt,
        "version": role.version,
    }


class ExpertFilterResponse(BaseModel):
    pass


@router.get("/experts/categories")
async def expert_categories():
    out = []
    for c in cap.EXPERT_CATEGORIES:
        tpls = cap.templates_for_category(c["key"])
        out.append({
            **c,
            "templates": tpls,
            "has_template": bool(tpls),
            "note": cap.honesty_for_category(c["key"]) if not tpls or c["key"] in ("uiux", "writing") else "",
        })
    return {"categories": out, "tools": cap.EXPERT_TOOL_KEYS}


class FavoriteBody(BaseModel):
    favorite: bool


@router.post("/roles/{role_id}/favorite")
async def set_role_favorite(role_id: int, payload: FavoriteBody, db: AsyncSession = Depends(get_db)):
    role = await db.get(Role, role_id)
    if role is None:
        raise HTTPException(status_code=404, detail="角色不存在")
    role.favorite = bool(payload.favorite)
    await db.commit()
    await db.refresh(role)
    return {"role_id": role.id, "favorite": bool(role.favorite)}


@router.get("/experts")
async def list_experts(
    category: Optional[str] = Query(default=None),
    query: Optional[str] = Query(default=None),
    favorite: Optional[bool] = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    templates = [_expert_from_template(t) for t in ROLE_TEMPLATES]
    roles = (await db.execute(select(Role).order_by(Role.id))).scalars().all()
    teams = {t.id: t.name for t in (await db.execute(select(Team))).scalars().all()}
    team_roles = [_expert_from_role(r, teams.get(r.team_id or -1)) for r in roles]

    items = templates + team_roles
    if category:
        items = [e for e in items if category in e["categories"]]
    if favorite:
        items = [e for e in items if e.get("favorite")]
    if query:
        q = query.lower()
        items = [e for e in items if q in (e["name"] or "").lower() or q in (e["title"] or "").lower() or q in (e["description"] or "").lower()]

    return {
        "experts": items,
        "templates": len(templates),
        "custom": sum(1 for e in team_roles if not e["builtin"]),
        "team_roles": len(team_roles),
        "categories": [c["key"] for c in cap.EXPERT_CATEGORIES],
        "note": "内置模板来自可执行的角色配置；自定义专家即团队中的角色。分类无内置模板时如实标注，不虚构预置专家。",
    }


def _expert_permissions(values):
    from ..services.worktree import normalize_allowed

    perms = dict(values or {})
    if "allowed_paths" in perms:
        paths = perms["allowed_paths"]
        if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
            raise HTTPException(status_code=400, detail="工作范围必须是相对路径列表")
        try:
            perms["allowed_paths"] = normalize_allowed(paths)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    return perms


class ExpertCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    title: str = Field(default="", max_length=160)
    description: str = Field(default="", max_length=4000)
    category: str = Field(default="product", max_length=40)
    template_key: str = Field(default="custom", max_length=60)
    system_prompt: str = Field(default="", max_length=20000)
    team_id: int | None = None
    allowed_tools: list[str] | None = None
    permissions: dict[str, Any] | None = None
    reasoning_level: str = Field(default="medium", max_length=20)
    budget_limit: float | None = None
    max_concurrency: int = Field(default=1, ge=1, le=16)


class ExpertUpdateIn(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    title: Optional[str] = Field(default=None, max_length=160)
    description: Optional[str] = Field(default=None, max_length=4000)
    category: Optional[str] = Field(default=None, max_length=40)
    system_prompt: Optional[str] = Field(default=None, max_length=20000)
    allowed_tools: Optional[list[str]] = None
    permissions: Optional[dict[str, Any]] = None
    reasoning_level: Optional[str] = Field(default=None, max_length=20)
    budget_limit: Optional[float] = None
    max_concurrency: Optional[int] = Field(default=None, ge=1, le=16)
    note: Optional[str] = Field(default=None, max_length=200)


def _valid_category(cat: str) -> str:
    if cat not in {c["key"] for c in cap.EXPERT_CATEGORIES} and cat != "custom":
        raise HTTPException(status_code=400, detail=f"未知专家分类：{cat}")
    return cat


@router.post("/experts", status_code=201)
async def create_expert(payload: ExpertCreateIn, db: AsyncSession = Depends(get_db)):
    """Create a custom expert as a real Role row (needs a team)."""
    _valid_category(payload.category)
    if payload.category != "custom" and payload.category not in cap.TEMPLATE_CATEGORY_MAP.get(payload.template_key, []):
        # Keep the category honest: it is recorded in permissions.meta so the
        # expert surfaces under the chosen domain even when the template differs.
        pass
    team_id = payload.team_id
    if team_id is None:
        first = (await db.execute(select(Team).order_by(Team.id))).scalars().first()
        if first is None:
            raise HTTPException(status_code=400, detail="尚未创建团队：请先在 AI 团队中创建一个团队，再创建专家")
        team_id = first.id
    team = await db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=404, detail="团队不存在")
    perms = _expert_permissions(payload.permissions)
    perms.setdefault("category", payload.category)
    role = Role(
        team_id=team.id,
        template_key=payload.template_key if payload.template_key in {t["template_key"] for t in ROLE_TEMPLATES} else "custom",
        name=payload.name.strip(),
        title=payload.title,
        description=payload.description,
        system_prompt=payload.system_prompt or f"你是 QuotaForge 的{payload.name}。\n请围绕「{payload.title or payload.name}」给出可执行、可验证的产出。",
        reasoning_level=payload.reasoning_level,
        allowed_tools=list(payload.allowed_tools or []),
        permissions=perms,
        budget_limit=payload.budget_limit,
        max_concurrency=payload.max_concurrency,
        is_builtin=False,
        version=1,
    )
    db.add(role)
    await db.flush()
    db.add(RoleVersion(role_id=role.id, version=1, snapshot=role_snapshot(role), note="创建自定义专家"))
    await db.commit()
    await db.refresh(role)
    return _expert_from_role(role, team.name)


@router.patch("/experts/{expert_id}")
async def update_expert(expert_id: str, payload: ExpertUpdateIn, db: AsyncSession = Depends(get_db)):
    if not expert_id.startswith("role-"):
        raise HTTPException(status_code=400, detail="内置模板通过 AI 团队创建角色后修改；模板本身不可直接编辑")
    role = await db.get(Role, int(expert_id.split("-", 1)[1]))
    if role is None:
        raise HTTPException(status_code=404, detail="专家不存在")
    if payload.category is not None:
        _valid_category(payload.category)
        perms = dict(role.permissions or {})
        perms["category"] = payload.category
        role.permissions = perms
    for field in ("name", "title", "description", "system_prompt", "reasoning_level", "budget_limit", "max_concurrency"):
        val = getattr(payload, field)
        if val is not None:
            setattr(role, field, val.strip() if isinstance(val, str) and field == "name" else val)
    if payload.allowed_tools is not None:
        role.allowed_tools = list(payload.allowed_tools)
    if payload.permissions is not None:
        perms = dict(role.permissions or {})
        perms.update(_expert_permissions(payload.permissions))
        role.permissions = perms
    role.version = (role.version or 1) + 1
    db.add(RoleVersion(role_id=role.id, version=role.version, snapshot=role_snapshot(role),
                       note=(payload.note or "更新专家配置").strip() or "更新专家配置"))
    await db.commit()
    await db.refresh(role)
    return _expert_from_role(role)


@router.post("/experts/{expert_id}/duplicate", status_code=201)
async def duplicate_expert(expert_id: str, db: AsyncSession = Depends(get_db)):
    """Copy a template or role into a custom expert (real role copy)."""
    if expert_id.startswith("role-"):
        src = await db.get(Role, int(expert_id.split("-", 1)[1]))
        if src is None:
            raise HTTPException(status_code=404, detail="专家不存在")
    else:
        src = None
        tpl = next((t for t in ROLE_TEMPLATES if t["template_key"] == expert_id), None)
        if tpl is None:
            raise HTTPException(status_code=404, detail="模板不存在")
    if src is not None:
        team = await db.get(Team, src.team_id) if src.team_id else None
        if team is None:
            team = (await db.execute(select(Team).order_by(Team.id))).scalars().first()
        if team is None:
            raise HTTPException(status_code=400, detail="尚未创建团队，无法复制专家")
        role = Role(
            team_id=team.id, template_key=src.template_key, name=f"{src.name}（副本）",
            title=src.title, description=src.description, system_prompt=src.system_prompt,
            provider_id=src.provider_id, account_id=src.account_id, model_id=src.model_id,
            reasoning_level=src.reasoning_level, allowed_tools=list(src.allowed_tools or []),
            permissions=dict(src.permissions or {}), budget_limit=src.budget_limit,
            max_concurrency=src.max_concurrency, is_builtin=False, version=1,
        )
    else:
        team = (await db.execute(select(Team).order_by(Team.id))).scalars().first()
        if team is None:
            raise HTTPException(status_code=400, detail="尚未创建团队，无法复制专家")
        tpl = next(t for t in ROLE_TEMPLATES if t["template_key"] == expert_id)
        role = Role(
            team_id=team.id, template_key=tpl["template_key"], name=f"{tpl['name']}（副本）",
            title=tpl["title"], description=tpl["description"], system_prompt=tpl["system_prompt"],
            reasoning_level=tpl.get("reasoning_level", "medium"),
            allowed_tools=list(tpl.get("allowed_tools") or []),
            permissions=dict(tpl.get("permissions") or {}), budget_limit=tpl.get("budget_limit"),
            max_concurrency=tpl.get("max_concurrency", 1), is_builtin=False, version=1,
        )
    db.add(role)
    await db.flush()
    db.add(RoleVersion(role_id=role.id, version=1, snapshot=role_snapshot(role),
                       note=f"复制自专家 {expert_id}"))
    await db.commit()
    await db.refresh(role)
    return _expert_from_role(role, team.name)


@router.delete("/experts/{expert_id}")
async def delete_expert(expert_id: str, db: AsyncSession = Depends(get_db)):
    if not expert_id.startswith("role-"):
        raise HTTPException(status_code=400, detail="内置模板不可删除")
    role = await db.get(Role, int(expert_id.split("-", 1)[1]))
    if role is None:
        raise HTTPException(status_code=404, detail="专家不存在")
    if role.is_builtin:
        raise HTTPException(status_code=400, detail="内置角色不可删除，请使用禁用或复制为自定义专家")
    await db.delete(role)
    await db.commit()
    return {"deleted": True, "expert_id": expert_id}


@router.get("/experts/{expert_id}/versions")
async def expert_versions(expert_id: str, db: AsyncSession = Depends(get_db)):
    if not expert_id.startswith("role-"):
        return {"versions": [], "note": "内置模板没有版本历史；复制为自定义专家后可比较修改版本。"}
    role = await db.get(Role, int(expert_id.split("-", 1)[1]))
    if role is None:
        raise HTTPException(status_code=404, detail="专家不存在")
    rows = (await db.execute(
        select(RoleVersion).where(RoleVersion.role_id == role.id).order_by(RoleVersion.version.desc())
    )).scalars().all()
    return {
        "role_id": role.id,
        "current_version": role.version,
        "versions": [
            {"id": v.id, "version": v.version, "note": v.note, "created_at": iso(v.created_at),
             "snapshot": v.snapshot}
            for v in rows
        ],
    }


# ---------------------------------------------------------------------------
# Skills
# ---------------------------------------------------------------------------
class SkillInstallIn(BaseModel):
    source_dir: Optional[str] = Field(default=None, max_length=500)
    url: Optional[str] = Field(default=None, max_length=500)
    ref: Optional[str] = Field(default=None, max_length=120)
    key: Optional[str] = Field(default=None, max_length=64)
    name: Optional[str] = Field(default=None, max_length=160)
    category: Optional[str] = Field(default=None, max_length=40)
    license: Optional[str] = Field(default=None, max_length=80)
    dependencies: Optional[list[str]] = None
    permissions: Optional[list[str]] = None
    note: Optional[str] = Field(default=None, max_length=2000)


class SkillFileWriteIn(BaseModel):
    path: str = Field(default="SKILL.md", max_length=240)
    content: str = Field(max_length=1_500_000)
    expected_sha256: Optional[str] = Field(default=None, max_length=80)


class SkillRollbackIn(BaseModel):
    to_version: int = Field(ge=1)


class SkillScopeIn(BaseModel):
    expert_ids: list[int] = Field(default_factory=list)
    project_ids: list[int] = Field(default_factory=list)


class ExpertSkillsIn(BaseModel):
    skills: list[str] = Field(default_factory=list)


async def _skill_view_or_404(skill_key: str, db: AsyncSession) -> dict[str, Any]:
    """Merged static + managed skill view; 404 when neither source knows the key."""
    managed = {r.key: r for r in (await db.execute(select(SkillRecord))).scalars().all()}
    for s in cap.SKILLS_REGISTRY:
        if s["key"] == skill_key:
            view = cap.skill_view(s)
            view.setdefault("managed", False)
            view["writable"] = False
            return view
    if skill_key in managed:
        return skm._record_dict(managed[skill_key])
    raise HTTPException(status_code=404, detail="技能不存在")


@router.get("/skills")
async def list_skills(
    category: Optional[str] = Query(default=None),
    query: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    items: list[dict[str, Any]] = []
    for s in cap.SKILLS_REGISTRY:
        view = cap.skill_view(s)
        view["managed"] = False
        view["writable"] = False
        items.append(view)
    items.extend(await skm.list_managed(db))
    if category:
        items = [s for s in items if s["category"] == category]
    if query:
        q = query.lower()
        items = [
            s
            for s in items
            if q in s["name"].lower()
            or q in s["summary"].lower()
            or q in s["key"].lower()
            or any(q in str(sc).lower() for sc in s.get("scenarios") or [])
        ]
    return {
        "skills": items,
        "categories": cap.SKILL_CATEGORIES,
        "capabilities": cap.SKILLS_CAPABILITIES,
        "total": len(items),
        "note": "技能清单与 SKILL.md 原文只读可用（本机真实探测）；托管技能支持安装 / 导入 / 导出 / 更新 / 回滚 / 卸载与写入 SKILL.md（带版本快照）；仓库 / 用户目录技能保持只读。",
    }


@router.get("/skills/{skill_key}")
async def get_skill(skill_key: str, db: AsyncSession = Depends(get_db)):
    return {"skill": await _skill_view_or_404(skill_key, db), "capabilities": cap.SKILLS_CAPABILITIES}


@router.get("/skills/{skill_key}/file")
async def read_skill_md(skill_key: str, path: str = Query(default="SKILL.md", max_length=240)):
    """Read one text file inside a real local skill directory (read-only, path-jailed)."""
    rows = [s for s in cap.SKILLS_REGISTRY if s["key"] == skill_key]
    if not rows and cap.managed_skill_dir(skill_key) is None:
        raise HTTPException(status_code=404, detail="技能不存在或本机未安装")
    try:
        data = cap.read_skill_file(skill_key, path)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"技能目录中不存在文件：{path}") from None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if data is None:
        raise HTTPException(status_code=404, detail="本机未检测到该技能的本地目录（未安装），无法读取 SKILL.md 原文")
    return data


@router.get("/skills/{skill_key}/attachments")
async def skill_attachments(skill_key: str):
    """List files in a real local skill directory (metadata only, no contents)."""
    if cap.resolve_skill_dir(skill_key) is None and not any(s["key"] == skill_key for s in cap.SKILLS_REGISTRY):
        raise HTTPException(status_code=404, detail="技能不存在")
    files = cap.list_skill_files(skill_key)
    if files is None:
        raise HTTPException(status_code=404, detail="本机未检测到该技能的本地目录（未安装），无附件可列出")
    return {"skill_key": skill_key, "files": files, "total": len(files),
            "note": "仅列出技能目录内的真实文件元数据；不执行、不加载脚本。"}


@router.get("/skills/{skill_key}/versions")
async def skill_versions(skill_key: str, db: AsyncSession = Depends(get_db)):
    return await skm.list_versions(db, skill_key)


@router.get("/skills/{skill_key}/diff")
async def skill_diff(
    skill_key: str,
    from_version: int = Query(ge=1),
    to_version: int = Query(ge=1),
    db: AsyncSession = Depends(get_db),
):
    return await skm.diff_versions(db, skill_key, from_version, to_version)


@router.put("/skills/{skill_key}/file")
async def write_skill_file(skill_key: str, payload: SkillFileWriteIn, db: AsyncSession = Depends(get_db)):
    """Write a text file inside a managed skill (sha256 conflict check + version snapshot)."""
    return await skm.write_file(db, skill_key, payload.path, payload.content, payload.expected_sha256)


@router.post("/skills/install", status_code=201)
async def install_skill(payload: SkillInstallIn, db: AsyncSession = Depends(get_db)):
    """Install a skill from a local directory (``source_dir``) or a Git repository (``url``)."""
    kwargs = dict(
        key=payload.key,
        name=payload.name,
        category=payload.category,
        license=payload.license,
        dependencies=payload.dependencies,
        permissions=payload.permissions,
        note=payload.note or "",
    )
    if payload.source_dir:
        return await skm.install_from_dir(db, payload.source_dir, source="local_dir", source_ref=payload.source_dir, **kwargs)
    if payload.url:
        return await skm.install_from_git(db, payload.url, payload.ref, **kwargs)
    raise HTTPException(status_code=400, detail="需要 source_dir（本机技能目录）或 url（Git 仓库地址）二选一")


@router.post("/skills/import", status_code=201)
async def import_skill(
    request: Request,
    key: Optional[str] = Query(default=None),
    name: Optional[str] = Query(default=None),
    note: str = Query(default="导入 zip 技能包", max_length=240),
    db: AsyncSession = Depends(get_db),
):
    """Import a zip archive (raw request body) as a managed skill."""
    data = await request.body()
    return await skm.install_from_zip(db, data, key=key, name=name, note=note)


@router.get("/skills/{skill_key}/export")
async def export_skill(skill_key: str):
    data, filename = skm.export_zip(skill_key)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/skills/{skill_key}/update")
async def update_skill(
    skill_key: str,
    request: Request,
    note: str = Query(default="上传新版本", max_length=240),
    db: AsyncSession = Depends(get_db),
):
    """Update a managed skill from a zip archive (raw request body); the old version is snapshotted."""
    data = await request.body()
    if not data:
        raise HTTPException(status_code=400, detail="请求体为空：请上传 zip 压缩包")
    return await skm.update_from_zip(db, skill_key, data, note=note)


@router.post("/skills/{skill_key}/rollback")
async def rollback_skill(skill_key: str, payload: SkillRollbackIn, db: AsyncSession = Depends(get_db)):
    return await skm.rollback(db, skill_key, payload.to_version)


@router.delete("/skills/{skill_key}")
async def uninstall_skill(skill_key: str, db: AsyncSession = Depends(get_db)):
    return await skm.uninstall(db, skill_key)


@router.get("/skills/{skill_key}/scope")
async def get_skill_scope(skill_key: str, db: AsyncSession = Depends(get_db)):
    return await skm.get_scope(db, skill_key)


@router.put("/skills/{skill_key}/scope")
async def set_skill_scope(skill_key: str, payload: SkillScopeIn, db: AsyncSession = Depends(get_db)):
    return await skm.set_scope(db, skill_key, payload.expert_ids, payload.project_ids)


@router.put("/experts/{expert_id}/skills")
async def set_expert_skills(expert_id: str, payload: ExpertSkillsIn, db: AsyncSession = Depends(get_db)):
    """Bind skills to a custom expert by replacing the ``skill:*`` entries in ``allowed_tools``."""
    return await skm.bind_expert_skills(db, expert_id, payload.skills)


# ---------------------------------------------------------------------------
# Development tools: real capability matrix
# ---------------------------------------------------------------------------
@router.get("/devtools")
async def devtools(db: AsyncSession = Depends(get_db)):
    """What the workbench actually supports today, with honest capability flags."""
    mcp_connected = sum(
        1 for m in (await db.execute(select(MCPServer))).scalars().all()
        if m.enabled and m.status == "connected"
    )
    recent_events = (await db.execute(
        select(TaskEvent).order_by(TaskEvent.id.desc()).limit(20)
    )).scalars().all()
    return {
        "tools": [
            {"key": "file_tree", "label": "文件树", "state": "available", "endpoint": "/api/projects/{id}/artifacts"},
            {"key": "editor", "label": "代码编辑", "state": "available", "note": "Monaco 只读/受控写入"},
            {"key": "terminal", "label": "终端", "state": "available", "endpoint": "/api/ws/terminal"},
            {"key": "search", "label": "搜索", "state": "available", "note": "项目可见成果文件搜索"},
            {"key": "diff", "label": "Diff", "state": "available", "endpoint": "/api/projects/{id}/git/diff"},
            {"key": "git", "label": "Git", "state": "guarded", "note": "读写：stage / commit / push / PR 需显式确认并写入审计日志", "endpoint": "/api/projects/{id}/git/status"},
            {"key": "worktree", "label": "Worktree", "state": "available", "note": "任务隔离工作区"},
            {"key": "build", "label": "编译", "state": "guarded", "note": "通过守卫白名单命令执行"},
            {"key": "debug", "label": "调试", "state": "available", "note": "Python pdb 调试会话（start / command / stop）", "endpoint": "/api/projects/{id}/debug/start"},
            {"key": "tests", "label": "测试", "state": "available", "endpoint": "/api/projects/{id}/commands/run"},
            {"key": "logs", "label": "日志", "state": "available", "endpoint": "/api/tasks/{id}/events"},
        ],
        "mcp": {"connected": mcp_connected, "note": "按任务加载 Skills/MCP 的真实来源为角色 allowed_tools 与 MCP 服务器绑定。"},
        "recent_tool_events": [
            {"id": e.id, "task_id": e.task_id, "type": e.type, "message": e.message[:240]}
            for e in recent_events
        ],
    }
