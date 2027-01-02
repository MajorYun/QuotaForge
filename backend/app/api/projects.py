"""Project, plan, task-planning and artifact endpoints."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..command_guard import CommandRejected, parse_command
from ..events import bus
from ..services import git_ops
from ..services import github_import
from ..models import (
    Account,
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
from ..schemas import GitHubImportIn, PlanGenerate, ProjectCreate, ProjectUpdate, TaskCreate, TaskUpdate
from ..serializers import artifact_to_dict, plan_to_dict, project_to_dict, task_to_dict
from ..services import planner as planner_service
from ..services.worktree import (
    artifact_kind,
    normalize_allowed,
    normalize_rel,
    safe_join,
)
from ..utils import clip, iso, utcnow
from .deps import get_db, get_engine

router = APIRouter(prefix="/api", tags=["projects"])
_task_index = object()

EDITABLE_TASK_STATUSES = {"draft", "pending", "rework", "paused", "quota_exceeded", "blocked", "failed"}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
async def task_payload(db: AsyncSession, task: Task) -> dict:
    role = await db.get(Role, task.role_id) if task.role_id else None
    account = await db.get(Account, task.assigned_account_id) if task.assigned_account_id else None
    model = await db.get(ModelRecord, task.assigned_model_id) if task.assigned_model_id else None
    project = await db.get(Project, task.project_id)
    return task_to_dict(task, role=role, project=project, account=account, model=model)


async def plan_payload(db: AsyncSession, plan: Plan) -> dict:
    project = await db.get(Project, plan.project_id)
    tasks = (await db.execute(select(Task).where(Task.plan_id == plan.id)
                              .order_by(Task.order_index, Task.id))).scalars().all()
    return plan_to_dict(plan, [await task_payload(db, t) for t in tasks], project=project)


def _validate_commands(commands: list[str]) -> list[str]:
    out = []
    for cmd in commands or []:
        try:
            parse_command(str(cmd))
        except CommandRejected as exc:
            raise HTTPException(status_code=400, detail=f"验证命令被拒绝：{exc}") from exc
        out.append(str(cmd).strip())
    return out


def _normalize_execution_plan(raw) -> dict:
    """Validate explicit per-task execution overrides (tier/effort/timeout/etc.)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise HTTPException(status_code=400, detail="execution_plan 必须是对象")
    allowed = {"tier", "effort", "timeoutSeconds", "extensionSeconds", "taskType", "risk", "callUpperBound"}
    unknown = set(raw) - allowed
    if unknown:
        raise HTTPException(status_code=400, detail=f"execution_plan 包含未知字段：{', '.join(sorted(unknown))}")
    out: dict = {}
    for key, value in raw.items():
        if value is None:
            out[key] = None
    if "tier" in raw and raw["tier"] is not None:
        tier = str(raw["tier"]).upper()
        if tier not in ("S", "M", "L"):
            raise HTTPException(status_code=400, detail="execution_plan.tier 仅支持 S/M/L")
        out["tier"] = tier
    if "effort" in raw and raw["effort"] is not None:
        from ..services.effort import normalize_effort

        effort_value = normalize_effort(raw["effort"])
        if effort_value is None:
            raise HTTPException(status_code=400, detail="execution_plan.effort 仅支持 minimal/low/medium/high/xhigh/max")
        out["effort"] = effort_value
    for key in ("timeoutSeconds", "extensionSeconds"):
        if key in raw and raw[key] is not None:
            value = raw[key]
            if isinstance(value, bool) or not isinstance(value, int) or not (0 < value <= 3600):
                raise HTTPException(status_code=400, detail=f"execution_plan.{key} 必须是 1..3600 的整数秒")
            out[key] = value
    if "taskType" in raw and raw["taskType"] is not None:
        task_type = str(raw["taskType"])
        if task_type not in ("writing", "docs_style", "analysis", "development", "governance"):
            raise HTTPException(status_code=400, detail="execution_plan.taskType 非法")
        out["taskType"] = task_type
    if "risk" in raw and raw["risk"] is not None:
        risk = str(raw["risk"]).lower()
        if risk not in ("low", "medium", "high", "critical"):
            raise HTTPException(status_code=400, detail="execution_plan.risk 非法")
        out["risk"] = risk
    if "callUpperBound" in raw and raw["callUpperBound"] is not None:
        bound = raw["callUpperBound"]
        if isinstance(bound, bool):
            raise HTTPException(status_code=400, detail="execution_plan.callUpperBound 非法")
        if isinstance(bound, (int, float)):
            if not (0 < bound <= 10_000_000):
                raise HTTPException(status_code=400, detail="execution_plan.callUpperBound 超出范围")
            out["callUpperBound"] = {"credits": float(bound)}
        elif isinstance(bound, dict):
            clean: dict[str, float] = {}
            for unit, value in bound.items():
                if (unit not in ("credits", "tokens", "usd") or isinstance(value, bool)
                        or not isinstance(value, (int, float)) or not (0 < value <= 10_000_000)):
                    raise HTTPException(status_code=400, detail="execution_plan.callUpperBound 仅支持 credits/tokens/usd 正数")
                clean[unit] = float(value)
            out["callUpperBound"] = clean
        else:
            raise HTTPException(status_code=400, detail="execution_plan.callUpperBound 必须是数字或按单位的上限对象")
    return out


