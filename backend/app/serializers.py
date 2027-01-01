"""JSON serializers (explicit, never expose credential material)."""
from __future__ import annotations

from typing import Any

from .utils import iso


def provider_to_dict(p: Any, capabilities: dict | None = None, models: list | None = None,
                     account_count: int | None = None) -> dict:
    return {
        "id": p.id,
        "kind": p.kind,
        "name": p.name,
        "display_name": p.display_name,
        "enabled": p.enabled,
        "is_mock": p.is_mock,
        "config": p.config or {},
        "status": p.status,
        "status_detail": p.status_detail,
        "capabilities": capabilities,
        "models": models,
        "account_count": account_count,
        "created_at": iso(p.created_at),
        "updated_at": iso(p.updated_at),
    }


def model_to_dict(m: Any) -> dict:
    return {
        "id": m.id,
        "provider_id": m.provider_id,
        "model_key": m.model_key,
        "display_name": m.display_name,
        "context_window": m.context_window,
        "reasoning_levels": m.reasoning_levels or [],
        "supports_tools": m.supports_tools,
        "capabilities": m.capabilities or [],
        "available": m.available,
        "source": m.source,
        "discovered_at": iso(m.discovered_at),
    }


def account_to_dict(a: Any, provider: Any = None, quota: dict | None = None) -> dict:
    return {
        "id": a.id,
        "provider_id": a.provider_id,
        "provider_name": provider.display_name if provider is not None else None,
        "provider_kind": provider.kind if provider is not None else None,
        "is_mock": provider.is_mock if provider is not None else False,
        "label": a.label,
        "external_id": a.external_id,
        "auth_mode": a.auth_mode,
        "has_credential": bool(a.credential_ref),
        "credential_backend": (a.credential_ref.split(":", 1)[0] if a.credential_ref else None),
        "status": a.status,
        "status_detail": a.status_detail,
        "quota_type": a.quota_type,
        "quota": quota,
        "max_concurrency": a.max_concurrency,
        "config": a.config or {},
        "created_at": iso(a.created_at),
        "updated_at": iso(a.updated_at),
    }


def role_to_dict(r: Any, provider: Any = None, account: Any = None, model: Any = None) -> dict:
    return {
        "id": r.id,
        "team_id": r.team_id,
        "template_key": r.template_key,
        "name": r.name,
        "title": r.title,
        "description": r.description,
        "system_prompt": r.system_prompt,
        "provider_id": r.provider_id,
        "account_id": r.account_id,
        "model_id": r.model_id,
        "provider_name": provider.display_name if provider is not None else None,
        "provider_kind": provider.kind if provider is not None else None,
        "is_mock": bool(provider.is_mock) if provider is not None else False,
        "account_label": account.label if account is not None else None,
        "account_status": account.status if account is not None else None,
        "model_key": model.model_key if model is not None else None,
        "model_name": model.display_name if model is not None else None,
        "reasoning_level": r.reasoning_level,
        "allowed_tools": r.allowed_tools or [],
        "permissions": r.permissions or {},
        "budget_limit": r.budget_limit,
        "max_concurrency": r.max_concurrency,
        "is_builtin": r.is_builtin,
        "version": r.version,
        "bound": bool(r.provider_id and r.account_id and r.model_id),
        "created_at": iso(r.created_at),
        "updated_at": iso(r.updated_at),
    }


def team_to_dict(t: Any, roles: list[dict] | None = None) -> dict:
    return {
        "id": t.id,
        "name": t.name,
        "description": t.description,
        "roles": roles if roles is not None else [],
        "role_count": len(roles) if roles is not None else None,
        "archived": getattr(t, "archived_at", None) is not None,
        "archived_at": iso(getattr(t, "archived_at", None)),
        "revision": getattr(t, "revision", 1),
        "created_at": iso(t.created_at),
        "updated_at": iso(t.updated_at),
    }


def project_to_dict(p: Any, team_name: str | None = None, counts: dict | None = None) -> dict:
    return {
        "id": p.id,
        "name": p.name,
        "path": p.path,
        "description": p.description,
        "base_branch": p.base_branch,
        "base_commit": p.base_commit,
        "team_id": p.team_id,
        "team_name": team_name,
        "source": p.source,
        "code_dir": p.code_dir,
        "art_dir": p.art_dir,
        "test_command": p.test_command,
        "status": p.status,
        "counts": counts or {},
        "created_at": iso(p.created_at),
        "updated_at": iso(p.updated_at),
    }


