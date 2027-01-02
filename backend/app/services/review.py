"""Independent dual review with digest-bound reports (P1-04).

A passing review must be evidence-bound: reviewer identity, role, base/head
commit, diff digest, executed checks and findings. Missing evidence, stale
versions, unparsable output or a reviewer that collides with the author (or
with the other reviewer) can never pass. Legacy ``{verdict,summary,issues}``
audit output is still parsed for compatibility but is recorded as
``legacyFormat=True`` with engine-computed base/head/diff bindings instead of
claiming a full independent report.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Evidence, ReviewDecision
from ..utils import iso, utcnow
from .worktree import normalize_rel

CODE_ROLE = "code_review"
SECURITY_ROLE = "security_review"
DECISIONS = ("pass", "changes_requested", "blocked")
SEVERITIES = ("critical", "major", "minor", "info")
REPORT_KEYS = ("reviewer", "role", "baseSha", "headSha", "diffDigest", "checks", "findings", "decision")
REQUIRED_KEYS = tuple(REPORT_KEYS)


def diff_digest(diff: str) -> str:
    return hashlib.sha256((diff or "").encode("utf8")).hexdigest()


def dual_review_required(task_type: str = "", risk: str = "", *, governance: bool = False) -> bool:
    """Development / governance / high-risk changes require security pre-review then code review."""
    if governance:
        return True
    kind = (task_type or "").strip().lower()
    level = (risk or "").strip().lower()
    return kind in ("development", "governance") or level in ("high", "critical")


def _parse(text: Any) -> tuple[dict | None, str]:
    if isinstance(text, dict):
        return text, ""
    if not isinstance(text, str) or not text.strip() or len(text) > 65536:
        return None, "unparsable"
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None, "unparsable"
    try:
        data = json.loads(text[start:end + 1])
    except (ValueError, RecursionError):
        return None, "unparsable"
    if not isinstance(data, dict):
        return None, "unparsable"
    return data, ""


def is_new_format(data: Any) -> bool:
    return isinstance(data, dict) and any(key in data for key in ("decision", "diffDigest", "baseSha", "headSha", "checks"))


def validate_report(report: Any, *, expected_role: str, base_sha: str = "", head_sha: str = "",
                    diff: str = "", executor_name: str = "", executor_role_id: int | None = None,
                    reviewer_role_id: int | None = None, reviewer_name_expected: str = "",
                    lead_reviewer_role_id: int | None = None, session_id: str | None = None,
                    executor_session_id: str | None = None) -> dict[str, Any]:
    """Validate a structured review report against the actual change set."""
    data, parse_error = _parse(report)
    errors: list[str] = []
    if data is None:
        return {"valid": False, "decision": "invalid", "errors": [parse_error or "unparsable"],
                "findings": [], "checks": [], "report": None}
    if not is_new_format(data):
        return {"valid": False, "decision": "invalid", "errors": ["legacy_format"],
                "findings": [], "checks": [], "report": data}
    missing = [key for key in REQUIRED_KEYS if key not in data]
    for key in missing:
        errors.append(f"missing:{key}")
    role = str(data.get("role") or "")
    if role != expected_role:
        errors.append("role_mismatch")
    reviewer = str(data.get("reviewer") or "").strip()
    if not reviewer or len(reviewer) > 120:
        errors.append("reviewer_missing")
    base = str(data.get("baseSha") or "")
    head = str(data.get("headSha") or "")
    digest = str(data.get("diffDigest") or "")
    if not re.fullmatch(r"[0-9a-f]{7,64}", base):
        errors.append("invalid_base")
    if not re.fullmatch(r"[0-9a-f]{7,64}", head):
        errors.append("invalid_head")
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        errors.append("invalid_diff_digest")
    if base_sha and base != base_sha:
        errors.append("stale_base")
    if head_sha and head != head_sha:
        errors.append("stale_head")
    if diff is not None and digest != diff_digest(diff):
        errors.append("diff_mismatch")

    raw_checks = data.get("checks")
    checks: list[dict] = []
    if not isinstance(raw_checks, list) or not raw_checks:
        errors.append("checks_missing")
    else:
        for item in raw_checks:
            if isinstance(item, str) and item.strip():
                # A name alone is not evidence of a completed check.
                errors.append("check_evidence_missing")
            elif isinstance(item, dict) and isinstance(item.get("passed"), bool):
                exit_code = item.get("exitCode")
                if exit_code is not None and (not isinstance(exit_code, int) or isinstance(exit_code, bool)):
                    errors.append("check_exit_code_invalid")
                    continue
                if exit_code is not None and bool(item["passed"]) != (exit_code == 0):
                    errors.append("check_result_inconsistent")
                checks.append({
                    "name": str(item.get("name") or item.get("command") or "check")[:160],
                    "command": str(item.get("command") or "")[:300],
                    "exitCode": exit_code, "passed": bool(item["passed"]),
                })
            else:
                errors.append("checks_invalid")

    raw_findings = data.get("findings")
    findings: list[dict] = []
    if not isinstance(raw_findings, list):
        errors.append("findings_invalid")
    else:
        for item in raw_findings:
            if not isinstance(item, dict):
                errors.append("finding_invalid")
                continue
            severity = str(item.get("severity") or "").lower()
            if severity not in SEVERITIES:
                errors.append("finding_severity_invalid")
                continue
            path = str(item.get("path") or "").strip().replace("\\", "/")
            try:
                if path:
                    path = normalize_rel(path)
            except ValueError:
                errors.append("finding_path_invalid")
                continue
            line = item.get("line")
            if line is not None and (not isinstance(line, int) or isinstance(line, bool) or line < 0):
                errors.append("finding_line_invalid")
                line = None
            message = str(item.get("message") or "").strip()
            if not path or not message:
                errors.append("finding_incomplete")
                continue
            impact = str(item.get("impact") or "").strip()
            fix = str(item.get("fix") or "").strip()
            if severity in ("critical", "major") and (not impact or not fix):
                errors.append("finding_needs_impact_and_fix")
            findings.append({"severity": severity, "path": path, "line": line, "message": message[:1000],
                             "impact": impact[:1000], "fix": fix[:1000]})

    decision = str(data.get("decision") or "")
    if decision not in DECISIONS:
        errors.append("decision_invalid")
    if any(not check["passed"] for check in checks) and decision == "pass":
        errors.append("checks_failed_requires_non_pass")
    if any(f["severity"] == "critical" for f in findings) and decision != "blocked":
        errors.append("critical_requires_blocked")
    if any(f["severity"] == "major" for f in findings) and decision == "pass":
        errors.append("major_requires_changes_requested")

    # Independence: reviewer must differ from the author and from the other reviewer.
    if executor_name and reviewer and reviewer.casefold() == executor_name.casefold():
        errors.append("reviewer_is_author")
    if executor_role_id is not None and reviewer_role_id is not None and reviewer_role_id == executor_role_id:
        errors.append("not_independent")
    if expected_role == CODE_ROLE and lead_reviewer_role_id is not None and reviewer_role_id == lead_reviewer_role_id:
        errors.append("reviewers_not_separate")
    if session_id and executor_session_id and session_id == executor_session_id:
        errors.append("session_not_separate")
    if reviewer_name_expected and reviewer != reviewer_name_expected:
        errors.append("reviewer_identity_mismatch")

    valid = not errors
    normalized = {
        "reviewer": reviewer[:120], "role": role, "baseSha": base, "headSha": head,
        "diffDigest": digest, "checks": checks, "findings": findings,
        "decision": decision if decision in DECISIONS else "blocked",
    }
    return {"valid": valid, "decision": (decision if valid else "invalid"), "errors": errors,
            "findings": findings, "checks": checks, "report": normalized}


def view(row: ReviewDecision) -> dict[str, Any]:
    return {
        "id": row.id, "taskId": row.task_id, "runId": row.run_id,
        "reviewer": row.reviewer_name, "role": row.reviewer_role,
        "reviewerRoleId": row.reviewer_role_id, "executorRoleId": row.executor_role_id,
        "baseSha": row.base_sha, "headSha": row.head_sha, "diffDigest": row.diff_digest,
        "checks": list(row.checks or []), "findings": list(row.findings or []),
        "decision": row.decision, "legacyFormat": bool(row.legacy_format),
        "invalidReason": row.invalid_reason or "", "createdAt": iso(row.created_at),
    }


async def record_decision(db: AsyncSession, *, task_id: int, run_id: int | None,
                          reviewer_name: str, reviewer_role: str, reviewer_role_id: int | None,
                          executor_role_id: int | None, base_sha: str, head_sha: str, diff: str,
                          report: Any, legacy: bool = False,
                          lead_reviewer_role_id: int | None = None,
                          executor_name: str = "", session_id: str | None = None,
                          executor_session_id: str | None = None) -> dict[str, Any]:
    if legacy:
        data = report if isinstance(report, dict) else {}
        verdict = str(data.get("verdict") or "").lower()
        decision = "pass" if verdict == "pass" else "changes_requested"
        findings: list[dict] = []
        for item in data.get("issues") or []:
            if isinstance(item, dict):
                sev = str(item.get("severity") or "minor").lower()
                findings.append({
                    "severity": sev if sev in SEVERITIES else "minor",
                    "path": str(item.get("file") or item.get("path") or ""),
                    "line": None,
                    "message": str(item.get("message") or "")[:1000],
                    "impact": str(item.get("impact") or "")[:500],
                    "fix": str(item.get("advice") or item.get("fix") or "")[:500],
                })
        if any(f["severity"] in ("critical", "major") for f in findings):
            decision = "changes_requested"
        errors = []
        if reviewer_role_id is not None and reviewer_role_id == executor_role_id:
            errors.append("not_independent")
        if lead_reviewer_role_id is not None and reviewer_role_id == lead_reviewer_role_id:
            errors.append("reviewers_not_separate")
        if session_id and executor_session_id and session_id == executor_session_id:
            errors.append("session_not_separate")
        if errors:
            decision = "invalid"
        row = ReviewDecision(
            task_id=task_id, run_id=run_id, reviewer_name=(reviewer_name or "reviewer")[:120],
            reviewer_role=reviewer_role, reviewer_role_id=reviewer_role_id, executor_role_id=executor_role_id,
            base_sha=base_sha, head_sha=head_sha, diff_digest=diff_digest(diff), checks=[], findings=findings,
            decision=decision, report={**data, "legacyFormat": True}, invalid_reason="legacy_format" + (":" + ",".join(errors) if errors else ""),
            legacy_format=True,
        )
        db.add(row)
        await db.flush()
        db.add(Evidence(
            task_id=task_id, run_id=run_id, review_id=row.id, kind="review", path="", sha256=row.diff_digest,
            size=len(diff or ""), command="", exit_code=None,
            summary=f"{reviewer_role} 旧格式审查结论：{decision}（legacyFormat，已按提交与差异摘要绑定）",
            source="reviewer",
            payload={"legacyFormat": True, "reviewId": row.id, "decision": decision},
        ))
        await db.flush()
        return {"validation": {"valid": not errors, "decision": decision, "errors": errors, "legacy": True},
                "review": view(row)}
    validation = validate_report(
        report, expected_role=reviewer_role, base_sha=base_sha, head_sha=head_sha, diff=diff,
        executor_name=executor_name, executor_role_id=executor_role_id, reviewer_role_id=reviewer_role_id,
        reviewer_name_expected=reviewer_name, lead_reviewer_role_id=lead_reviewer_role_id, session_id=session_id,
        executor_session_id=executor_session_id,
    )
    normalized = validation.get("report") or {}
    row = ReviewDecision(
        task_id=task_id, run_id=run_id, reviewer_name=reviewer_name[:120] or normalized.get("reviewer", "")[:120],
        reviewer_role=reviewer_role, reviewer_role_id=reviewer_role_id, executor_role_id=executor_role_id,
        base_sha=base_sha, head_sha=head_sha, diff_digest=diff_digest(diff),
        checks=validation.get("checks") or [], findings=validation.get("findings") or [],
        decision=validation["decision"], report=normalized,
        invalid_reason=",".join(validation["errors"])[:200], legacy_format=legacy,
    )
    db.add(row)
    await db.flush()
    db.add(Evidence(
        task_id=task_id, run_id=run_id, review_id=row.id, kind="review", path="",
        sha256=row.diff_digest, size=len(diff or ""), command="", exit_code=None,
        summary=f"{reviewer_role} 审查结论：{row.decision}" + (f"（无效：{row.invalid_reason}）" if row.invalid_reason else ""),
        source="reviewer",
        payload={"validation": {"valid": validation["valid"], "errors": validation["errors"]},
                 "legacyFormat": legacy, "reviewId": row.id},
    ))
    await db.flush()
    return {"validation": validation, "review": view(row)}


async def list_decisions(db: AsyncSession, task_id: int) -> list[dict]:
    rows = (await db.execute(
        select(ReviewDecision).where(ReviewDecision.task_id == task_id).order_by(ReviewDecision.id)
    )).scalars().all()
    return [view(r) for r in rows]


def next_action(validation: dict) -> str:
    """Map validation result to engine flow: pass / rework / blocked / invalid."""
    if not validation.get("valid"):
        return "invalid" if validation.get("decision") == "invalid" else "rework"
    decision = validation.get("decision")
    if decision == "pass":
        return "pass"
    if decision == "blocked":
        return "blocked"
    return "rework"
