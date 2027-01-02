"""Routine CEO authority: project roots, account identities, exact task paths.

Only the signed grant dispatcher may call business(). All mutations use its
serialized transaction; a project/root or account identity change fails closed.
No route proxy, credential access, merge, publish, arbitrary shell or URL.
"""
import hashlib
import math
from pathlib import Path
import re
import unicodedata
from types import SimpleNamespace

from sqlalchemy import select

from .api.projects import add_plan_task, update_project
from .api.teams import ACTIVE_TASK_STATUSES, create_role, create_team, update_role, update_team
from .dot_views import tag, task_view
from .models import (Account, Artifact, ConnectorRecord, ModelRecord, Plan, Project,
                     Provider, Role, SkillRecord, Task, TaskEvent, TaskRun, Team)
from .providers.workspace_tools import Workspace, safe_path
from .schemas import (ProjectUpdate, RoleBindingIn, RoleCreate, RoleUpdate, TaskCreate,
                      TeamCreate, TeamUpdate)
from .secrets_store import redact
from .services import audit_diagnostics, budget, ceo_scope, git_ops
from .services.bridge_evidence import public_text, tool_metadata
from .services.delegation import (GrantError, Lease, binding_identity, digest, fingerprint,
                                  identity, model_pin)
from .services.dot_control import schedule
from .services.prompts import ROLE_TEMPLATE_BY_KEY
from .services.title_policy import display_title, validate_title
from .utils import iso, utcnow

WRITE = {
    "project.bind", "project.initialize", "team.create", "team.update", "team.archive",
    "role.create", "role.update", "task.card", "task.maintenance_card", "task.execute", "task.reassign",
    "task.adjust", "task.stop", "task.pause", "task.resume", "task.reaudit", "budget.lower",
}
OPS = WRITE | {
    "project.list", "project.get", "team.list", "role.list", "model.list",
    "task.list", "task.status", "task.schedule", "task.events", "task.usage",
    "task.evidence", "task.result", "task.diff", "budget.list", "capabilities",
}
_TERMINAL = ("done", "failed", "cancelled", "awaiting_approval", "blocked", "quota_exceeded")
# Protect authority, execution, updater and trust roots from routine tasks.
_PROTECTED = (
    "backend/app/providers/",  # external model transport and local process/tool boundary
    "backend/app/ceo", "backend/app/dot", "backend/app/main.", "backend/app/db.",
    "backend/app/bridge", "backend/app/desktop", "backend/app/command",
    "backend/app/models.", "backend/app/schemas.", "backend/app/serializers.",
    "backend/alembic/", "backend/migrations/",
    "backend/app/services/budget.", "backend/app/services/ledger.",
    "backend/app/services/ceo_scope.", "backend/app/services/control.",
    "backend/app/services/delegation.", "backend/app/services/delivery_protocol.", "backend/app/services/audit_recovery.", "backend/app/services/audit_diagnostics.",
    "backend/app/services/dot_control.", "backend/app/services/engine.",
    "backend/app/services/git_ops.", "backend/app/services/worktree.",
    "backend/app/services/runtime.", "backend/app/services/policy.",
    "backend/app/services/security", "backend/app/services/supply_chain.",
    "backend/app/services/skill_manager.", "backend/app/services/mcp_",
    "backend/app/services/connector", "backend/app/services/github_import.",
    "backend/app/services/terminal.", "backend/app/services/debug_session.",
    "backend/app/services/tool", "backend/app/services/update_gate.",
    "backend/app/services/lifecycle.", "backend/app/services/sessions.",
    "backend/app/services/context_pack.", "backend/app/services/bridge_evidence.",
    "backend/app/api/security.", "backend/app/api/providers.", "backend/app/api/budgets.",
    "backend/app/api/lifecycle.", "backend/app/api/extensions.", "backend/app/api/terminal.",
    "backend/app/api/devtools_ext.", "backend/app/api/git_ext.", "backend/app/api/harness.",
    "frontend/src-tauri/", "frontend/src/api/",
    "frontend/src/components/layout/dot", "frontend/src/components/layout/ceo", "frontend/src/components/layout/legacyauthorization",
    "frontend/src/lib/ceo", "frontend/src/lib/desktop", "frontend/src/lib/api.",
    "frontend/src/components/updates", "frontend/src/components/budgetpanel",
    "backend/tests/test_ceo", "backend/tests/test_dot", "backend/tests/test_security",
    "backend/tests/test_delegation", "backend/tests/test_update", "backend/tests/test_p01",
)
_SENSITIVE = re.compile(
    r"(?i)BEGIN .*PRIVATE KEY|(?:secret|token|password|api[_-]?key|authorization)"
    r"\s*['\"]?\s*[:=]\s*['\"]?\S+|bearer\s+[\w.-]+|basic\s+[A-Za-z0-9+/=]+"
    r"|gh[pousr]_[\w]+|github_pat_|sk-[A-Za-z0-9]|[\w.+-]+@[\w.-]+"
    r"|(?:[A-Za-z]:[\\/]|/(?:home|Users|tmp|etc|var|mnt|root|opt|workspace|srv|run|proc|private|data)/)"
    r"|[A-Za-z0-9_+=.-]{48,}|<[/]?(?:think|tool_call|tool_result)|[｜|]DSML[｜|]",
)
def require(ok, message="操作超出本次授权范围"):
    if not ok:
        raise GrantError(message)


def fields(args, required=(), optional=()):
    require(type(args) is dict and set(required) <= set(args) <= set(required) | set(optional),
            "操作参数不完整或包含未授权字段")


