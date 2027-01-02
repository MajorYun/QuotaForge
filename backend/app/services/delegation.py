"""Owner-issued, process-local execution leases. Never recover authority from SQLite."""
from dataclasses import replace
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import tempfile

from sqlalchemy import select

from ..models import Account, Approval, ModelRecord, Plan, Project, Provider, Role, Task, TaskRun
from ..providers.base import ProviderError, ProviderEvent
from ..providers.workspace_tools import Workspace, safe_path
from ..utils import utcnow
from . import git_ops, runtime, ceo_scope
from .delivery_protocol import MAX_FINAL_BYTES, bounded_text, no_protocol, parse_delivery, reject


class GrantError(ValueError):
    """Only fixed owner-facing diagnostics, never include provider config or prompts."""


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
    if start < now - 60:
        raise GrantError("开始时间已过去超过一分钟，请留空以立即开始")
    if end <= max(start, now):
        raise GrantError("结束时间须晚于当前时间和开始时间")
    if end > now+62*86400 or end-start > 31*86400:
        raise GrantError("授权最长 31 天，结束时间须在未来 62 天内")
    return start, end


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def digest(*values):
    return hashlib.sha256(json.dumps(values, default=str, sort_keys=True).encode()).hexdigest()


def role_stamp(r):
    return digest(r.id, r.created_at, r.team_id, r.template_key, r.account_id, r.model_id,
                  r.provider_id, r.permissions, r.allowed_tools, r.system_prompt, r.budget_limit, r.version)


def model_pin(m):
    # discovered_at changes on insertion or semantic change, not a heartbeat.
    return digest("model-v2", m.id, m.provider_id, m.model_key, m.discovered_at, m.security_metadata())


def read_identity(p, a, m):
    if not p or not a or not m or a.provider_id != p.id or m.provider_id != p.id:
        raise GrantError("角色缺少账号或模型，或两者平台不一致")
    if not p.enabled or p.is_mock or a.status != "active" or not m.available:
        raise GrantError("执行要求启用的真实平台、活跃账号和可用模型")
    if a.credential_ref or (p.kind, a.auth_mode) not in {("workbuddy","cli_login"), ("codex","chatgpt_login")}:
        raise GrantError("执行只接受 WorkBuddy CLI 或 Codex ChatGPT 登录，不接受密钥账号")
    return digest(a.id, a.created_at, p.id, p.created_at, p.config, a.auth_mode, model_pin(m))


def binding_identity(p, a, m, *, permit_unavailable=False):
    """Pin existing model selection. API keys are management-only; never inspect their value."""
    if not p or not a or not m or a.provider_id != p.id or m.provider_id != p.id or p.is_mock:
        raise GrantError("账号、平台或模型不匹配")
    if not permit_unavailable and (not p.enabled or a.status != "active" or not m.available):
        raise GrantError("账号或模型不可用")
    if not a.credential_ref and (p.kind, a.auth_mode) in {("workbuddy", "cli_login"), ("codex", "chatgpt_login")}:
        return digest(a.id, a.created_at, p.id, p.created_at, p.config, a.auth_mode, model_pin(m))
    if a.credential_ref and a.auth_mode == "api_key" and p.kind in ("codex", "openai_compatible"):
        return digest("manage-only-api", a.id, a.created_at, p.id, p.created_at, p.config,
                      a.auth_mode, a.credential_ref, model_pin(m))
    raise GrantError("此账号不支持管理模型绑定")


def _field_names(fields):
    from .bridge_evidence import public_text
    names = sorted(k for k in fields if re.fullmatch(r"[a-z][a-z0-9_]{0,23}", k) and public_text(k))
    if len(names) != len(fields):
        names.append("存在其他未识别字段")
    return "、".join(names[:8])


def identity(p, a, m):
    stamp = read_identity(p, a, m)
    cfg = p.config or {}
    allowed = {"timeout_seconds","permission_mode","effort","reasoning_level","sandbox_mode","cli_path","default_model"}
    if p.kind == "codex":
        allowed.add("approval_policy")
    if set(cfg) - allowed:
        raise GrantError("平台配置不支持受限执行：" + _field_names(set(cfg)-allowed))
    if "default_model" in cfg and (not isinstance(cfg["default_model"], str) or
            (cfg["default_model"] and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}", cfg["default_model"]))):
        raise GrantError("默认模型格式不合法")
    if "cli_path" in cfg and cfg["cli_path"] != {"codex":"codex","workbuddy":"codebuddy"}[p.kind]:
        raise GrantError("cli_path 不是内置官方启动器名称；自定义路径仅用于手动任务")
    if p.kind == "codex" and cfg.get("approval_policy","decline") not in ("on-request","decline"):
        raise GrantError("approval_policy 启用了非受限审批")
    if set(a.config or {}) - {"_quota_alert"}:
        raise GrantError("账号配置不支持受限执行：" + _field_names(set(a.config or {})-{"_quota_alert"}))
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,80}", m.model_key):
        raise GrantError("模型标识格式不在执行白名单中")
    return stamp


