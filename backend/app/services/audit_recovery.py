"""Explicit one-call recovery of a technical code-review failure.

The successful developer and security review runs remain immutable. An old
task may be recovered under a newly approved project grant, but every input,
role version, committed file and independent review must still match.
"""
from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from ..models import Account, Approval, Artifact, ModelRecord, Provider, ReviewDecision, Role, RoleVersion, RunSnapshot, TaskRun
from ..providers.workspace_tools import Workspace
from . import ceo_scope, git_ops, review
from .delegation import GrantError, fingerprint, role_stamp, binding_identity
from types import SimpleNamespace

TECHNICAL_FAILURES = frozenset({
    "provider_error", "timeout", "rate_limited", "auth_expired", "quota_exceeded",
    "delivery_final_missing", "delivery_multiple_finals", "delivery_invalid_json",
    "delivery_protocol_markup", "delivery_invalid_content", "delivery_size", "delivery_encoding",
    "audit_unparsable", "audit_stream_error", "audit_stream_closed", "audit_cleanup_failed",
    "audit_authority_changed", "audit_local_permission", "audit_interrupted", "audit_provider_failure", "audit_protocol_error",
    "codex_terminal_missing", "codex_terminal_invalid", "codex_final_missing", "codex_final_ambiguous",
    "unavailable", "capability_unavailable", "no_progress", "deadline", "guard_triggered",
})


def require(ok, message="原始交付、测试或独立审查已变化，无法仅重审"):
    if not ok:
        raise GrantError(message)