def task_to_dict(t: Any, role: Any = None, project: Any = None, account: Any = None,
                 model: Any = None, extras: dict | None = None) -> dict:
    data = {
        "id": t.id,
        "key": f"T-{t.id}",
        "project_id": t.project_id,
        "project_name": project.name if project is not None else None,
        "team_id": t.team_id,
        "plan_id": t.plan_id,
        "title": t.title,
        "description": t.description,
        "goal": t.goal,
        "acceptance_criteria": t.acceptance_criteria or [],
        "role_id": t.role_id,
        "role_hint": t.role_hint,
        "role_name": role.name if role is not None else None,
        "role_template_key": role.template_key if role is not None else t.role_hint,
        "role_title": role.title if role is not None else None,
        "depends_on": t.depends_on or [],
        "allowed_paths": t.allowed_paths or [],
        "deliverables": t.deliverables or [],
        "verify_commands": t.verify_commands or [],
        "budget_limit": t.budget_limit,
        "max_retries": t.max_retries,
        "retry_count": t.retry_count,
        "status": t.status,
        "status_detail": t.status_detail,
        "error_code": t.error_code,
        "priority": t.priority,
        "order_index": t.order_index,
        "assigned_account_id": t.assigned_account_id,
        "assigned_account_label": account.label if account is not None else None,
        "assigned_model_id": t.assigned_model_id,
        "assigned_model_key": model.model_key if model is not None else None,
        "base_commit": t.base_commit,
        "branch": t.branch,
        "worktree_path": t.worktree_path,
        "session_id": t.session_id,
        "summary": t.summary,
        "test_report": t.test_report or {},
        "audit_report": t.audit_report or {},
        "feedback": t.feedback or [],
        "diff_stat": t.diff_stat or {},
        "execution_plan": t.execution_plan or {},
        "revision": getattr(t, "revision", 1) or 1,
        "approved_at": iso(t.approved_at),
        "merged_at": iso(t.merged_at),
        "merge_commit": t.merge_commit,
        "started_at": iso(t.started_at),
        "finished_at": iso(t.finished_at),
        "created_at": iso(t.created_at),
        "updated_at": iso(t.updated_at),
    }
    if extras:
        data.update(extras)
    return data


def plan_to_dict(p: Any, tasks: list[dict] | None = None, project: Any = None) -> dict:
    return {
        "id": p.id,
        "project_id": p.project_id,
        "project_name": project.name if project is not None else None,
        "team_id": p.team_id,
        "requirement": p.requirement,
        "summary": p.summary,
        "status": p.status,
        "planner": p.planner,
        "warnings": (p.raw or {}).get("warnings", []),
        "tasks": tasks or [],
        "task_count": len(tasks) if tasks is not None else None,
        "confirmed_at": iso(p.confirmed_at),
        "created_at": iso(p.created_at),
        "updated_at": iso(p.updated_at),
    }


def event_to_dict(e: Any) -> dict:
    return {
        "id": e.id,
        "task_id": e.task_id,
        "project_id": e.project_id,
        "run_id": e.run_id,
        "ts": iso(e.ts),
        "type": e.type,
        "level": e.level,
        "message": e.message,
        "payload": e.payload or {},
    }


def run_to_dict(r: Any) -> dict:
    return {
        "id": r.id,
        "task_id": r.task_id,
        "attempt": r.attempt,
        "phase": r.phase,
        "status": r.status,
        "role_id": r.role_id,
        "account_id": r.account_id,
        "model_id": r.model_id,
        "session_id": r.session_id,
        "branch": r.branch,
        "started_at": iso(r.started_at),
        "finished_at": iso(r.finished_at),
        "summary": r.summary,
        "error": r.error,
        "error_code": r.error_code,
        "usage": r.usage or {},
        "tests": r.tests or {},
        "audit": r.audit or {},
        "diff": r.diff or "",
    }


def artifact_to_dict(a: Any) -> dict:
    return {
        "id": a.id,
        "project_id": a.project_id,
        "task_id": a.task_id,
        "kind": a.kind,
        "path": a.path,
        "sha256": a.sha256,
        "size": a.size,
        "version": a.version,
        "meta": a.meta or {},
        "created_at": iso(a.created_at),
    }


def usage_to_dict(u: Any) -> dict:
    return {
        "id": u.id,
        "project_id": u.project_id,
        "task_id": u.task_id,
        "run_id": u.run_id,
        "provider_id": u.provider_id,
        "account_id": u.account_id,
        "model_id": u.model_id,
        "role_id": u.role_id,
        "tokens_in": u.tokens_in,
        "tokens_out": u.tokens_out,
        "credits": u.credits,
        "cost_usd": u.cost_usd,
        "unit": u.unit,
        "source": u.source,
        "is_estimated": u.is_estimated,
        "note": u.note,
        "recorded_at": iso(u.recorded_at),
    }