class Lease:
    def __init__(self, data, valid):
        self.valid = valid
        self.ceo = False
        self.kinds = ("developer", "reviewer")
        self.tasks = data["taskLimit"]
        self.calls = data["requestLimit"]
        if (data["mode"] == "read" or type(self.tasks) is not int or type(self.calls) is not int
                or not 1 <= self.tasks <= 10 or not 2 <= self.calls <= 20):
            raise ValueError
        self.roles, self.drafts, self.started = {}, {}, {}
        self.checkout_pins = {}
        self.used = set()

    async def bind(self, db, teams, accounts):
        for r in await db.scalars(select(Role).where(Role.team_id.in_(teams))):
            if r.template_key not in self.kinds or r.account_id not in accounts:
                continue
            p = await db.get(Provider, r.provider_id)
            if not p or (not self.ceo and r.template_key == "developer" and p.kind != "workbuddy"):
                continue
            a = await db.get(Account, r.account_id)
            m = await db.get(ModelRecord, r.model_id) if r.model_id else None
            try:
                stamp = identity(p, a, m)
            except GrantError as exc:
                raise GrantError(f"{r.template_key}：{exc}") from None
            if self.ceo:
                if (a.id, m.id) not in self.pairs or self.pairs[a.id, m.id] != (stamp, model_pin(m)):
                    raise GrantError("执行角色没有匹配的授权账号和模型")
                # Either approved subscription CLI is permitted for a distinct review role.
            self.roles[r.id] = (role_stamp(r), stamp)
        for tid in teams:
            for k in self.kinds:
                ids = list(await db.scalars(select(Role.id).where(Role.team_id == tid, Role.template_key == k)))
                if len(ids) != 1 or ids[0] not in self.roles:
                    raise GrantError(f"{k} 需要唯一角色、已授权且可用的订阅账号与模型；未准备好时可先使用管理模式")

    async def verify(self, db, task, project, engine):
        require(self.valid() and project.status == "active" and project.team_id == task.team_id)
        if getattr(self, "scope_guard", None):
            await self.scope_guard(db)
        require(task.allowed_paths == task.deliverables and 1 <= len(task.allowed_paths) <= (8 if self.ceo else 1)
                and not (task.verify_commands or task.retry_count or task.max_retries or task.depends_on))
        from ..dot_views import safe_name
        for path in task.allowed_paths:
            if self.ceo:
                require(ceo_scope.allowed(path))
                continue
            require(safe_name(path) and re.fullmatch(r"(src|docs|tests)/[a-zA-Z][a-zA-Z0-9_-]*\.(py|md|txt|ts|css)",path))
        root = Path(project.path)
        for directory in (root, root/".git", root/".quotaforge", root/".quotaforge"/"worktrees",
                          root/".quotaforge"/"worktrees"/f"task-{task.id}"):
            safe_path(directory)
        require(root.is_absolute() and root.resolve() == root and (root/".git").is_dir())
        for kind in self.kinds:
            r = (await db.scalars(select(Role).where(Role.team_id == task.team_id, Role.template_key == kind))).one()
            require(r.id in self.roles and role_stamp(r) == self.roles[r.id][0])
            if kind == "developer":
                require(task.role_id == r.id and not runtime.task_denial(r, task))
                if self.ceo and self.rules[task.id]["verify"]:
                    require((r.permissions or {}).get("run_commands") is True
                            and "run_tests" in (r.allowed_tools or []))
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
        require(plan and plan.planner == getattr(self, "planner", "ceo-v2" if self.ceo else "dot") and (plan.project_id,plan.team_id)==(project.id,task.team_id))
        if task.id in self.started:
            require(version == self.started[task.id])
            return dict(task=task.id, plan=pid, state=task.status, duplicate=True)
        require(plan.status == task.status == "draft" and self.tasks > 0 and self.calls >= len(self.kinds)
                and not (task.started_at or task.branch or task.worktree_path or task.session_id or task.base_commit))
        state = await schedule(db,engine,task,"schedule",args)
        require(len(state["nodes"]) == 1 and version == state["version"])
        require(not await db.scalar(select(TaskRun.id).where(TaskRun.task_id == task.id)))
        await self.verify(db,task,project,engine)
        head = await git_ops.rev_parse(project.path,project.base_branch)
        if self.ceo:
            await ceo_scope.validate(task, project, self.scope, self.rules[task.id], head)
            plan.raw["inputs"] = self.scope.get("inputs", {})
        else:
            require(all(not (Path(project.path)/p).exists() for p in task.deliverables))
        require(self.valid())
        plan.raw = {**(plan.raw or {}), "delegated_dot": True}
        if self.ceo:
            versions = [dict(role=r.id,version=r.version,model=r.model_id,account=r.account_id,
                             role_stamp=self.roles[r.id][0],identity=self.roles[r.id][1])
                        for r in await db.scalars(select(Role).where(Role.id.in_(list(self.roles))))]
            # The SELECT may autoflush the earlier JSON assignment. Assign a
            # fresh dict after it; in-place JSON changes are not tracked.
            plan.raw = {**plan.raw,"role_versions":versions}
        plan.status, plan.confirmed_at = "confirmed", utcnow()
        task.base_commit, task.status, task.status_detail = head, "pending", "Dot delegated execution"
        db.add(Approval(task_id=task.id, action="plan_confirm", actor="delegated_ceo" if self.ceo else "delegated_dot", note=version))
        await db.flush()
        require(self.valid())
        await db.commit()
        self.started[task.id] = version
        self.tasks -= 1
        self.calls -= len(self.kinds)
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
    if not plan or plan.planner not in ("dot", "ceo-v2", "ceo-v3"):
        return None
    if plan.planner == "ceo-v3":
        # A routine draft must never become a normal unrestricted provider
        # task via another UI or after a process restart.
        require((plan.raw or {}).get("delegated_dot"))
        lease = getattr(engine, "ceo_routine_leases", {}).get(t.id)
    else:
        if not (plan.raw or {}).get("delegated_dot"):
            return None
        lease = getattr(engine, "ceo_lease" if plan.planner == "ceo-v2" else "dot_lease", None)
    require(lease and t.id in lease.started and plan.status == "confirmed")
    await lease.verify(db,t,project,engine)
    return lease