def integer(v, low=1, high=2**31-1):
    require(type(v) is int and low <= v <= high, "编号或数值格式不合法")
    return v


def sensitive(v):
    normalized=unicodedata.normalize("NFKC",v)
    return (redact(v)!=v or redact(normalized)!=normalized
            or _SENSITIVE.search(v) is not None or _SENSITIVE.search(normalized) is not None)


def content(v, limit=1600):
    require(type(v) is str and 0 < len(v) <= limit and v.strip()
            and all(ch.isprintable() or ch in "\n\r\t" for ch in v)
            and not sensitive(v),
            "文本为空、过长或包含敏感内容")
    return v


def safe_content(v):
    if not isinstance(v, str) or len(v) > 65536:
        return None
    try:
        if (len(v.encode("utf8")) > 65536 or "\x00" in v
                or sensitive(v)
                or any(not c.isprintable() and c not in "\n\r\t" for c in v)):
            return None
    except UnicodeError:
        return None
    return v


def safe_detail(v):
    # Validate the entire bounded field before truncating; preserve relative paths.
    return v[:4000] if safe_content(v) is not None else None


def ordinary_path(p):
    return isinstance(p, str) and bool(ceo_scope.allowed(p)) and not p.casefold().startswith(_PROTECTED)


def root_path(project):
    p = Path(project.path)
    require(p.is_absolute() and p.is_dir() and p.resolve(strict=True) == p,
            "项目根目录无效或已变动")
    for item in [*reversed(p.parents), p, p/".git"]:
        safe_path(item)
    require((p/".git").is_dir() and isinstance(project.base_branch, str)
            and not project.base_branch.startswith("-"), "项目须为独立 Git 仓库")
    return p


def project_stamp(p):
    root = root_path(p)
    st = root.stat()
    return digest("routine-project-v3", p.id, p.created_at, str(root), p.base_branch,
                  st.st_dev, st.st_ino)


def team_stamp(t):
    return digest("routine-team-v3", t.id, t.created_at)


def account_mode(a, p):
    if p.is_mock:
        return None
    if not a.credential_ref and (p.kind, a.auth_mode) in {("codex","chatgpt_login"),("workbuddy","cli_login")}:
        return "subscription"
    if a.credential_ref and a.auth_mode == "api_key" and p.kind in ("codex","openai_compatible"):
        return "management"
    return None


def account_stamp(a, p):
    require(account_mode(a,p), "账号登录类型不支持")
    return digest("routine-account-v3", a.id, a.created_at, a.provider_id, a.auth_mode,
                  a.credential_ref, a.external_id, {k:v for k,v in (a.config or {}).items() if k != "_quota_alert"},
                  p.id, p.created_at, p.kind, p.name, p.config, p.is_mock)


async def inventory(db, *, include_tests=True):
    """Desktop-only list: actual roots and account pools, no credentials."""
    projects, accounts = [], []
    for p in await db.scalars(select(Project).where(Project.status == "active").order_by(Project.id)):
        try:
            project_stamp(p)
        except (GrantError, PermissionError, OSError, RuntimeError):
            continue
        td = None
        if include_tests and (Path(p.path)/ceo_scope.TEST).is_file():
            try:
                await trusted_git_root(p)
                td = (await ceo_scope.baseline(p, [], [ceo_scope.PROFILE]))["inputs"][ceo_scope.TEST]
            except (ValueError, PermissionError, OSError, RuntimeError, git_ops.GitError):
                pass
        projects.append(dict(id=p.id, name=display_title(p.name), path=p.path, base_branch=p.base_branch,
                             test_digest=td))
    for a in await db.scalars(select(Account).order_by(Account.id)):
        p = await db.get(Provider,a.provider_id)
        mode = account_mode(a,p) if p else None
        if mode and p.enabled and a.status in ("active","quota_exceeded"):
            accounts.append(dict(id=a.id, label=public_text(a.label), kind=tag(p.kind), execution=mode=="subscription"))
    return dict(projects=projects,accounts=accounts)


async def scopes(db, project_ids, account_ids):
    require(type(project_ids) is list and type(account_ids) is list
            and 0 <= len(project_ids) <= 64 and len(account_ids) <= 64
            and all(type(i) is int and i > 0 for i in project_ids+account_ids)
            and len(set(project_ids)) == len(project_ids) and len(set(account_ids)) == len(account_ids),
            "请选择有效且不重复的项目和账号")
    projects, accounts, teams = {}, {}, {}
    for i in project_ids:
        p = await db.get(Project,i)
        require(p and p.status == "active", "项目已不存在或停用")
        projects[str(i)] = project_stamp(p)
        if p.team_id:
            t = await db.get(Team,p.team_id)
            if t and t.archived_at is None:
                refs = list(await db.scalars(select(Project.id).where(Project.team_id==t.id)))
                history = set(await db.scalars(select(Task.project_id).where(Task.team_id==t.id)))
                history.update(await db.scalars(select(Plan.project_id).where(Plan.team_id==t.id)))
                if set(refs) | history <= set(project_ids):
                    teams[str(t.id)] = team_stamp(t)
    # Existing unbound teams are ordinary management objects only if all
    # historical references are also in the approved projects (or no history).
    for t in await db.scalars(select(Team).where(Team.archived_at.is_(None)).order_by(Team.id)):
        if len(teams) >= 64:
            break
        if str(t.id) in teams:
            continue
        refs = set(await db.scalars(select(Project.id).where(Project.team_id==t.id)))
        if refs:
            continue
        history = set(await db.scalars(select(Task.project_id).where(Task.team_id==t.id)))
        history.update(await db.scalars(select(Plan.project_id).where(Plan.team_id==t.id)))
        if history <= set(project_ids):
            teams[str(t.id)] = team_stamp(t)
    for i in account_ids:
        a = await db.get(Account,i)
        p = await db.get(Provider,a.provider_id) if a else None
        require(a and p and p.enabled and a.status in ("active","quota_exceeded"), "账号不可用")
        accounts[str(i)] = account_stamp(a,p)
    return dict(projects=projects,accounts=accounts,teams=teams)