async def pinned_review(db, task, project, plan, *, recovery=False, queued=False):
    """Read and revalidate the exact commits and evidence. Never modify source."""
    require(plan and plan.planner == "ceo-v3" and (plan.raw or {}).get("delegated_dot")
            and plan.status == "confirmed" and plan.confirmed_at and plan.project_id == project.id
            and plan.team_id == task.team_id == project.team_id
            and plan.raw.get("fingerprint") == fingerprint(project, task))
    require(task.worktree_path and task.branch and task.base_commit and not task.merged_at)
    if recovery:
        require(task.status in (("failed","blocked","quota_exceeded","auditing") if queued else ("failed","blocked","quota_exceeded"))
                and (task.audit_report or {}).get("verdict") in ("unknown","unavailable"),
                "只允许对技术失败且已有独立安全预审的任务显式重审")
    runs = list(await db.scalars(select(TaskRun).where(TaskRun.task_id == task.id).order_by(TaskRun.id)))
    require(len(runs) >= 3 and [r.phase for r in runs[:2]] == ["execute", "security"]
            and all(r.phase == "audit" for r in runs[2:]))
    execution, security, *audits = runs
    require(execution.status == security.status == "succeeded"
            and (security.audit or {}).get("verdict") == "pass"
            and len({execution.role_id,security.role_id,audits[-1].role_id}) == 3)
    if recovery:
        require(all(r.status == "failed" and r.error_code in TECHNICAL_FAILURES for r in audits),
                "该审查已给出实质返工或阻断结论，须另行修复代码")
    else:
        require(audits[-1].status == "succeeded" and (audits[-1].audit or {}).get("verdict") == "pass"
                and all(r.status == "failed" and r.error_code in TECHNICAL_FAILURES for r in audits[:-1]))
    # Every extra run requires its own explicit authorization for the predecessor.
    approvals = list(await db.scalars(select(Approval).where(Approval.task_id == task.id,
                           Approval.action == "reaudit",Approval.actor == "delegated_ceo")))
    notes = {}
    for approval in approvals:
        try:
            note = json.loads(approval.note)
            notes[note["prior"]] = note
        except (TypeError, ValueError, KeyError):
            require(False)
    for previous, new in zip(audits, audits[1:]):
        note = notes.get(previous.id) or {}
        require(note.get("reviewer") == new.role_id and note.get("head") == (execution.tests or {}).get("reviewed_head")
                and note.get("base") == task.base_commit and previous.role_id == new.role_id)
    require(all(r.base_commit == task.base_commit and r.branch == task.branch
                and r.worktree_path == task.worktree_path for r in runs))
    versions = {v["role"]: v for v in (plan.raw or {}).get("role_versions",[]) if isinstance(v,dict) and "role" in v}
    for run in (execution,security,*audits):
        role = await db.get(Role,run.role_id)
        pin = versions.get(run.role_id) or {}
        require(role and role.team_id == task.team_id and role.account_id==run.account_id
                and role.model_id==run.model_id,"原始执行或审查角色绑定已改变，不能沿用旧证据")
        # RC.6 did not persist role_versions because JSON was mutated after
        # autoflush. Independently reconstruct only from the immutable role
        # version as of the original plan confirmation and the actual run snapshot.
        from ..api.teams import role_snapshot
        history=await db.scalar(select(RoleVersion).where(RoleVersion.role_id==role.id,
                                RoleVersion.created_at<=plan.confirmed_at).order_by(RoleVersion.version.desc()).limit(1))
        require(history and role.version==history.version and role_snapshot(role)==history.snapshot,
                "原始角色版本历史不可核对或已改变")
        snapshot=await db.scalar(select(RunSnapshot).where(RunSnapshot.run_id==run.id))
        a=await db.get(Account,run.account_id)
        m=await db.get(ModelRecord,run.model_id)
        p=await db.get(Provider,role.provider_id)
        require(snapshot and a and m and p and snapshot.role_id==role.id and snapshot.account_id==a.id
                and snapshot.provider_id==role.provider_id==a.provider_id==m.provider_id
                and snapshot.model_key==m.model_key and a.created_at<=plan.confirmed_at
                and p.created_at<=plan.confirmed_at,"原始账号、平台或模型记录已改变")
        if versions:
            require(role.version==pin.get("version") and role.account_id==pin.get("account")
                    and role.model_id==pin.get("model"))
            if "role_stamp" in pin:
                require(role_stamp(role)==pin["role_stamp"] and binding_identity(p,a,m,permit_unavailable=True)==pin.get("identity"))
    tests = execution.tests or {}
    head = tests.get("reviewed_head")
    checked = task.test_report or {}
    require(head and tests.get("passed") is True and tests.get("verified_real_commands") is True
            and tests.get("baseline") == task.base_commit and (tests.get("manifest") or {}).get("ok") is True
            and (tests.get("deliverables") or {}).get("ok") is True
            and all(checked.get(k) == v for k,v in tests.items())
            and checked.get("dual_review_required") is True and checked.get("dual_review_head") == head)
    commands = tests.get("commands") or []
    require(commands and all(r.get("passed") is True and type(r.get("exit_code")) is int
                            and r["exit_code"] == 0 for r in commands))
    rules = plan.raw.get("rules") or {}
    require(bool(rules.get("verify")) == (tests.get("functional_tests") == "passed"))
    # A new review of an existing artifact is authorized only when the
    # original owner-approved functional test profile actually passed.
    # A format-only initial review retains its existing behavior; its result
    # cannot be reused via this recovery route.
    if recovery or len(audits)>1:
        require(rules.get("verify")==[ceo_scope.PROFILE]
                and tests.get("functional_tests")=="passed"
                and tests.get("verification_kind")=="python-project"
                and any(r.get("command")==ceo_scope.COMMAND
                        and r.get("passed") is True and r.get("exit_code")==0
                        and type(r.get("exit_code")) is int for r in commands),
                "仅可重审原始固定功能测试已真实通过的交付；差异格式检查不足")
    ws = Workspace(SimpleNamespace(worktree_path=task.worktree_path,project_path=project.path,
                            mode="execute",task_id=task.id,allowed_paths=task.allowed_paths,
                            role_permissions={},role_allowed_tools=["read_files"]))
    require(await git_ops.rev_parse(project.path, project.base_branch) == task.base_commit
            and await git_ops.rev_parse(ws.root,"HEAD") == head
            and await git_ops.rev_parse(project.path,task.branch) == head
            and not await git_ops.is_dirty(str(ws.root)))
    if rules.get("verify"):
        # Legacy RC6 grants require exact byte pins; new EOL grants also prove
        # the one deterministic Git checkout representation of the test script.
        await ceo_scope.checkout_input(ws.root,project.path,ceo_scope.TEST,plan.raw["scope"])
    changed = await git_ops.changed_files(str(ws.root),task.base_commit)
    require(changed and set(changed)==set(tests.get("changed") or []) and set(changed)<=set(task.deliverables or []))
    for rel in changed:
        checksum,_ = ceo_scope.inspect(ws.root,rel,True)
        artifact = await db.scalar(select(Artifact).where(Artifact.task_id==task.id,Artifact.run_id==execution.id,
                                                           Artifact.path==rel).order_by(Artifact.id.desc()).limit(1))
        require(artifact and checksum==artifact.sha256)
    _, diff, _ = await git_ops.run_git(["diff","--no-ext-diff","--no-textconv","--no-color",
                                      task.base_commit,head,"--"],cwd=str(ws.root))
    require(diff and len(diff)<=14000 and "Binary files " not in diff)
    for prior, kind in [(security,review.SECURITY_ROLE)] + ([] if recovery else [(audits[-1],review.CODE_ROLE)]):
        decision = await db.scalar(select(ReviewDecision).where(ReviewDecision.task_id==task.id,
                                   ReviewDecision.run_id==prior.id,ReviewDecision.reviewer_role==kind)
                                   .order_by(ReviewDecision.id.desc()).limit(1))
        require(decision and decision.decision=="pass" and decision.head_sha==head
                and decision.base_sha==task.base_commit and decision.diff_digest==review.diff_digest(diff)
                and decision.reviewer_role_id==prior.role_id and decision.executor_role_id==execution.role_id)
    return execution, security, audits[-1], head, diff, checked
