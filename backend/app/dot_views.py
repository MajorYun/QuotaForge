"""Positive projections for the local Dot bridge. No transport or model calls."""
import hashlib
import re
from types import SimpleNamespace

from sqlalchemy import select

from .models import (Account, Approval, Artifact, ModelRecord, Provider, QuotaBlock,
                     Role, MCPServer, ConnectorRecord, TaskEvent, TaskRun, UsageRecord)
from .secrets_store import redact
from .utils import iso
from .services.bridge_evidence import audit_details, tool_metadata
from .services.audit_diagnostics import public_error
from .services.worktree import path_allowed


def tag(value):
    if (isinstance(value, str) and len(value) <= 64 and re.fullmatch(r"[A-Za-z0-9_./:-]{1,64}", value)
            and redact(value) == value and not re.search(r"(?i)sk-|bearer|cookie|password|secret|token|authorization", value)):
        return value
    return None


def number(value):
    return value if type(value) in (int, float) else None


async def team_view(db, op, pid, tid, accounts):
    roles = (await db.scalars(select(Role).where(Role.team_id == tid))).all()
    if op == "roles":
        return [dict(id=r.id, role=tag(r.template_key), version=r.version,
                     tools=len(r.allowed_tools or []), bound=bool(r.account_id and r.model_id))
                for r in roles]
    if op == "skills":
        from .services.runtime import skill_context
        result = []
        for role in roles:
            tools = role.allowed_tools or []
            bound = [v for v in tools if v.startswith("skill:")]
            ready = await db.run_sync(lambda session: len(skill_context(session.connection(), role, pid))) if bound else 0
            links = []
            for ref in tools:
                if not ref.startswith(("connector:", "mcp:")):
                    continue
                kind, name = ref.split(":")[:2]
                model, field = ((MCPServer, MCPServer.name) if kind == "mcp"
                                else (ConnectorRecord, ConnectorRecord.kind))
                row = (await db.execute(select(model.status, model.last_checked_at).where(field == name))).first()
                links.append(dict(kind=kind, status=tag(row.status) if row else None,
                                  checked=iso(row.last_checked_at) if row else None))
            result.append(dict(role=role.id, bound=len(bound), loadable=ready, links=links))
        return result
    if not accounts:
        raise PermissionError
    rows = []
    for r in roles:
        if r.account_id not in accounts:
            continue
        a = await db.get(Account, r.account_id)
        if not a or (a.provider_id, a.created_at) != accounts[r.account_id]:
            raise PermissionError
        provider = await db.get(Provider, a.provider_id)
        model = await db.get(ModelRecord, r.model_id) if r.model_id else None
        if model and model.provider_id != a.provider_id:
            continue
        quotas = await db.scalars(select(QuotaBlock).where(QuotaBlock.account_id == a.id))
        rows.append(dict(role=r.id, account=a.id, platform=tag(provider.kind), mock=provider.is_mock,
                         status=tag(a.status), model=tag(model.model_key) if model else None,
                         available=model.available if model else None,
                         quotas=[dict(kind=tag(q.kind), unit=tag(q.unit), source=tag(q.source),
                                      remaining=number(q.remaining_value), percent=number(q.remaining_percent),
                                      minutes=q.window_minutes, reset=iso(q.resets_at), at=iso(q.updated_at),
                                      estimated=q.is_estimated, simulated=q.is_simulated) for q in quotas]))
    return rows


def safe_name(path):
    return (isinstance(path, str) and len(path) <= 180
            and re.fullmatch(r"(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+\.(py|ts|tsx|js|css|md|txt|rs|go|html)", path)
            and not re.search("(?i)token|secret|password|cookie|credential|private|key|auth|config|login|session|env", path)
            and redact(path) == path)