async def project(db,g,i):
    p = await db.get(Project,integer(i))
    require(p and p.status=="active" and str(p.id) in g["projects"], "项目未获授权")
    require(project_stamp(p)==g["projects"][str(p.id)], "项目根目录已变动，请重新授权")
    return p


async def team(db,g,i,*,mutate=False,archived=False):
    t = await db.get(Team,integer(i))
    require(t and g["teams"].get(str(t.id)) == team_stamp(t)
            and (archived or t.archived_at is None), "团队不属于授权项目")
    for p in await db.scalars(select(Project).where(Project.team_id==t.id)):
        await project(db,g,p.id)
    history = set(await db.scalars(select(Task.project_id).where(Task.team_id==t.id)))
    history.update(await db.scalars(select(Plan.project_id).where(Plan.team_id==t.id)))
    require(history <= {int(i) for i in g["projects"]}, "团队包含其他项目的历史记录")
    if mutate:
        require(not await db.scalar(select(Task.id).where(Task.team_id==t.id,
                    Task.status.in_(ACTIVE_TASK_STATUSES)).limit(1)), "团队存在在途任务，请先安全停止")
    return t


async def account(db,g,i):
    a = await db.get(Account,integer(i))
    p = await db.get(Provider,a.provider_id) if a else None
    require(a and p and str(a.id) in g["accounts"]
            and account_stamp(a,p) == g["accounts"][str(a.id)], "账号未获授权或配置已变动")
    return a,p


async def binding(db,g,aid,mid):
    a,p = await account(db,g,aid)
    m = await db.get(ModelRecord,integer(mid))
    require(m and m.provider_id==p.id, "模型与账号不匹配")
    binding_identity(p,a,m)
    return a,m,p


def project_view(p):
    return dict(id=p.id,name=display_title(p.name),team=p.team_id,status=tag(p.status),branch=tag(p.base_branch))


def team_view(t):
    return dict(id=t.id,name=display_title(t.name),revision=t.revision,archived=t.archived_at is not None)


def role_view(r,g):
    a = r.account_id if str(r.account_id) in g["accounts"] else None
    return dict(id=r.id,team=r.team_id,name=display_title(r.name),template=tag(r.template_key),version=r.version,
                account=a,model=r.model_id if a else None,reasoning=tag(r.reasoning_level),
                prompt=safe_content(r.system_prompt))


async def task(db,g,i,*,own=False):
    t = await db.get(Task,integer(i))
    require(t,"任务不存在")
    p = await project(db,g,t.project_id)
    plan = await db.get(Plan,t.plan_id) if t.plan_id else None
    if own:
        require(plan and plan.planner=="ceo-v3" and (plan.raw or {}).get("grant")==g["id"]
                and plan.project_id==p.id and plan.team_id==t.team_id==p.team_id,
                "只允许控制本次授权创建的任务")
        await team(db,g,t.team_id)
    return t,p,plan


def task_view_safe(t, maintenance=()):
    return dict(id=t.id,project=t.project_id,team=t.team_id,plan=t.plan_id,role=t.role_id,
                title=display_title(t.title),state=tag(t.status),statusDetail=safe_detail(t.status_detail),
                errorCode=tag(t.error_code), summary=public_text(t.summary), updated=iso(t.updated_at),
                deliverables=[v for v in (t.deliverables or []) if ordinary_path(v) or v in maintenance and ceo_scope.allowed(v)])


async def trusted_git_root(p):
    root = root_path(p)
    safe_path(root/".git"/"config")
    safe_path(root/".git"/"HEAD")
    # Reject unexpected repo-local executable drivers and include files before
    # status/checkout reads a trusted root. Do not read driver values.
    code, names, _ = await git_ops.run_git(
        ["config","--local","--no-includes","--name-only","--get-regexp",
         r"^(filter\.|diff\.external$|diff\..*\.(command|textconv)$|include\.|includeif\.)"],
        cwd=str(root),check=False)
    require(code==1 and not names,"该项目含额外 Git 过滤器、外部差异驱动或配置引用，需独立审查")
    _, top, _ = await git_ops.run_git(["rev-parse","--show-toplevel"],cwd=str(root))
    require(Path(top).resolve(strict=True)==root,"Git 工作根与授权项目不同")
    return root


async def baseline(p,paths,verify,test_digest):
    root = await trusted_git_root(p)
    require(not await git_ops.is_dirty(str(root)), "项目工作区有未提交修改，请先处理")
    head = await git_ops.rev_parse(str(root), "refs/heads/"+p.base_branch)
    require(await git_ops.rev_parse(str(root),"HEAD")==head, "当前 Git 基线已变化")
    edits = []
    for f in paths:
        present = (root/f).exists()
        ceo_scope.inspect(str(root),f,present)
        if present:
            edits.append(f)
        else:
            _,entry,_ = await git_ops.run_git(["ls-tree",head,"--",f],cwd=str(root))
            require(not entry,"新文件路径在基线中已经存在")
    profiles = [ceo_scope.PROFILE] if verify else []
    scope = await ceo_scope.baseline(p,edits,profiles) or dict(head=head,inputs={})
    require(scope["head"]==head, "项目基线已变化")
    if verify:
        require(test_digest and scope["inputs"].get(ceo_scope.TEST)==test_digest,
                "项目固定测试未获授权或摘要已变化")
    return {"edit":edits,"verify":profiles},scope


