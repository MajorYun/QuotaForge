"""Provider conversation isolation (SessionBinding, P1-02).

A binding is keyed by project, task chain, purpose, role permission digest,
provider/account/model and worktree base. Same trusted scope reuses the
provider session; identity change, permission shrink, model/account change or
sensitive review isolates into a new session. Old sessions are never deleted
and a failed resume keeps the old mapping as evidence.
"""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import SessionBinding
from ..utils import utcnow

SENSITIVE_PURPOSES = ("security", "review")


def permission_digest(role) -> str:
    perms = getattr(role, "permissions", None) or {}
    tools = sorted(str(t) for t in (getattr(role, "allowed_tools", None) or []))
    payload = {"permissions": perms, "allowed_tools": tools,
               "reasoning_level": getattr(role, "reasoning_level", "") or ""}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def signature_of(*, project_id: int, chain_id: str, purpose: str, role, provider_id, account_id,
                 model_key: str) -> dict:
    return {
        "projectId": int(project_id), "chainId": chain_id or "", "purpose": purpose,
        "roleId": getattr(role, "id", None), "permissionDigest": permission_digest(role),
        "providerId": provider_id, "accountId": account_id, "modelKey": model_key or "",
    }


def _changed_fields(old: SessionBinding, sig: dict) -> list[str]:
    changed: list[str] = []
    if old.role_id != sig["roleId"]:
        changed.append("role")
    if old.permission_digest != sig["permissionDigest"]:
        changed.append("permission")
    if old.provider_id != sig["providerId"]:
        changed.append("provider")
    if old.account_id != sig["accountId"]:
        changed.append("account")
    if (old.model_key or "") != sig["modelKey"]:
        changed.append("model")
    return changed


def view(row: SessionBinding) -> dict:
    from ..utils import iso

    return {
        "id": row.id, "projectId": row.project_id, "taskId": row.task_id, "chainId": row.chain_id,
        "purpose": row.purpose, "roleId": row.role_id, "permissionDigest": row.permission_digest,
        "providerId": row.provider_id, "accountId": row.account_id, "modelKey": row.model_key,
        "worktreeBase": row.worktree_base, "providerSessionId": row.provider_session_id,
        "status": row.status, "decision": row.decision, "reason": row.reason, "runId": row.run_id,
        "createdAt": iso(row.created_at), "updatedAt": iso(row.updated_at),
    }


async def resolve_binding(db: AsyncSession, *, project_id: int, task_id: int | None = None,
                          chain_id: str = "", purpose: str = "execute", role, provider_id=None,
                          account_id=None, model_key: str = "", base_commit: str = "",
                          candidate_session_id: str | None = None, run_id: int | None = None,
                          compress: bool = False) -> dict:
    """Decide reuse / new / isolate / compress and persist the binding row."""
    purpose = purpose or "execute"
    chain_id = chain_id or (f"task:{task_id}" if task_id else f"project:{project_id}")
    sig = signature_of(project_id=project_id, chain_id=chain_id, purpose=purpose, role=role,
                       provider_id=provider_id, account_id=account_id, model_key=model_key)
    active = await db.scalar(
        select(SessionBinding).where(
            SessionBinding.project_id == int(project_id), SessionBinding.chain_id == chain_id,
            SessionBinding.purpose == purpose, SessionBinding.status == "active",
        ).order_by(SessionBinding.id.desc()).limit(1)
    )
    decision = "new"
    reason = "no_previous_session"
    session_id = candidate_session_id
    if purpose in SENSITIVE_PURPOSES and active is not None:
        # Sensitive review always uses an isolated context even on the same chain.
        active.status = "retired"
        active.reason = "sensitive_review_isolated"
        active.updated_at = utcnow()
        decision, reason, session_id = "isolate", "sensitive_review_isolated", None
    elif active is not None:
        changed = _changed_fields(active, sig)
        base_changed = bool(base_commit and active.worktree_base and active.worktree_base != base_commit)
        if changed:
            active.status = "retired"
            active.reason = "signature_changed:" + ",".join(changed)
            active.updated_at = utcnow()
            decision, reason, session_id = "isolate", "changed:" + ",".join(changed), None
        elif base_changed and purpose == "execute":
            active.status = "retired"
            active.reason = "worktree_base_changed"
            active.updated_at = utcnow()
            decision, reason, session_id = "isolate", "worktree_base_changed", None
        else:
            decision = "compress" if compress else "reuse"
            reason = "context_compressed" if compress else "same_trusted_scope"
            session_id = candidate_session_id or active.provider_session_id
            if session_id:
                active.provider_session_id = session_id
    if decision in ("reuse", "compress") and active is not None:
        active.run_id = run_id if run_id is not None else active.run_id
        active.worktree_base = base_commit or active.worktree_base
        active.updated_at = utcnow()
        await db.flush()
        return {"bindingId": active.id, "decision": decision, "reason": reason,
                "sessionId": session_id, "reused": True, "signature": sig,
                "signatureDigest": hashlib.sha256(json.dumps(sig, sort_keys=True).encode()).hexdigest()}
    row = SessionBinding(
        project_id=int(project_id), task_id=task_id, chain_id=chain_id, purpose=purpose,
        role_id=getattr(role, "id", None), permission_digest=sig["permissionDigest"],
        provider_id=provider_id, account_id=account_id, model_key=model_key,
        worktree_base=base_commit or "", provider_session_id=session_id,
        status="active", decision=decision, reason=reason, run_id=run_id,
    )
    db.add(row)
    await db.flush()
    return {"bindingId": row.id, "decision": decision, "reason": reason,
            "sessionId": session_id, "reused": False, "signature": sig,
            "signatureDigest": hashlib.sha256(json.dumps(sig, sort_keys=True).encode()).hexdigest()}


async def mark_resume_failed(db: AsyncSession, binding_id: int, reason: str = "") -> dict | None:
    """Keep the old provider session mapping and record the failed resume."""
    row = await db.get(SessionBinding, binding_id)
    if row is None:
        return None
    row.reason = f"resume_failed_keep_old:{reason}"[:200]
    row.decision = "resume_failed"
    row.updated_at = utcnow()
    await db.flush()
    return view(row)


async def list_bindings(db: AsyncSession, task_id: int | None = None, project_id: int | None = None) -> list[dict]:
    stmt = select(SessionBinding).order_by(SessionBinding.id.desc()).limit(100)
    if task_id is not None:
        stmt = stmt.where(SessionBinding.task_id == task_id)
    if project_id is not None:
        stmt = stmt.where(SessionBinding.project_id == project_id)
    rows = (await db.execute(stmt)).scalars().all()
    return [view(r) for r in rows]
