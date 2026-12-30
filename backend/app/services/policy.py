"""Security policy enforcement layer.

``services.security_audit`` records *what happened*; this module decides *what is
allowed*. It is intentionally pure (no I/O) so every rule can be unit-tested:

* Source enable gating: only ``trusted_builtin`` / ``reviewed`` sources may be
  enabled. ``pending`` / ``unknown`` sources require an explicit, approved
  operation approval (``action="source.enable"``); ``disabled`` / ``risk``
  sources are hard-blocked regardless of approvals.
* Operation approvals: an approval only matches the exact action, target and
  scope it was granted for, and expires when ``expires_at`` has passed.
* Permission intersection: the effective permissions of a task are the
  intersection of what the role grants and what the source/extension requests;
  anything not granted is reported as a gap instead of being silently allowed.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from ..utils import utcnow

SOURCE_ENABLE_ALLOWED = ("trusted_builtin", "reviewed")
SOURCE_ENABLE_APPROVABLE = ("pending", "unknown")
SOURCE_ENABLE_BLOCKED = ("disabled", "risk")

APPROVAL_ACTIONS = ("source.enable", "mcp.enable", "extension.install", "tool.run")
APPROVAL_STATES = ("pending", "approved", "rejected", "expired")
APPROVAL_RISKS = ("low", "medium", "high")


def source_enable_decision(source: Any) -> dict[str, Any]:
    """Decide whether a trusted source may be enabled right now.

    Returns ``{allowed, requires_approval, code, reason}``. Pure function: it only
    looks at ``review_state`` and never trusts any client-supplied flag.
    """
    state = (getattr(source, "review_state", None) or "unknown").strip()
    if state in SOURCE_ENABLE_ALLOWED:
        return {
            "allowed": True,
            "requires_approval": False,
            "code": "ok",
            "reason": f"来源状态为 {state}，允许启用",
        }
    if state in SOURCE_ENABLE_APPROVABLE:
        return {
            "allowed": False,
            "requires_approval": True,
            "code": "approval_required",
            "reason": (
                f"来源状态为 {state}，尚未完成审核；需先审核通过，"
                "或取得针对该来源的有效操作审批（action=source.enable）"
            ),
        }
    if state == "disabled":
        return {
            "allowed": False,
            "requires_approval": False,
            "code": "source_disabled",
            "reason": "来源已禁用并锁定；需先解除锁定并重新审核后才能启用",
        }
    if state == "risk":
        return {
            "allowed": False,
            "requires_approval": False,
            "code": "source_risk",
            "reason": "来源存在未解决风险；需先解决风险并审核通过后才能启用",
        }
    return {
        "allowed": False,
        "requires_approval": True,
        "code": "approval_required",
        "reason": f"未知来源状态（{state}）；需审核通过或取得有效操作审批后才能启用",
    }


def approval_matches(
    approval: Any,
    action: str,
    target: str,
    scope: str = "global",
    now: datetime | None = None,
) -> bool:
    """True only when ``approval`` is an approved, unexpired grant for this exact request."""
    if approval is None:
        return False
    if (getattr(approval, "state", None) or "") != "approved":
        return False
    if (getattr(approval, "action", "") or "") != action:
        return False
    if (getattr(approval, "target", "") or "") != target:
        return False
    granted_scope = getattr(approval, "scope", None) or "global"
    if granted_scope not in ("global", scope):
        return False
    expires = getattr(approval, "expires_at", None)
    if expires is not None and expires <= (now or utcnow()):
        return False
    return True


def permission_gaps(granted: list[str] | None, required: list[str] | None) -> list[str]:
    """Permissions in ``required`` that are not covered by ``granted``.

    Supports exact names, ``*`` (everything) and prefix wildcards such as ``files.*``.
    """
    granted_list = [str(g).strip() for g in (granted or []) if str(g).strip()]

    def _covered(req: str) -> bool:
        for g in granted_list:
            if g == "*" or g == req:
                return True
            if g.endswith(".*") and req.startswith(g[:-1]):
                return True
        return False

    ordered = list(dict.fromkeys(str(r).strip() for r in (required or []) if str(r).strip()))
    return [r for r in ordered if not _covered(r)]


def intersect_permissions(granted: list[str] | None, requested: list[str] | None) -> list[str]:
    """Effective permissions: requested entries that are also covered by ``granted``."""
    ordered = list(dict.fromkeys(str(r).strip() for r in (requested or []) if str(r).strip()))
    missing = set(permission_gaps(granted, ordered))
    return [r for r in ordered if r not in missing]