def schedule_view(state):
    """Project only the known schedule history schema, not event payload text."""
    result={k:state[k] for k in ("plan","approval","version","nodes") if k in state}
    changes=[]
    def edge(value):
        if (type(value) is list and len(value)==2 and type(value[0]) is int and 0<=value[0]<=10
                and type(value[1]) is list and len(value[1])<=100
                and all(type(v) is int and 0<v<2**31 for v in value[1])):
            return value
        return None
    for row in state.get("changes",[]):
        version=row.get("version")
        old,new=edge(row.get("old")),edge(row.get("new"))
        if (row.get("state") not in ("applied","pending_approval")
                or type(row.get("seq")) is not int or old is None or new is None
                or not isinstance(version,str) or not re.fullmatch("[0-9a-f]{64}",version)):
            continue
        changes.append(dict(at=row.get("at"),seq=row["seq"],state=row["state"],old=old,new=new,version=version))
    result["changes"]=changes
    return result


async def _safe_file(t,p,op,args):
    rel=args["path"]
    require((ordinary_path(rel) or rel in args.get("_maintenance",()) and ceo_scope.allowed(rel)) and rel in (t.deliverables or []) and rel in (t.allowed_paths or []),
            "成果路径不在任务范围内")
    require(t.status in _TERMINAL and t.worktree_path, "成果尚未就绪")
    root_path(p)
    ws=Workspace(SimpleNamespace(worktree_path=t.worktree_path,project_path=p.path,
              mode="execute",task_id=t.id,allowed_paths=t.allowed_paths,role_permissions={},role_allowed_tools=["read_files"]))
    run=await args["_db"].scalar(select(TaskRun).where(TaskRun.task_id==t.id,TaskRun.phase=="execute")
                 .order_by(TaskRun.id.desc()).limit(1))
    require(run and run.finished_at, "任务尚未产生可信交付记录")
    report=run.tests or {}
    artifact=await args["_db"].scalar(select(Artifact).where(Artifact.task_id==t.id,
        Artifact.run_id==run.id,Artifact.path==rel).order_by(Artifact.id.desc()).limit(1))
    digest_value, file_text = ceo_scope.inspect(ws.root,rel,True)
    reviewed=report.get("reviewed_head")
    if reviewed:
        require(re.fullmatch("[0-9a-f]{40}",reviewed) and (report.get("manifest") or {}).get("ok") is True
                and (report.get("deliverables") or {}).get("ok") is True,
                "交付未通过协议和文件清单检查")
        await trusted_git_root(p)
        require(await git_ops.rev_parse(ws.root,"HEAD")==reviewed and not await git_ops.is_dirty(str(ws.root)),
                "成果工作树已修改，不能显示为原始交付")
    if artifact:
        require(artifact.sha256==digest_value,"成果校验值已变化")
    else:
        # Failed functional tests may still have a committed, verified delivery
        # worth diagnosing. The original file in a rejected/empty delivery is
        # never passed off as a model-produced artifact.
        require(reviewed and rel in (report.get("changed") or []),
                "没有该文件的可信交付记录")
    if op=="task.result":
        raw = file_text
    else:
        chunks=re.split(r"(?m)(?=^diff --git )", run.diff or "")
        raw=next((c for c in chunks if c.startswith(f"diff --git a/{rel} b/{rel}\n")),"")
        require(raw and "rename from " not in raw and "copy from " not in raw and "... [truncated " not in raw,
                "没有可读取的完整单文件差异")
    require(safe_content(raw) is not None, "成果含敏感信息或超出读取上限")
    cursor=integer(args.get("cursor",0),0,65536)
    require(cursor<=len(raw),"无效的成果分页")
    part=raw[cursor:cursor+4000]
    return dict(path=rel,sha256=hashlib.sha256(raw.encode()).hexdigest(),content=part,
                taskState=tag(t.status),functionalTests=tag(report.get("functional_tests")),
                next=cursor+len(part) if cursor+len(part)<len(raw) else None)


