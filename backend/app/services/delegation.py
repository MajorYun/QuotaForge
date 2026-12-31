"""Owner-issued, process-local execution leases. Never recover authority from SQLite."""
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import tempfile

from sqlalchemy import select

from ..models import Account, Approval, ModelRecord, Plan, Project, Provider, Role, Task, TaskRun
from ..providers.workspace_tools import Workspace, safe_path
from ..utils import utcnow
from . import git_ops, runtime


def window(data, now):
    if data["mode"] not in ("read", "write", "control"):
        raise ValueError
    if "start" in data or "end" in data:
        if "minutes" in data:
            raise ValueError
        def instant(value):
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                raise ValueError
            return dt.timestamp()
        start, end = instant(data["start"]), instant(data["end"])
    else:
        minutes = data["minutes"]
        if type(minutes) is not int or not 1 <= minutes <= 31*1440:
            raise ValueError
        start, end = now, now + 60*minutes
    if not (now-60 <= start < end <= now+62*86400 and now < end and end-start <= 31*86400):
        raise ValueError
    return start, end


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def digest(*values):
    return hashlib.sha256(json.dumps(values, default=str, sort_keys=True).encode()).hexdigest()


def role_stamp(r):
    return digest(r.id, r.created_at, r.team_id, r.template_key, r.account_id, r.model_id,
                  r.provider_id, r.permissions, r.allowed_tools, r.system_prompt, r.budget_limit, r.version)


def identity(p, a, m):
    if (not p or not a or not m or not p.enabled or p.is_mock or a.credential_ref or
            (p.kind, a.auth_mode) not in {("workbuddy","cli_login"), ("codex","chatgpt_login")} or
            a.status != "active" or not m.available or a.provider_id != p.id or m.provider_id != p.id or
            any(k not in {"timeout_seconds","permission_mode","effort","reasoning_level","sandbox_mode"}
                for k in (p.config or {})) or set(a.config or {}) - {"_quota_alert"} or
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}", m.model_key)):
        raise PermissionError
    return digest(a.id, a.created_at, p.id, p.created_at, p.config, a.auth_mode, m.id, m.model_key)


class Lease:
    def __init__(self, data, valid):
        self.valid = valid
        self.tasks = data["taskLimit"]
        self.calls = data["requestLimit"]
        if (data["mode"] == "read" or type(self.tasks) is not int or type(self.calls) is not int
                or not 1 <= self.tasks <= 10 or not 2 <= self.calls <= 20):
            raise ValueError
        self.roles, self.drafts, self.started = {}, {}, {}
        self.used = set()

    async def bind(self, db, teams, accounts):
        for r in await db.scalars(select(Role).where(Role.team_id.in_(teams))):
            if r.template_key not in ("developer","reviewer") or r.account_id not in accounts:
                continue
            p = await db.get(Provider, r.provider_id)
            if not p or (r.template_key == "developer" and p.kind != "workbuddy"):
                continue
            a = await db.get(Account, r.account_id)
            m = await db.get(ModelRecord, r.model_id) if r.model_id else None
            self.roles[r.id] = (role_stamp(r), identity(p,a,m))
        for tid in teams:
            for k in ("developer","reviewer"):
                ids = list(await db.scalars(select(Role.id).where(Role.team_id == tid, Role.template_key == k)))
                if len(ids) != 1 or ids[0] not in self.roles:
                    raise PermissionError

    async def verify(self, db, task, project, engine):
        require(self.valid() and project.status == "active" and project.team_id == task.team_id)
        require(task.allowed_paths == task.deliverables and len(task.allowed_paths) == 1
                and not (task.verify_commands or task.retry_count or task.max_retries or task.depends_on))
        path = task.allowed_paths[0]
        from ..dot_views import safe_name
        require(safe_name(path) and re.fullmatch(r"(src|docs|tests)/[a-zA-Z][a-zA-Z0-9_-]*\.(py|md|txt|ts|css)",path))
        root = Path(project.path)
        for directory in (root, root/".git", root/".quotaforge", root/".quotaforge"/"worktrees",
                          root/".quotaforge"/"worktrees"/f"task-{task.id}"):
            safe_path(directory)
        require(root.is_absolute() and root.resolve() == root and (root/".git").is_dir())
        for kind in ("developer","reviewer"):
            r = (await db.scalars(select(Role).where(Role.team_id == task.team_id, Role.template_key == kind))).one()
            require(r.id in self.roles and role_stamp(r) == self.roles[r.id][0])
            if kind == "developer":
                require(task.role_id == r.id and not runtime.task_denial(r, task))
            require(not any(t.startswith(("mcp:", "connector:", "skill:")) for t in r.allowed_tools or []))
            a = await db.get(Account, r.account_id)
            m = await db.get(ModelRecord, r.model_id)
            p = await db.get(Provider, r.provider_id)
            require(identity(p,a,m) == self.roles[r.id][1])
            require(not engine._quota_exhausted(a, await engine._quota(db,a)))
            require(not await engine._budget_block(db,task,a))
        require(self.drafts.get(task.id) == fingerprint(project,task))

    async def start(self, db, engine, task, project, args):
        from .dot_control import schedule
        pid, version = int(args[2]), args[3]
        require(self.valid() and task.plan_id == pid and task.id in self.drafts)
        plan = await db.get(Plan,pid)
        require(plan and plan.planner == "dot" and (plan.project_id,plan.team_id)==(project.id,task.team_id))
        if task.id in self.started:
            require(version == self.started[task.id])
            return dict(task=task.id, plan=pid, state=task.status, duplicate=True)
        require(plan.status == task.status == "draft" and self.tasks > 0 and self.calls >= 2
                and not (task.started_at or task.branch or task.worktree_path or task.session_id or task.base_commit))
        state = await schedule(db,engine,task,"schedule",args)
        require(len(state["nodes"]) == 1 and version == state["version"])
        require(not await db.scalar(select(TaskRun.id).where(TaskRun.task_id == task.id)))
        await self.verify(db,task,project,engine)
        head = await git_ops.rev_parse(project.path,project.base_branch)
        require(self.valid() and not (Path(project.path)/task.deliverables[0]).exists())
        plan.raw = {"delegated_dot": True}
        plan.status, plan.confirmed_at = "confirmed", utcnow()
        task.base_commit, task.status, task.status_detail = head, "pending", "Dot delegated execution"
        db.add(Approval(task_id=task.id, action="plan_confirm", actor="delegated_dot", note=version))
        await db.flush()
        require(self.valid())
        await db.commit()
        self.started[task.id] = version
        self.tasks -= 1
        self.calls -= 2
        engine.bus.publish("plan_update", {"plan_id":pid, "project_id":project.id})
        engine.notify()
        return dict(task=task.id, plan=pid, state="pending", duplicate=False)