def _normalize_task_fields(payload: dict) -> dict:
    fields = dict(payload)
    if "execution_plan" in fields:
        fields["execution_plan"] = _normalize_execution_plan(fields["execution_plan"])
    if "allowed_paths" in fields and fields["allowed_paths"] is not None:
        try:
            fields["allowed_paths"] = normalize_allowed(fields["allowed_paths"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "deliverables" in fields and fields["deliverables"] is not None:
        try:
            fields["deliverables"] = [normalize_rel(d) for d in fields["deliverables"] if str(d).strip()]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if "verify_commands" in fields and fields["verify_commands"] is not None:
        fields["verify_commands"] = _validate_commands(fields["verify_commands"])
    if "acceptance_criteria" in fields and fields["acceptance_criteria"] is not None:
        fields["acceptance_criteria"] = [str(c).strip() for c in fields["acceptance_criteria"] if str(c).strip()]
    return fields


def _resolve_project_path(raw: str, source: str) -> Path:
    from ..config import get_settings

    settings = get_settings()
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = settings.workspace_dir / raw
    try:
        p = p.resolve()
    except OSError as exc:
        raise HTTPException(status_code=400, detail=f"无效的项目路径：{exc}") from exc
    data_dir = settings.data_dir.resolve()
    if p == data_dir or data_dir in p.parents:
        raise HTTPException(status_code=400, detail="项目路径不能位于 QuotaForge 数据目录内")
    if p == Path(p.anchor):
        raise HTTPException(status_code=400, detail="项目路径不能是磁盘根目录")
    if source == "new":
        if p.exists() and not p.is_dir():
            raise HTTPException(status_code=400, detail="项目路径不是目录")
        if p.exists() and any(p.iterdir()):
            raise HTTPException(status_code=400, detail="新建项目需要空目录；该目录非空。导入已有仓库请选择「导入本地 Git 仓库」")
    else:
        if not p.is_dir():
            raise HTTPException(status_code=400, detail="导入路径不存在")
    return p


async def _project_counts(db: AsyncSession, project_id: int) -> dict:
    rows = (await db.execute(select(Task.status, func.count(Task.id)).where(Task.project_id == project_id)
                             .group_by(Task.status))).all()
    by_status = {row[0]: int(row[1]) for row in rows}
    artifacts = await db.scalar(select(func.count(Artifact.id)).where(Artifact.project_id == project_id))
    return {"tasks_total": sum(by_status.values()), "tasks_by_status": by_status,
            "artifacts": int(artifacts or 0)}


async def _project_payload(db: AsyncSession, project: Project) -> dict:
    team = await db.get(Team, project.team_id) if project.team_id else None
    return project_to_dict(project, team_name=team.name if team else None,
                           counts=await _project_counts(db, project.id))


def _roles_by_key(roles: list[Role]) -> dict[str, Role]:
    out: dict[str, Role] = {}
    for r in roles:
        out.setdefault(r.template_key, r)
    return out


async def _create_tasks_from_specs(db: AsyncSession, plan: Plan, project: Project, roles: list[Role],
                                   specs: list[dict], initial_status: str) -> list[Task]:
    by_key = _roles_by_key(roles)
    created: list[Task] = []
    for idx, spec in enumerate(specs):
        role_key = spec.get("role_key") or "custom"
        role = by_key.get(role_key)
        fields = _normalize_task_fields({
            "allowed_paths": spec.get("allowed_paths") or [],
            "deliverables": spec.get("deliverables") or [],
            "verify_commands": spec.get("verify_commands") or [],
            "acceptance_criteria": spec.get("acceptance_criteria") or [],
        })
        task = Task(
            project_id=project.id, team_id=plan.team_id, plan_id=plan.id,
            title=clip(str(spec.get("title") or f"任务 {idx + 1}"), 240),
            description=str(spec.get("description") or ""),
            goal=str(spec.get("goal") or spec.get("title") or ""),
            acceptance_criteria=fields["acceptance_criteria"],
            role_id=role.id if role else None,
            role_hint=role_key,
            depends_on=[],
            allowed_paths=fields["allowed_paths"],
            deliverables=fields["deliverables"],
            verify_commands=fields["verify_commands"],
            budget_limit=spec.get("budget_limit"),
            max_retries=int(spec.get("max_retries") if spec.get("max_retries") is not None else 1),
            status=initial_status, status_detail="等待计划确认" if initial_status == "draft" else "等待调度",
            priority=int(spec.get("priority") or 0), order_index=idx,
        )
        db.add(task)
        created.append(task)
    await db.flush()
    key_to_id = {spec.get("key") or f"t{i}": task.id for i, (spec, task) in enumerate(zip(specs, created))}
    for i, (spec, task) in enumerate(zip(specs, created)):
        deps: list[int] = []
        if spec.get("depends_on_keys"):
            for k in spec["depends_on_keys"]:
                if k in key_to_id:
                    deps.append(key_to_id[k])
        elif spec.get("depends_on"):
            for d in spec["depends_on"]:
                if isinstance(d, int) and 0 <= d < len(created):
                    deps.append(created[d].id)
        deps = [d for d in dict.fromkeys(deps) if d != task.id]
        task.depends_on = deps
    await db.flush()
    return created


# ---------------------------------------------------------------------------
# projects
# ---------------------------------------------------------------------------
@router.get("/projects")
async def list_projects(db: AsyncSession = Depends(get_db)):
    projects = (await db.execute(select(Project).order_by(Project.id.desc()))).scalars().all()
    return {"projects": [await _project_payload(db, p) for p in projects]}


@router.post("/projects", status_code=201)
async def create_project(payload: ProjectCreate, db: AsyncSession = Depends(get_db)):
    path = _resolve_project_path(payload.path, payload.source)
    if payload.team_id is not None:
        team = await db.get(Team, payload.team_id)
        if team is None:
            raise HTTPException(status_code=400, detail="所选团队不存在")
        if team.archived_at is not None:
            raise HTTPException(status_code=409, detail="所选团队已归档")
    existing = await db.scalar(select(Project).where(Project.path == str(path)))
    if existing is not None:
        raise HTTPException(status_code=409, detail="该项目路径已被其他项目使用")
    code_dir = (payload.code_dir or "src").strip().strip("/") or "src"
    art_dir = (payload.art_dir or "assets").strip().strip("/") or "assets"
    for d in (code_dir, art_dir):
        try:
            normalize_rel(d)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"目录配置无效：{exc}") from exc
    if code_dir == art_dir:
        raise HTTPException(status_code=400, detail="代码目录与美术资源目录不能相同")
    try:
        if payload.source == "new":
            info = await git_ops.init_repo(path, payload.base_branch or "main")
            base_branch, base_commit = info["branch"], info["commit"]
        else:
            if not await git_ops.is_git_repo(path):
                raise HTTPException(status_code=400, detail="目标目录不是 Git 仓库，无法导入")
            info = await git_ops.inspect_repo(path)
            base_branch = payload.base_branch or info["branch"]
            if base_branch == "HEAD" or not base_branch:
                raise HTTPException(status_code=400, detail="无法确定基准分支")
            if not await git_ops.branch_exists(path, base_branch):
                raise HTTPException(status_code=400, detail=f"基准分支不存在：{base_branch}")
            base_commit = payload.base_commit or await git_ops.rev_parse(path, base_branch)
            await git_ops.rev_parse(path, base_commit)
    except git_ops.GitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    project = Project(
        name=payload.name.strip(), path=str(path), description=payload.description or "",
        base_branch=base_branch, base_commit=base_commit, team_id=payload.team_id,
        source=payload.source, code_dir=code_dir, art_dir=art_dir,
        test_command=payload.test_command or None, status="active",
    )
    db.add(project)
    await db.commit()
    bus.publish("project_update", {"project_id": project.id})
    return await _project_payload(db, project)


@router.post("/projects/import/github", status_code=201)
async def import_github_project(payload: GitHubImportIn, response: Response, db: AsyncSession = Depends(get_db)):
    try:
        result = await github_import.import_repository(
            db,
            repository_id=payload.repositoryId,
            ref=payload.ref,
            path=payload.path,
            idempotency_key=payload.idempotencyKey,
            name=payload.name,
            description=payload.description,
            team_id=payload.teamId,
            code_dir=payload.codeDir,
            art_dir=payload.artDir,
        )
    except github_import.GitHubError as exc:
        try:
            github_import.record_failure(db, "github.import", f"{exc.code}: {exc.message}")
            await db.commit()
        except Exception:
            await db.rollback()
        raise HTTPException(status_code=exc.status, detail=exc.as_dict()) from None
    if result.get("idempotent"):
        response.status_code = 200
    return result


@router.get("/projects/{project_id}")
async def get_project(project_id: int, db: AsyncSession = Depends(get_db)):
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    data = await _project_payload(db, project)
    git_info: dict[str, Any] = {}
    worktrees: list[dict] = []
    branches: list[str] = []
    try:
        git_info = await git_ops.inspect_repo(project.path)
        worktrees = await git_ops.list_worktrees(project.path)
        branches = await git_ops.list_branches(project.path)
    except git_ops.GitError as exc:
        git_info = {"error": str(exc)}
    data["git"] = git_info
    data["worktrees"] = worktrees
    data["branches"] = branches
    return data


@router.patch("/projects/{project_id}")
async def update_project(project_id: int, payload: ProjectUpdate, db: AsyncSession = Depends(get_db)):
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    fields = payload.model_dump(exclude_unset=True)
    if "team_id" in fields and fields["team_id"] != project.team_id:
        active = await db.scalar(select(Task.id).where(
            Task.project_id == project.id,
            Task.status.in_(["pending", "running", "auditing", "awaiting_approval", "rework", "paused",
                             "quota_exceeded", "blocked"])).limit(1))
        if active:
            raise HTTPException(status_code=409, detail="项目仍有在途任务，请先等待完成或安全停止后再迁移/解绑团队")
        if fields["team_id"] is not None:
            team = await db.get(Team, fields["team_id"])
            if team is None:
                raise HTTPException(status_code=400, detail="目标团队不存在")
            if team.archived_at is not None:
                raise HTTPException(status_code=409, detail="目标团队已归档，无法绑定")
    if fields.get("base_branch") and fields["base_branch"] != project.base_branch:
        if not await git_ops.branch_exists(project.path, fields["base_branch"]):
            raise HTTPException(status_code=400, detail=f"分支不存在：{fields['base_branch']}")
        project.base_branch = fields["base_branch"]
        project.base_commit = await git_ops.rev_parse(project.path, project.base_branch)
    for key in ("name", "description", "team_id", "code_dir", "art_dir", "test_command", "status"):
        if key in fields:
            setattr(project, key, fields[key])
    await db.commit()
    bus.publish("project_update", {"project_id": project.id})
    return await _project_payload(db, project)


@router.delete("/projects/{project_id}")
async def delete_project(project_id: int, db: AsyncSession = Depends(get_db)):
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    active = await db.scalar(select(func.count(Task.id)).where(
        Task.project_id == project_id, Task.status.in_(["running", "auditing", "pending", "rework", "awaiting_approval"])))
    if active:
        raise HTTPException(status_code=409, detail="项目仍有未结束的任务，请先取消或完成")
    await db.delete(project)
    await db.commit()
    bus.publish("project_update", {"project_id": project_id, "deleted": True})
    return {"ok": True, "note": "仅移除了 QuotaForge 中的项目记录，本地文件未被删除"}


@router.get("/projects/{project_id}/tasks")
async def project_tasks(project_id: int, status: str | None = Query(default=None), db: AsyncSession = Depends(get_db)):
    if await db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    q = select(Task).where(Task.project_id == project_id)
    if status:
        q = q.where(Task.status.in_(status.split(",")))
    tasks = (await db.execute(q.order_by(Task.order_index, Task.id))).scalars().all()
    return {"tasks": [await task_payload(db, t) for t in tasks]}


@router.get("/projects/{project_id}/plans")
async def project_plans(project_id: int, db: AsyncSession = Depends(get_db)):
    if await db.get(Project, project_id) is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    plans = (await db.execute(select(Plan).where(Plan.project_id == project_id)
                              .order_by(Plan.id.desc()))).scalars().all()
    return {"plans": [await plan_payload(db, p) for p in plans]}


@router.post("/projects/{project_id}/plans", status_code=201)
async def generate_plan(project_id: int, payload: PlanGenerate, db: AsyncSession = Depends(get_db)):
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    team_id = payload.team_id or project.team_id
    if team_id is None:
        raise HTTPException(status_code=400, detail="项目尚未关联团队，请先在项目设置中选择团队或请求中指定 team_id")
    team = await db.get(Team, team_id)
    if team is None:
        raise HTTPException(status_code=400, detail="所选团队不存在")
    if team.archived_at is not None:
        raise HTTPException(status_code=409, detail="团队已归档")
    roles = list((await db.execute(select(Role).where(Role.team_id == team.id))).scalars().all())
    if not roles:
        raise HTTPException(status_code=400, detail="团队没有任何角色，请先配置团队角色")
    requirement = payload.requirement.strip()
    by_key = _roles_by_key(roles)
    specs: list[dict] | None = None
    planner_name = "rule_based"
    summary = ""
    warnings: list[str] = []

    architect = by_key.get("architect")
    if architect is not None and architect.provider_id and architect.account_id and architect.model_id:
        provider = await db.get(Provider, architect.provider_id)
        account = await db.get(Account, architect.account_id)
        model = await db.get(ModelRecord, architect.model_id)
        plan_model_ok = (provider is not None and provider.enabled and provider.kind == "openai_compatible"
                         and account is not None and account.provider_id == provider.id
                         and account.status in ("active", "unknown")
                         and model is not None and model.provider_id == provider.id and model.available)
        if plan_model_ok:
            from ..services.budget import applicable_policies
            caps = await applicable_policies(db, {"project": project.id, "account": account.id,
                                                   "role": architect.id, "model": model.id, "global": ""})
            if any(cap.cap is not None or cap.frozen for cap in caps):
                plan_model_ok = False
                warnings.append("存在适用硬预算，规划入口尚无可靠请求上界；采用离线规则规划，不发起付费调用")
        if plan_model_ok:
            from ..providers.base import TaskRequest
            from ..providers.registry import build_adapter

            adapter = build_adapter(provider, account)
            req = TaskRequest(
                run_id=0, task_id=0, project_id=project.id, mode="plan",
                title="生成任务计划", description=planner_service.llm_plan_prompt(requirement, project),
                system_prompt=architect.system_prompt, reasoning_level=architect.reasoning_level,
                model_key=model.model_key, role_name=architect.name, role_title=architect.title,
                template_key="architect", worktree_path="", project_path=project.path,
                deliverables=[], acceptance_criteria=[],
            )
            text_parts: list[str] = []
            usage_events: list[dict] = []
            error_msg: str | None = None
            try:
                async for ev in adapter.start_task(req):
                    if ev.type == "result":
                        text_parts.append(str(ev.data.get("text") or ev.message or ""))
                    elif ev.type == "usage":
                        usage_events.append(dict(ev.data or {}))
                    elif ev.type == "error":
                        error_msg = str(ev.message or ev.data.get("code") or "规划调用失败")
            except Exception as exc:  # noqa: BLE001
                error_msg = str(exc)
            for u in usage_events:
                db.add(UsageRecord(
                    project_id=project.id, role_id=architect.id, provider_id=provider.id,
                    account_id=account.id, model_id=model.id,
                    tokens_in=int(u.get("tokens_in") or 0), tokens_out=int(u.get("tokens_out") or 0),
                    credits=float(u.get("credits") or 0.0),
                    cost_usd=(float(u["cost_usd"]) if u.get("cost_usd") is not None else None),
                    unit=str(u.get("unit") or "usd"), source=str(u.get("source") or "provider_reported"),
                    is_estimated=bool(u.get("is_estimated", False) or u.get("cost_usd") is not None),
                    note="架构师规划用量；费用如有为配置单价估算，不是服务商账单",
                ))
            if error_msg:
                warnings.append(f"LLM 规划失败，已回退规则规划：{error_msg[:200]}")
            elif not text_parts:
                warnings.append("LLM 规划未返回内容，已回退规则规划")
            else:
                try:
                    parsed = planner_service.validate_llm_plan(text_parts[-1], project)
                    missing_roles = sorted({s["role_key"] for s in parsed["tasks"] if s["role_key"] not in by_key})
                    if missing_roles:
                        raise ValueError(f"团队缺少角色：{', '.join(missing_roles)}")
                    for s in parsed["tasks"]:
                        if not s["allowed_paths"]:
                            raise ValueError(f"任务「{s['title']}」缺少 allowed_paths")
                    specs = parsed["tasks"]
                    planner_name = "llm"
                    summary = parsed["summary"] or f"由技术总监模型 {model.model_key} 生成 {len(specs)} 个任务"
                except Exception as exc:  # noqa: BLE001
                    warnings.append(f"LLM 规划结果无效，已回退规则规划：{exc}")

    if specs is None:
        rule = planner_service.build_rule_plan(requirement, project, roles)
        specs = rule["tasks"]
        summary = rule["summary"]
        warnings = warnings + list(rule.get("warnings") or [])
        planner_name = planner_name if planner_name == "llm" else "rule_based"

    plan = Plan(project_id=project.id, team_id=team.id, requirement=requirement, summary=summary,
                status="draft", planner=planner_name, raw={"warnings": warnings})
    db.add(plan)
    await db.flush()
    await _create_tasks_from_specs(db, plan, project, roles, specs, initial_status="draft")
    await db.commit()
    bus.publish("plan_update", {"plan_id": plan.id, "project_id": project.id})
    return await plan_payload(db, plan)


@router.get("/plans/{plan_id}")
async def get_plan(plan_id: int, db: AsyncSession = Depends(get_db)):
    plan = await db.get(Plan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="计划不存在")
    return await plan_payload(db, plan)


@router.post("/plans/{plan_id}/confirm")
async def confirm_plan(plan_id: int, db: AsyncSession = Depends(get_db), engine=Depends(get_engine)):
    plan = await db.get(Plan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="计划不存在")
    if plan.status != "draft":
        raise HTTPException(status_code=409, detail=f"计划已处于 {plan.status} 状态，不能重复确认")
    project = await db.get(Project, plan.project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    team = await db.get(Team, plan.team_id) if plan.team_id else None
    if team is None or team.archived_at is not None:
        raise HTTPException(status_code=409, detail="计划团队不存在或已归档")
    tasks = list((await db.execute(select(Task).where(Task.plan_id == plan.id))).scalars().all())
    if not tasks:
        raise HTTPException(status_code=400, detail="计划中没有任务")
    deps_map = {t.id: list(t.depends_on or []) for t in tasks}
    errors = planner_service.validate_dag(deps_map)
    if errors:
        raise HTTPException(status_code=400, detail="；".join(errors))
    try:
        head = await git_ops.rev_parse(project.path, project.base_branch)
    except git_ops.GitError as exc:
        raise HTTPException(status_code=400, detail=f"无法解析项目基准分支 {project.base_branch}：{exc}") from exc
    for t in tasks:
        if not t.role_id and not t.role_hint:
            raise HTTPException(status_code=400, detail=f"任务「{t.title}」未指定执行角色")
        if not t.allowed_paths:
            raise HTTPException(status_code=400, detail=f"任务「{t.title}」缺少允许修改的路径")
        if not t.base_commit:
            t.base_commit = head
        if t.status == "draft":
            t.status = "pending"
            t.status_detail = "计划已确认，等待调度"
    plan.status = "confirmed"
    plan.confirmed_at = utcnow()
    project.base_commit = head
    await db.commit()
    bus.publish("plan_update", {"plan_id": plan.id, "project_id": project.id})
    engine.notify()
    return await plan_payload(db, plan)


@router.post("/plans/{plan_id}/reject")
async def reject_plan(plan_id: int, db: AsyncSession = Depends(get_db)):
    plan = await db.get(Plan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="计划不存在")
    if plan.status != "draft":
        raise HTTPException(status_code=409, detail="仅待确认的计划可以驳回")
    plan.status = "rejected"
    tasks = (await db.execute(select(Task).where(Task.plan_id == plan.id))).scalars().all()
    for t in tasks:
        if t.status == "draft":
            t.status = "cancelled"
            t.status_detail = "计划已驳回"
    await db.commit()
    bus.publish("plan_update", {"plan_id": plan.id, "project_id": plan.project_id})
    return await plan_payload(db, plan)


@router.post("/plans/{plan_id}/tasks", status_code=201)
async def add_plan_task(plan_id: int, payload: TaskCreate, db: AsyncSession = Depends(get_db)):
    plan = await db.get(Plan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="计划不存在")
    if plan.status != "draft":
        raise HTTPException(status_code=409, detail="仅待确认的计划可以直接添加任务")
    fields = _normalize_task_fields(payload.model_dump(exclude_unset=True))
    role = None
    if payload.role_id is not None:
        role = await db.get(Role, payload.role_id)
        if role is None or role.team_id != plan.team_id:
            raise HTTPException(status_code=400, detail="角色不存在或不属于该团队")
    elif payload.role_key:
        role = await db.scalar(select(Role).where(Role.team_id == plan.team_id, Role.template_key == payload.role_key).limit(1))
    if role is None:
        raise HTTPException(status_code=400, detail="必须为该任务指定团队内的执行角色")
    if not fields.get("allowed_paths"):
        raise HTTPException(status_code=400, detail="必须指定允许修改的路径（allowed_paths）")
    existing = list((await db.execute(select(Task).where(Task.plan_id == plan.id))).scalars().all())
    existing_ids = {t.id for t in existing}
    deps = [d for d in (payload.depends_on or []) if d in existing_ids]
    deps_map = {t.id: list(t.depends_on or []) for t in existing}
    new_id = (max(existing_ids) if existing_ids else 0) + 100000
    deps_map[new_id] = deps
    errors = planner_service.validate_dag(deps_map)
    if errors:
        raise HTTPException(status_code=400, detail="；".join(errors))
    task = Task(
        project_id=plan.project_id, team_id=plan.team_id, plan_id=plan.id,
        title=payload.title.strip(), description=payload.description, goal=payload.goal or payload.title,
        acceptance_criteria=fields.get("acceptance_criteria") or [], role_id=role.id,
        role_hint=role.template_key, depends_on=deps, allowed_paths=fields["allowed_paths"],
        deliverables=fields.get("deliverables") or [], verify_commands=fields.get("verify_commands") or [],
        budget_limit=payload.budget_limit, max_retries=payload.max_retries, status="draft",
        status_detail="等待计划确认", priority=payload.priority, order_index=len(existing),
        execution_plan={k: v for k, v in (fields.get("execution_plan") or {}).items() if v is not None},
    )
    db.add(task)
    await db.commit()
    bus.publish("plan_update", {"plan_id": plan.id, "project_id": plan.project_id})
    return await task_payload(db, task)


@router.post("/projects/{project_id}/tasks", status_code=201)
async def create_project_task(project_id: int, payload: TaskCreate, db: AsyncSession = Depends(get_db),
                              engine=Depends(get_engine)):
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    if project.team_id is None:
        raise HTTPException(status_code=400, detail="项目尚未关联团队")
    fields = _normalize_task_fields(payload.model_dump(exclude_unset=True))
    role = None
    if payload.role_id is not None:
        role = await db.get(Role, payload.role_id)
        if role is None or role.team_id != project.team_id:
            raise HTTPException(status_code=400, detail="角色不存在或不属于项目团队")
    elif payload.role_key:
        role = await db.scalar(select(Role).where(Role.team_id == project.team_id,
                                                  Role.template_key == payload.role_key).limit(1))
    if role is None:
        raise HTTPException(status_code=400, detail="必须指定项目团队内的执行角色")
    if not fields.get("allowed_paths"):
        raise HTTPException(status_code=400, detail="必须指定允许修改的路径（allowed_paths）")
    try:
        head = await git_ops.rev_parse(project.path, project.base_branch)
    except git_ops.GitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    deps = list(dict.fromkeys(payload.depends_on))
    if deps:
        valid = await db.scalars(select(Task.id).where(Task.project_id == project_id, Task.id.in_(deps)))
        if set(valid) != set(deps):
            raise HTTPException(status_code=400, detail="前置任务不存在或不属于当前项目")
    max_order = await db.scalar(select(func.coalesce(func.max(Task.order_index), 0))) or 0
    task = Task(
        project_id=project.id, team_id=project.team_id, title=payload.title.strip(),
        description=payload.description, goal=payload.goal or payload.title,
        acceptance_criteria=fields.get("acceptance_criteria") or [], role_id=role.id,
        role_hint=role.template_key, depends_on=deps, allowed_paths=fields["allowed_paths"],
        deliverables=fields.get("deliverables") or [], verify_commands=fields.get("verify_commands") or [],
        budget_limit=payload.budget_limit, max_retries=payload.max_retries, status="pending",
        status_detail="手动创建，等待调度", priority=payload.priority, order_index=int(max_order) + 1,
        base_commit=head, execution_plan={k: v for k, v in (fields.get("execution_plan") or {}).items() if v is not None},
    )
    db.add(task)
    await db.commit()
    engine.notify()
    return await task_payload(db, task)


@router.patch("/tasks/{task_id}")
async def update_task(task_id: int, payload: TaskUpdate, db: AsyncSession = Depends(get_db),
                      engine=Depends(get_engine)):
    task = await db.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.status not in EDITABLE_TASK_STATUSES:
        raise HTTPException(status_code=409, detail=f"当前状态（{task.status}）不允许修改任务定义")
    fields = _normalize_task_fields(payload.model_dump(exclude_unset=True))
    if "role_id" in fields and fields["role_id"] is not None:
        role = await db.get(Role, fields["role_id"])
        if role is None or role.team_id != task.team_id:
            raise HTTPException(status_code=400, detail="角色不存在或不属于该任务团队")
        task.role_hint = role.template_key
    if "depends_on" in fields and fields["depends_on"] is not None:
        deps = [int(d) for d in fields["depends_on"]]
        siblings = {t.id for t in (await db.execute(select(Task).where(Task.project_id == task.project_id))).scalars().all()}
        for d in deps:
            if d not in siblings:
                raise HTTPException(status_code=400, detail=f"依赖的任务 #{d} 不存在")
        all_tasks = (await db.execute(select(Task).where(Task.project_id == task.project_id))).scalars().all()
        deps_map = {t.id: list(t.depends_on or []) for t in all_tasks}
        deps_map[task.id] = deps
        errors = planner_service.validate_dag(deps_map)
        if errors:
            raise HTTPException(status_code=400, detail="；".join(errors))
    for key in ("title", "description", "goal", "acceptance_criteria", "role_id", "depends_on",
                "allowed_paths", "deliverables", "verify_commands", "budget_limit", "max_retries", "priority"):
        if key in fields:
            setattr(task, key, fields[key])
    if "execution_plan" in fields:
        merged = {**dict(task.execution_plan or {})}
        for key, value in (fields["execution_plan"] or {}).items():
            if value is None:
                merged.pop(key, None)
            else:
                merged[key] = value
        task.execution_plan = merged
    await db.commit()
    bus.publish("task_update", {"task_id": task.id, "project_id": task.project_id})
    engine.notify()
    return await task_payload(db, task)


@router.delete("/tasks/{task_id}")
async def delete_task(task_id: int, db: AsyncSession = Depends(get_db)):
    task = await db.get(Task, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task.status not in ("draft", "cancelled"):
        raise HTTPException(status_code=409, detail="仅待规划或已取消且无运行记录的任务可以删除")
    await db.delete(task)
    await db.commit()
    bus.publish("task_update", {"task_id": task_id, "project_id": task.project_id, "deleted": True})
    return {"ok": True}


@router.get("/projects/{project_id}/artifacts")
async def project_artifacts(project_id: int, db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Artifact).where(Artifact.project_id == project_id)
                             .order_by(Artifact.id.desc()).limit(300))).scalars().all()
    return {"artifacts": [artifact_to_dict(a) for a in rows]}


@router.get("/projects/{project_id}/git")
async def project_git(project_id: int, db: AsyncSession = Depends(get_db)):
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    try:
        info = await git_ops.inspect_repo(project.path)
        worktrees = await git_ops.list_worktrees(project.path)
    except git_ops.GitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    info["worktrees"] = worktrees
    return info


# ---------------------------------------------------------------------------
# artifacts
# ---------------------------------------------------------------------------
@router.get("/artifacts")
async def list_artifacts(project_id: int | None = None, task_id: int | None = None,
                         kind: str | None = None, db: AsyncSession = Depends(get_db)):
    q = select(Artifact)
    if project_id is not None:
        q = q.where(Artifact.project_id == project_id)
    if task_id is not None:
        q = q.where(Artifact.task_id == task_id)
    if kind:
        q = q.where(Artifact.kind == kind)
    rows = (await db.execute(q.order_by(Artifact.id.desc()).limit(300))).scalars().all()
    return {"artifacts": [artifact_to_dict(a) for a in rows]}


@router.get("/artifacts/{artifact_id}")
async def get_artifact(artifact_id: int, db: AsyncSession = Depends(get_db)):
    art = await db.get(Artifact, artifact_id)
    if art is None:
        raise HTTPException(status_code=404, detail="成果不存在")
    data = artifact_to_dict(art)
    task = await db.get(Task, art.task_id) if art.task_id else None
    data["task_title"] = task.title if task else None
    data["task_status"] = task.status if task else None
    data["merged"] = bool(task.merged_at) if task else False
    project = await db.get(Project, art.project_id)
    data["project_name"] = project.name if project else None
    return data


def _artifact_root(task: Task | None, project: Project) -> Path:
    if task is not None and task.merged_at is None and task.worktree_path:
        wt = Path(task.worktree_path)
        if wt.is_dir():
            return wt
    return Path(project.path)


@router.get("/artifacts/{artifact_id}/content")
async def artifact_content(artifact_id: int, db: AsyncSession = Depends(get_db)):
    from fastapi.responses import Response

    art = await db.get(Artifact, artifact_id)
    if art is None:
        raise HTTPException(status_code=404, detail="成果不存在")
    project = await db.get(Project, art.project_id)
    task = await db.get(Task, art.task_id) if art.task_id else None
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    if art.path.split("/")[0] in (".git", ".quotaforge"):
        raise HTTPException(status_code=400, detail="不允许读取内部目录中的文件")
    root = _artifact_root(task, project)
    try:
        full = Path(safe_join(str(root), art.path))
    except ValueError:
        raise HTTPException(status_code=400, detail="成果路径非法")
    try:
        if root.resolve() not in full.resolve().parents:
            raise HTTPException(status_code=400, detail="成果路径越界")
    except OSError:
        raise HTTPException(status_code=404, detail="成果文件不存在")
    if not full.is_file():
        raise HTTPException(status_code=404, detail="成果文件不存在（可能已随任务清理或尚未合并）")
    size = full.stat().st_size
    if size > 4 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="成果文件过大，无法在界面中预览")
    data = full.read_bytes()
    suffix = full.suffix.lower()
    media = {".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
             ".webp": "image/webp", ".gif": "image/gif", ".md": "text/markdown; charset=utf-8",
             ".json": "application/json", ".txt": "text/plain; charset=utf-8"}.get(suffix)
    if media is None:
        try:
            data.decode("utf-8")
            media = "text/plain; charset=utf-8"
        except UnicodeDecodeError:
            media = "application/octet-stream"
    headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store",
               "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'"}
    return Response(content=data, media_type=media, headers=headers)