async def business(db,engine,g,op,args):
    """All fields explicitly enumerated; unknown operations denied."""
    require(op in OPS and g["_valid"](), "授权已撤销或操作不支持")
    if op=="project.initialize":
        from .ceo_project_init import initialize
        return await initialize(db,g,args)
    if op=="project.list":
        fields(args)
        out=[]
        for pid in g["projects"]:
            try: out.append(project_view(await project(db,g,int(pid))))
            except (GrantError,PermissionError,OSError,RuntimeError): continue
        return out
    if op=="project.get":
        fields(args,("project",))
        return project_view(await project(db,g,args["project"]))
    if op=="project.bind":
        fields(args,("project","team"))
        p=await project(db,g,args["project"])
        if args["team"] is not None:
            await team(db,g,args["team"],mutate=True)
        await update_project(p.id,ProjectUpdate(team_id=args["team"]),db)
        return project_view(p)
    if op=="team.list":
        fields(args)
        rows=[]
        for i in g["teams"]:
            try: rows.append(team_view(await team(db,g,int(i),archived=True)))
            except (GrantError,PermissionError,OSError,RuntimeError): continue
        return rows
    if op=="team.create":
        fields(args,("name",))
        require(len(g["teams"])<64,"授权团队数量达到上限")
        created=await create_team(TeamCreate(name=validate_title(args["name"],field="name"),
                bindings=[RoleBindingIn(template_key="security_engineer")]),db)
        t=await db.get(Team,created["id"])
        g["teams"][str(t.id)]=team_stamp(t)
        return team_view(t)
    if op in ("team.update","team.archive"):
        fields(args,("team","revision"),("name",) if op=="team.update" else ())
        t=await team(db,g,args["team"],mutate=True)
        require(integer(args["revision"])==t.revision,"团队版本已变动")
        if op=="team.update":
            require("name" in args,"缺少团队名称")
            await update_team(t.id,TeamUpdate(name=validate_title(args["name"],field="name"),
                                               expected_revision=t.revision),db)
        else:
            # Same invariants as owner archive route, without its nested BEGIN.
            require(not await db.scalar(select(Project.id).where(Project.team_id==t.id).limit(1)),
                    "团队仍绑定项目，请先迁移或解绑")
            t.archived_at=utcnow()
            t.revision+=1
            await db.flush()
        return team_view(t)
    if op=="role.list":
        fields(args,("team",))
        t=await team(db,g,args["team"])
        return [role_view(r,g) for r in await db.scalars(select(Role).where(Role.team_id==t.id).order_by(Role.id).limit(100))]
    if op in ("role.create","role.update"):
        if op=="role.create":
            fields(args,("team","template"),("name","prompt","account","model","reasoning"))
            t=await team(db,g,args["team"],mutate=True)
            tpl=ROLE_TEMPLATE_BY_KEY.get(args["template"])
            require(tpl,"仅允许内置可信角色模板")
            require(not await db.scalar(select(Role.id).where(Role.team_id==t.id,Role.template_key==tpl["template_key"])),
                    "团队已存在此类角色")
        else:
            fields(args,("role","version"),("name","prompt","account","model","reasoning"))
            r=await db.get(Role,integer(args["role"]))
            require(r and r.team_id and integer(args["version"])==r.version,"角色版本已变动")
            t=await team(db,g,r.team_id,mutate=True)
        change={}
        if "name" in args:
            change["name"]=validate_title(args["name"],field="name")
        if "prompt" in args:
            change["system_prompt"]=content(args["prompt"],6000)
        if "reasoning" in args:
            require(args["reasoning"] in ("low","medium","high","xhigh","ultra"),"推理强度格式不支持")
            change["reasoning_level"]=args["reasoning"]
        if "account" in args or "model" in args:
            require("account" in args and "model" in args,"同时指定账号和模型")
            if args["account"] is None and args["model"] is None and op=="role.update":
                change["clear_binding"]=True
            else:
                a,m,p=await binding(db,g,args["account"],args["model"])
                change.update(account_id=a.id,model_id=m.id,provider_id=p.id)
        if op=="role.create":
            initial={k:tpl[k] for k in ("template_key","name","title","description","system_prompt",
                        "reasoning_level","allowed_tools","permissions","budget_limit","max_concurrency")}
            data=await create_role(t.id,RoleCreate(**{**initial,**change}),db)
            r=await db.get(Role,data["id"])
        else:
            require(change,"没有角色修改内容")
            await update_role(r.id,RoleUpdate(**change,note="CEO v3 "+g["client"][:12]),db)
        return role_view(r,g)
    if op=="model.list":
        fields(args,(),("offset",))
        offset=integer(args.get("offset",0),0,10000)
        out=[]
        for aid in g["accounts"]:
            try: a,p=await account(db,g,int(aid))
            except GrantError: continue
            for m in await db.scalars(select(ModelRecord).where(ModelRecord.provider_id==p.id).order_by(ModelRecord.id).limit(offset+200)):
                selectable=p.enabled and a.status=="active" and m.available
                executable=False
                if selectable:
                    try: identity(p,a,m); executable=True
                    except GrantError: pass
                out.append(dict(account=a.id,model=m.id,key=tag(m.model_key),kind=tag(p.kind),
                        selectable=bool(selectable),execution=executable))
                if len(out)>=offset+200:
                    return out[offset:]
        return out[offset:]
    if op in ("task.card","task.maintenance_card"):
        protected=op=="task.maintenance_card"
        keys=("project","role","title","goal","plan","nonGoals","tests","files","dependencies","verify")
        fields(args,keys+("proposal",) if protected else keys)
        p=await project(db,g,args["project"])
        t=await team(db,g,p.team_id)
        r=await db.get(Role,integer(args["role"]))
        require(r and r.team_id==t.id and r.template_key=="developer","请选择团队开发角色")
        files=args["files"]
        permit=None
        if protected:
            from .ceo_project_init import maintenance_matches
            require(type(args["proposal"]) is str,"维护授权编号无效")
            permit=g.get("maintenance",{}).get(args["proposal"])
            require(permit and permit["files"]==files and permit["project"]==p.id
                    and args["verify"] is False,"只能使用业主批准的维护文件；禁止运行修改后的代码")
        else:
            require(type(files) is list and 1<=len(files)<=8 and all(ordinary_path(f) for f in files)
                    and len(set(f.casefold() for f in files))==len(files),"仅允许不重复的普通项目文件，受保护路径需独立授权")
        require(type(args["verify"]) is bool,"固定测试开关必须是布尔值")
        tests=args["tests"]
        require(type(tests) is list and 1<=len(tests)<=10,"需要验收标准")
        tests=[content(v) for v in tests]
        title=validate_title(args["title"])
        goal=content(args["goal"])
        instruction=content(args["plan"])+"\nNon-goals: "+content(args["nonGoals"])
        deps=args["dependencies"]
        require(type(deps) is list and len(deps)<=8,"依赖格式无效")
        for d in deps:
            dep=await db.get(Task,integer(d))
            require(dep and dep.project_id==p.id and dep.merged_at,"依赖须为同项目已合并任务")
        rules,base=await baseline(p,files,args["verify"],g["tests"].get(str(p.id)))
        extra={}
        if permit:
            maintenance_matches(p,permit,files,rules,base)
            instruction += "\nOwner approved protected maintenance reason: "+permit["reason"]
            extra["maintenance"]=dict(permit)
            extra["maintenanceProposal"]=args["proposal"]
        plan=Plan(project_id=p.id,team_id=t.id,planner="ceo-v3",status="draft",requirement=instruction,
                  summary=title,raw=dict(grant=g["id"],rules=rules,scope=base,dependencies=deps,**extra))
        db.add(plan); await db.flush()
        item=await add_plan_task(plan.id,TaskCreate(title=title,description=instruction,goal=goal,
            acceptance_criteria=tests,role_id=r.id,allowed_paths=files,deliverables=files,max_retries=0),db)
        draft=await db.get(Task,item["id"])
        plan.raw={**plan.raw,"fingerprint":fingerprint(p,draft)}
        await db.flush()
        if permit:
            # The SQLite plan is a draft record, not protected authority.
            # Persist the one-time accepted permit and immutable task identity
            # in the owner-vault-pinned grant itself.
            g["maintenance"].pop(args["proposal"])
            g.setdefault("maintenanceUsed",{})[str(draft.id)]={
                "proposal":args["proposal"],"permit":digest(permit),"task":fingerprint(p,draft)}
        return task_view_safe(draft, files if permit else ())
    if op=="task.list":
        fields(args,("project",),("cursor",))
        p=await project(db,g,args["project"])
        cursor=integer(args.get("cursor",0),0)
        rows=await db.scalars(select(Task).where(Task.project_id==p.id,Task.id>cursor).order_by(Task.id).limit(50))
        return [task_view_safe(t) for t in rows]
    if op.startswith("task."):
        if op=="task.execute": fields(args,("task","version"))
        elif op=="task.reaudit": fields(args,("task","prior","head"))
        elif op=="task.reassign": fields(args,("task","role","version"))
        elif op=="task.adjust": fields(args,("task","version","priority"))
        elif op in ("task.result","task.diff"): fields(args,("task","path"),("cursor",))
        elif op=="task.events": fields(args,("task",),("cursor",))
        else: fields(args,("task",))
        t,p,plan=await task(db,g,args["task"],own=op in WRITE and op not in ("task.reaudit","task.stop"))
        if op=="task.stop":
            require(plan and plan.planner=="ceo-v3" and plan.project_id==p.id and plan.team_id==t.team_id==p.team_id,
                    "任务超出本次授权")
            lease=getattr(engine,"ceo_routine_leases",{}).get(t.id)
            require(plan.raw.get("grant")==g["id"] or (lease and lease.valid()
                    and lease.grant_id==g["id"] and lease.started.get(t.id)=="reaudit"),
                    "只允许控制本次授权的任务或显式重审")
            await team(db,g,t.team_id)
        if op=="task.reaudit":
            require(plan and not (plan.raw or {}).get("maintenance"),
                    "受保护维护任务不允许通过普通重审权限读取或执行")
        scoped_maintenance=()
        if plan and plan.planner=="ceo-v3" and plan.raw.get("grant")==g["id"] and plan.raw.get("maintenance"):
            permit=plan.raw["maintenance"]
            pinned=g.get("maintenanceUsed",{}).get(str(t.id))
            require(pinned and pinned=={"proposal":plan.raw.get("maintenanceProposal"),
                    "permit":digest(permit),"task":fingerprint(p,t)},
                    "维护草稿未匹配业主授权的已使用许可")
            from .ceo_project_init import maintenance_matches
            maintenance_matches(p,permit,t.deliverables,plan.raw["rules"],plan.raw["scope"])
            scoped_maintenance=permit["files"]
        if op=="task.status": return task_view_safe(t,scoped_maintenance)
        if op=="task.schedule": return schedule_view(await schedule(db,engine,t,"schedule",[str(p.id),str(t.id)]))
        if op=="task.execute":
            require(type(args["version"]) is str and re.fullmatch("[0-9a-f]{64}",args["version"]),"任务编排版本无效")
            if not hasattr(engine,"ceo_routine_leases"):
                engine.ceo_routine_leases={}
            lease=engine.ceo_routine_leases.get(t.id)
            if lease and t.id in lease.started:
                return await lease.start(db,engine,t,p,[str(p.id),str(t.id),str(plan.id),args["version"]])
            require(g["remaining"]>0,"本次授权的任务额度已用完")
            require(plan.status==t.status=="draft" and plan.raw["fingerprint"]==fingerprint(p,t),
                    "草稿已变动，请重新创建任务")
            rules,base=await baseline(p,t.deliverables,bool(plan.raw["rules"]["verify"]),g["tests"].get(str(p.id)))
            require(rules==plan.raw["rules"] and base==plan.raw["scope"],"Git 基线或文件内容已改变，请重建任务")
            maintenance=plan.raw.get("maintenance")
            if maintenance:
                from .ceo_project_init import maintenance_matches
                maintenance_matches(p,maintenance,t.deliverables,rules,base)
            else:
                require(all(ordinary_path(f) for f in t.deliverables),"受保护文件须获得独立维护批准")
            lease=Lease(dict(mode="control",taskLimit=1,requestLimit=3),g["_valid"])
            lease.ceo=True; lease.planner="ceo-v3"; lease.grant_id=g["id"]
            lease.kinds=("developer","security_engineer","reviewer")
            lease.scope=base; lease.rules={t.id:rules}; lease.pairs={}
            valid_accounts={}
            for role in await db.scalars(select(Role).where(Role.team_id==t.team_id,Role.template_key.in_(lease.kinds))):
                require(role.account_id and role.model_id,"执行需要开发、安全审查和独立代码审查角色")
                a,m,provider=await binding(db,g,role.account_id,role.model_id)
                lease.pairs[a.id,m.id]=(identity(provider,a,m),model_pin(m))
                valid_accounts[a.id]=(a.provider_id,a.created_at)
            pid, tid = p.id, t.team_id
            async def scope_guard(fresh):
                try:
                    approved=await project(fresh,g,pid)
                    await trusted_git_root(approved)
                    if maintenance:
                        require(await git_ops.rev_parse(approved.path,"HEAD")==maintenance["head"]
                                and await git_ops.rev_parse(approved.path,"refs/heads/"+approved.base_branch)==maintenance["head"],
                                "候选分支基线已变化")
                    await team(fresh,g,tid)
                    for aid in valid_accounts:
                        await account(fresh,g,aid)
                except (GrantError,PermissionError,OSError,RuntimeError) as exc:
                    raise PermissionError("CEO 项目或账号范围已变化") from exc
            lease.scope_guard=scope_guard
            await lease.bind(db,[t.team_id],valid_accounts)
            lease.drafts[t.id]=fingerprint(p,t)
            result=await lease.start(db,engine,t,p,[str(p.id),str(t.id),str(plan.id),args["version"]])
            engine.ceo_routine_leases[t.id]=lease
            g["remaining"]-=1
            return result
        if op=="task.reaudit":
            from .services.audit_recovery import pinned_review
            from .models import Approval
            require(g["remaining"]>0 and isinstance(g.get("_post_commit"),list),
                    "本次授权没有可用的重审额度")
            require(not engine._active and not engine._dispatch_frozen,
                    "请等待当前任务结束后再显式重审")
            await team(db,g,t.team_id)
            await trusted_git_root(p)
            execution, security, prior, head, _, _ = await pinned_review(db,t,p,plan,recovery=True)
            require(integer(args["prior"])==prior.id and args["head"]==head,"审查状态或交付提交已改变")
            rules,base=await baseline(p,t.deliverables,bool(plan.raw["rules"]["verify"]),g["tests"].get(str(p.id)))
            prior_scope=plan.raw["scope"]
            require(rules==plan.raw["rules"] and base.get("head")==prior_scope.get("head")
                    and base.get("inputs")==prior_scope.get("inputs")
                    and ("checkout" not in prior_scope or base.get("checkout")==prior_scope["checkout"]),
                    "原始基线、批准的测试或文件内容已变化")
            lease=Lease(dict(mode="control",taskLimit=1,requestLimit=3),g["_valid"])
            lease.ceo=True; lease.planner="ceo-v3"; lease.grant_id=g["id"]
            lease.kinds=("reviewer",)
            lease.scope=base; lease.rules={t.id:rules}; lease.pairs={}
            valid_accounts={}
            for r in await db.scalars(select(Role).where(Role.team_id==t.team_id,Role.template_key.in_(lease.kinds))):
                require(r.account_id and r.model_id,"当前角色绑定不完整")
                a,m,provider=await binding(db,g,r.account_id,r.model_id)
                lease.pairs[a.id,m.id]=(identity(provider,a,m),model_pin(m))
                valid_accounts[a.id]=(a.provider_id,a.created_at)
            pid,tid,team_id=p.id,t.id,t.team_id
            async def scope_guard(fresh):
                try:
                    await trusted_git_root(await project(fresh,g,pid))
                    await team(fresh,g,team_id)
                    for aid in valid_accounts:
                        await account(fresh,g,aid)
                except (GrantError,PermissionError,OSError,RuntimeError) as exc:
                    raise PermissionError("CEO 项目或账号范围已变化") from exc
            lease.scope_guard=scope_guard
            await lease.bind(db,[team_id],valid_accounts)
            lease.drafts[tid]=fingerprint(p,t)
            lease.started[tid]="reaudit"
            lease.used.update({(tid,"execute","developer"),(tid,"audit","security_engineer")})
            lease.tasks=lease.calls=0
            await lease.verify(db,t,p,engine)
            db.add(Approval(task_id=tid,action="reaudit",actor="delegated_ceo",
                       note=__import__("json").dumps(dict(prior=prior.id,head=head,base=t.base_commit,reviewer=prior.role_id))))
            await engine._set_status(db,t,"auditing","已授权仅重审原始交付，等待独立代码审查")
            g["remaining"]-=1
            prior_id=prior.id
            def launch():
                import asyncio
                if not hasattr(engine,"ceo_routine_leases"):
                    engine.ceo_routine_leases={}
                engine.ceo_routine_leases[tid]=lease
                runner=asyncio.create_task(engine._run_reaudit(tid,prior_id,head),name=f"qf-reaudit-{tid}")
                engine._active[tid]=runner
            g["_post_commit"].append(launch)
            return dict(task=tid,state="auditing",reviewCalls=1,developerCalls=0,reviewed=head)
        if op in ("task.reassign","task.adjust"):
            require(plan.status==t.status=="draft" and plan.raw["fingerprint"]==fingerprint(p,t),
                    "仅允许修改未运行且未被外部更改的草稿")
            state=await schedule(db,engine,t,"schedule",[str(p.id),str(t.id)])
            require(args["version"]==state["version"],"任务编排版本已变动")
            if op=="task.reassign":
                r=await db.get(Role,integer(args["role"]))
                require(r and r.team_id==t.team_id and r.template_key=="developer","目标角色不属于团队开发人员")
                t.role_id,t.role_hint=r.id,r.template_key
                plan.raw={**plan.raw,"fingerprint":fingerprint(p,t)}
                if scoped_maintenance:
                    g["maintenanceUsed"][str(t.id)]["task"]=fingerprint(p,t)
                await db.flush()
                return task_view_safe(t,scoped_maintenance)
            return await schedule(db,engine,t,"adjust",[str(p.id),str(t.id),args["version"],str(integer(args["priority"],0,10))])
        if op=="task.stop":
            active=engine._active.get(t.id)
            if active is not None and not active.done():
                require(t.status in ("running","auditing"),"任务状态不可取消")
                return dict(task=t.id,status="stop_requested",confirmed=False)
            require(t.status in ("pending","draft","paused","blocked","quota_exceeded"),"任务状态不可取消")
            await engine._set_status(db,t,"cancelled","CEO 已取消未运行任务")
            return dict(task=t.id,status=t.status)
        if op=="task.pause":
            require(t.status=="pending" and t.id not in engine._active,"仅可暂停尚未运行的任务")
            await engine._set_status(db,t,"paused","CEO 已暂停排队任务")
            return dict(task=t.id,status=t.status)
        if op=="task.resume":
            lease=engine.ceo_routine_leases.get(t.id)
            require(lease and lease.valid() and t.id in lease.started and t.status=="paused"
                    and not t.started_at and not await db.scalar(select(TaskRun.id).where(TaskRun.task_id==t.id)),
                    "仅可恢复本次授权中尚未运行的暂停任务")
            await lease.verify(db,t,p,engine)
            await engine._set_status(db,t,"pending","CEO 已恢复排队任务")
            engine.notify()
            return dict(task=t.id,status=t.status)
        if op=="task.events":
            cursor=integer(args.get("cursor",0),0)
            rows=await db.scalars(select(TaskEvent).where(TaskEvent.project_id==p.id,TaskEvent.task_id==t.id,
                    TaskEvent.id>cursor).order_by(TaskEvent.id).limit(50))
            return [dict(id=e.id,at=iso(e.ts),run=e.run_id,type=tag(e.type),level=tag(e.level),
                message=(audit_diagnostics.public_error((e.payload or {}).get("code"))["message"] if e.type=="audit_error"
                         else safe_detail(e.message) if e.type in ("task_status","status","guard","error",
                  "scope_violation","test_result","retry","audit","dot_schedule","reassign","budget_overrun") else None),
                **({"errorCode":audit_diagnostics.public_error((e.payload or {}).get("code"))["code"],
                    "stage":tag((e.payload or {}).get("stage"))} if e.type=="audit_error" else {}),
                **tool_metadata(e)) for e in rows]
        if op in ("task.evidence","task.usage"):
            valid={}
            for aid in g["accounts"]:
                try: a,_=await account(db,g,int(aid)); valid[a.id]=(a.provider_id,a.created_at)
                except GrantError: pass
            if op=="task.usage" and not valid: return []
            return await task_view(db,t,p,op.split(".")[1],[],valid,(),details=True)
        if op in ("task.result","task.diff"):
            return await _safe_file(t,p,op,{**args,"_db":db,"_maintenance":scoped_maintenance})
    if op in ("budget.list","budget.lower"):
        fields(args,("project",),("task",) if op=="budget.list" else ("task","unit","window","cap","revision"))
        p=await project(db,g,args["project"])
        target=("project",str(p.id))
        if "task" in args:
            t,tp,_=await task(db,g,args["task"])
            require(tp.id==p.id,"任务不在所选项目")
            target=("task",str(t.id))
        rows=[row for row in await budget._latest_policies(db) if (row.scope,row.scope_id)==target]
        def view(row):
            return dict(scope=row.scope,id=row.scope_id,unit=row.unit,window=row.window,cap=row.cap,
                        revision=row.revision,frozen=row.frozen)
        if op=="budget.list": return dict(policies=[view(row) for row in rows],externalHardCap=False)
        require({"unit","window","cap","revision"}<=set(args),"预算参数不完整")
        require(args["unit"] in ("tokens","credits","usd") and args["window"] in ("total","day","month")
                and type(args["cap"]) in (int,float) and math.isfinite(args["cap"]) and 0<=args["cap"]<=1e9,
                "预算参数不合法")
        old=next((r for r in rows if (r.unit,r.window)==(args["unit"],args["window"])),None)
        require(integer(args["revision"],0)==(old.revision if old else 0)
                and (not old or (not old.frozen and (old.cap is None or args["cap"]<=old.cap))),
                "仅允许降低当前项目或任务预算，不能提升或解除")
        row=await budget.set_policy(db,scope=target[0],scope_id=int(target[1]),unit=args["unit"],
                    currency="USD" if args["unit"]=="usd" else None,window=args["window"],cap=args["cap"])
        return dict(policy=view(row),externalHardCap=False)
    if op=="capabilities":
        fields(args)
        return dict(operations=sorted(OPS),
            skills=[dict(id=s.id,key=tag(s.key),version=tag(s.version)) for s in await db.scalars(select(SkillRecord).limit(100))],
            connectors=[dict(kind=tag(c.kind),status=tag(c.status)) for c in await db.scalars(select(ConnectorRecord).limit(100))],
            restricted=["project.import","project.create","team.delete","thirdParty.install","shell.execute","paid.execute",
                        "task.steer","task.merge","release.publish","credentials.read"])
    raise GrantError("操作不支持")