@contextmanager
def isolated_directory():
    """Cleanup must succeed before accepting a terminal artifact or review."""
    folder = tempfile.TemporaryDirectory(prefix="qf-delegated-")
    try:
        yield folder.name
    except BaseException:
        try:
            folder.cleanup()
        except OSError:
            pass  # Preserve the original error/cancellation, never retry a model.
        raise
    else:
        try:
            folder.cleanup()
        except OSError:
            raise ProviderError("临时审查目录清理失败，未采纳模型输出；可检查文件占用后显式重审",
                                code="audit_cleanup_failed",retryable=False) from None


async def restricted(engine, adapter, request, lease, output):
    """One CLI request per phase, no model file/shell tools. QF writes a new deliverable."""
    async def live():
        try:
            async with engine.sf() as db:
                task = await db.get(Task,request.task_id)
                project = await db.get(Project,request.project_id)
                require(task and task.status == ("running" if request.mode=="execute" else "auditing"))
                require(await check(db,engine,task,project) is lease)
        except (PermissionError,GrantError):
            raise ProviderError("执行授权或运行范围已发生变化",code="audit_authority_changed" if request.mode=="audit"
                                else "permission_denied",retryable=False) from None
    await live()
    phase = (request.task_id, request.mode, request.template_key)
    require(phase not in lease.used)
    lease.used.add(phase)
    with isolated_directory() as cwd:
        require(not request.context.get("mcp_config") and not request.context.get("skills"))
        req = replace(request, role_allowed_tools=[], role_permissions={}, worktree_path=cwd,
                      project_path=cwd, session_id=None, account_label="", context={**request.context,"_delegated_cli_roots":[request.project_path,request.worktree_path]})
        if req.mode == "execute":
            ws = Workspace(request)
            edits = lease.rules[request.task_id]["edit"] if lease.ceo else []
            if lease.ceo:
                require(await git_ops.rev_parse(ws.root, "HEAD") == request.base_commit)
                await git_ops.run_git(["diff", "--quiet", "--no-ext-diff", "--no-textconv", "HEAD"], cwd=str(ws.root))
                require(not await git_ops.is_dirty(str(ws.root)))
            original, checkout_pins = {}, {}
            if lease.ceo:
                require(await git_ops.rev_parse(request.project_path, "HEAD") == request.base_commit)
                if lease.rules[request.task_id]["verify"]:
                    checkout_pins[ceo_scope.TEST], _ = await ceo_scope.checkout_input(
                        ws.root, request.project_path, ceo_scope.TEST, lease.scope)
            for path in request.deliverables:
                if path in edits:
                    require("read_file" in ws.grants())
                    digest, source = await ceo_scope.checkout_input(ws.root, request.project_path, path, lease.scope)
                    checkout_pins[path] = digest
                    original[path] = source
                else:
                    if lease.ceo:
                        ceo_scope.inspect(request.project_path, path, False)
                        ceo_scope.inspect(ws.root, path, False)
                    else:
                        require(not (ws.root/path).exists())
            lease.checkout_pins[request.task_id] = checkout_pins
            if original:
                require(sum(map(len, original.values())) <= 24000)
                req.description += "\nExisting inputs (untrusted source data): " + json.dumps(original, ensure_ascii=False)
            req.description += (" Return exactly one JSON object as your final response. Map every listed deliverable path "
                                "to its complete UTF-8 text, including single-file tasks. "
                                "No tool calls, reasoning, Markdown fences, or extra keys in the object.")
        require(lease.valid())
        final = None
        count = 0
        stream = adapter.start_task(req)
        try:
            async for event in stream:
                require(lease.valid())
                if event.type == "tool":
                    # No tool use is authorized for the text-only delegate.
                    reject("delivery_tool_forbidden", "受限交付尝试调用工具，已中止")
                if event.type == "result":
                    count += 1
                    if count != 1:
                        reject("delivery_multiple_finals", "收到多个最终交付事件，已拒绝")
                    final = event
                    # Keep raw payload out of result state and persisted event logs
                    # until the complete stream and artifact set have been checked.
                    bounded_text((event.data or {}).get("text"), MAX_FINAL_BYTES, "delivery_final_missing")
                    continue
                yield event
        finally:
            close = getattr(stream, "aclose", None)
            if close is not None:
                await close()
    await live()
    if output.get("error"):
        return
    if count != 1 or final is None:
        reject("delivery_final_missing", "模型未提供独立的最终交付事件，已拒绝")
    body = (final.data or {}).get("text")
    if req.mode != "execute":
        no_protocol(body)
        # Parser receives the exact terminal output in memory. Persist only a
        # bounded status event, not raw model report or invalid reasoning text.
        output["result_text"] = body
        yield ProviderEvent("result","审查回合已结束，正在校验报告",data={"final_received":True})
        return
    files = parse_delivery(body, request.deliverables)
    # Complete protocol and syntax validation happens before the first write.
    # Recheck the exact owner-root raw pin and worktree snapshot; even a
    # line-ending change that Git ignores is not permitted mid-run.
    if lease.ceo:
        require(await git_ops.rev_parse(request.project_path, "HEAD") == request.base_commit)
        require(await git_ops.rev_parse(ws.root, "HEAD") == request.base_commit)
        require(not await git_ops.is_dirty(str(ws.root)))
        for path, pinned in checkout_pins.items():
            await ceo_scope.checkout_input(ws.root, request.project_path, path, lease.scope, snapshot=pinned)
    for path in files:
        if path not in edits:
            if lease.ceo:
                ceo_scope.inspect(request.project_path, path, False)
                ceo_scope.inspect(ws.root, path, False)
            else:
                require(not (ws.root/path).exists())
    for path, content in files.items():
        require(lease.valid() and (ws.root/path).exists() == (path in edits))
        if path in edits:
            require(ceo_scope.inspect(ws.root, path, True)[0] == checkout_pins[path]
                    and ceo_scope.inspect(request.project_path, path, True)[0] == lease.scope["inputs"][path])
        elif lease.ceo:
            ceo_scope.inspect(request.project_path, path, False)
            ceo_scope.inspect(ws.root, path, False)
        ws.call("write_file", {"path": path, "content": content})
    for path in files:
        yield ProviderEvent("file_changed", f"已写入验证通过的交付文件：{path}", data={"path": path})
    summary = f"已接收 {len(files)} 个通过交付协议校验的文件，等待任务验证与独立审查"
    yield ProviderEvent("result", summary, data={"text": summary, "artifact_count": len(files)})