async def task_view(db, task, project, op, args, accounts, shares, *, details=False):
    pid, t = project.id, task.id
    if op == "events":
        cursor = int(args[2]) if len(args) > 2 else 0
        events = await db.scalars(select(TaskEvent).where(
            TaskEvent.project_id == pid, TaskEvent.task_id == t, TaskEvent.id > cursor
        ).order_by(TaskEvent.id).limit(50))
        return [dict(id=e.id, at=iso(e.ts), run=e.run_id, type=tag(e.type), level=tag(e.level), **(tool_metadata(e) if details else {})) for e in events]
    if op == "usage":
        if not accounts:
            raise PermissionError
        rows = await db.scalars(select(UsageRecord).where(
            UsageRecord.project_id == pid, UsageRecord.task_id == t,
            UsageRecord.account_id.in_(list(accounts))).order_by(UsageRecord.id.desc()).limit(100))
        result = []
        rows = list(rows)
        usage_events = {}
        if details and rows:
            events = await db.scalars(select(TaskEvent).where(TaskEvent.project_id == pid, TaskEvent.task_id == t,
                TaskEvent.run_id.in_([u.run_id for u in rows]), TaskEvent.type == "usage")
                .order_by(TaskEvent.id.desc()).limit(200))
            for e in events:
                if isinstance(e.payload, dict) and type(e.payload.get("usage_record_id")) is int:
                    usage_events[e.payload["usage_record_id"], e.run_id] = e.payload
        for u in rows:
            account = await db.get(Account, u.account_id)
            if not account or (u.provider_id, account.created_at) != accounts[u.account_id]:
                continue
            extra = {}
            if details:
                extra["run"] = u.run_id
                extra["basis"] = "estimated" if u.is_estimated else "reported" if u.source == "provider_reported" else "unknown"
                data = usage_events.get((u.id, u.run_id), {})
                extra["metrics"] = {k: data[k] if type(data.get(k)) is int and 0 <= data[k] < 2**53 else None
                    for k in ("cached_input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "context_window", "thread_total")}
            result.append(dict(**extra, account=u.account_id, unit=tag(u.unit), source=tag(u.source),
                               tokens_in=u.tokens_in, tokens_out=u.tokens_out, credits=u.credits if not details or data.get("credits_reported") is True else None,
                               usd=u.cost_usd, estimated=u.is_estimated, at=iso(u.recorded_at)))
        return result
    if op == "evidence":
        tests, audit = task.test_report or {}, task.audit_report or {}
        approvals = await db.scalars(select(Approval).where(Approval.task_id == t).order_by(Approval.id.desc()).limit(50))
        runs = await db.scalars(select(TaskRun).where(TaskRun.task_id == t).order_by(TaskRun.id.desc()).limit(50))
        artifacts = await db.scalars(select(Artifact).where(Artifact.project_id == pid, Artifact.task_id == t).limit(100))
        return dict(diff={key: number((task.diff_stat or {}).get(key))
                          for key in ("files", "insertions", "deletions")},
                    passed=tests.get("passed") if type(tests.get("passed")) is bool else None,
                    verified_real_commands=tests.get("verified_real_commands") is True,
                    commands=len(tests.get("commands") or []), verdict=tag(audit.get("verdict")),
                    issues=len(audit.get("issues") or []), **(audit_details(task) if details else {}),
                    approvals=[dict(action=tag(a.action), at=iso(a.created_at)) for a in approvals],
                    runs=[dict(id=r.id, phase=tag(r.phase), status=tag(r.status),
                               **({"errorCode": public_error(r.error_code)["code"],
                                   "errorMessage": public_error(r.error_code)["message"]}
                                  if details and r.phase in ("audit","security") and r.error_code else {})) for r in runs],
                    artifacts=[dict(id=a.id, path=a.path, size=a.size, version=a.version)
                               for a in artifacts if safe_name(a.path) and path_allowed(a.path, task.allowed_paths or [])])
    path = args[2]
    if not safe_name(path) or path not in (task.deliverables or []) or not path_allowed(path, task.allowed_paths or []):
        raise PermissionError
    if op == "file":
        from .providers.workspace_tools import Workspace
        ws = Workspace(SimpleNamespace(worktree_path=task.worktree_path, project_path=project.path,
                                       mode="execute", task_id=t, allowed_paths=task.allowed_paths,
                                       role_permissions={}, role_allowed_tools=["read_files"]))
        content = ws.call("read_file", {"path": path})
        if content == "not found" or len(content) >= 12000:
            raise PermissionError
    elif op == "diff":
        from .services.worktree import normalize_allowed
        if not path_allowed(path, normalize_allowed(task.allowed_paths)):
            raise PermissionError
        run = await db.scalar(select(TaskRun).where(TaskRun.task_id == t, TaskRun.phase == "execute")
                              .order_by(TaskRun.id.desc()).limit(1))
        chunks = re.split(r"(?m)(?=^diff --git )", (run.diff or "") if run else "")
        content = next((c for c in chunks if c.startswith(f"diff --git a/{path} b/{path}\n")), "")
        if not content or len(content) > 12000 or "rename from " in content or "copy from " in content:
            raise PermissionError
    else:
        raise PermissionError
    digest = hashlib.sha256(content.encode()).hexdigest()
    if (f"{op}:{pid}:{t}:{path}:{digest}" not in shares or redact(content) != content
            or re.search(r"(?i)bearer |cookie|password|PRIVATE KEY|api[_-]?key|[\w.+-]+@[\w.-]+", content)):
        raise PermissionError
    return dict(path=path, sha256=digest, content=content)