def require(ok):
    if not ok:
        raise PermissionError("Dot execution outside owner scope")


def fingerprint(project,t):
    return digest(project.id,project.path,project.base_branch,project.created_at,project.team_id,
                  t.id,t.created_at,t.role_id,t.plan_id,t.title,t.description,t.goal,t.acceptance_criteria,
                  t.allowed_paths,t.deliverables,t.budget_limit)


async def check(db, engine, t, project):
    if not t.plan_id:
        return None
    plan = await db.get(Plan,t.plan_id)
    if not plan or plan.planner != "dot" or not (plan.raw or {}).get("delegated_dot"):
        return None
    lease = getattr(engine, "dot_lease", None)
    require(lease and t.id in lease.started and plan.status == "confirmed")
    await lease.verify(db,t,project,engine)
    return lease


async def restricted(engine, adapter, request, lease, output):
    """One CLI request per phase, no model file/shell tools. QF writes a new deliverable."""
    async def live():
        async with engine.sf() as db:
            task = await db.get(Task,request.task_id)
            project = await db.get(Project,request.project_id)
            require(task and task.status == ("running" if request.mode=="execute" else "auditing"))
            require(await check(db,engine,task,project) is lease)
    await live()
    phase = (request.task_id, request.mode)
    require(phase not in lease.used)
    lease.used.add(phase)
    with tempfile.TemporaryDirectory(prefix="qf-delegated-") as cwd:
        require(not request.context.get("mcp_config") and not request.context.get("skills"))
        req = replace(request, role_allowed_tools=[], role_permissions={}, worktree_path=cwd,
                      project_path=cwd, session_id=None, account_label="", context=dict(request.context))
        if req.mode == "execute":
            ws = Workspace(request)
            path = request.deliverables[0]
            require(not (ws.root/path).exists())
            req.description += " Return ONLY the complete new file as plain text. No tools or Markdown fences."
        require(lease.valid())
        async for event in adapter.start_task(req):
            require(lease.valid())
            yield event
        await live()
        if req.mode == "execute" and not output.get("error"):
            body = output.get("result_text","")
            require(body.strip() and not body.lstrip().startswith("```") and not (ws.root/path).exists())
            if path.endswith(".py"):
                compile(body,path,"exec",dont_inherit=True)
            require(lease.valid())
            ws.call("write_file", {"path":path,"content":body})
