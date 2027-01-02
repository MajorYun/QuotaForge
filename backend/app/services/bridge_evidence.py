"""Small public projections. Never shorten a rejected field into a plausible fragment."""
import re
import unicodedata

from .worktree import path_allowed
from .audit_diagnostics import public_error

# Reject the entire field before displaying it. No links, control characters,
# filesystem paths, opaque identifiers, or credential-shaped text.
_PRIVATE = re.compile(
    r"token|secret|passw|passwd|authorization|bearer|basic\s|cookie|credential|"
    r"session|private.?key|api.?key|access.?key|auth.?key|密钥|密码|令牌|凭据|"
    r"sk-|gh[pousr]_|github_pat_|[A-Za-z0-9_+=.-]{24}|[/\\@]|[A-Za-z]:|://",
    re.I,
)


def public_text(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 320:
        return None
    text = unicodedata.normalize("NFKC", value).strip()
    if not text or len(text) > 320 or not text.isprintable() or _PRIVATE.search(text):
        return None
    return text


def audit_details(task):
    from ..dot_views import safe_name
    audit = task.audit_report or {}
    issues = audit.get("issues") or []
    result = []
    for issue in issues[:20] if isinstance(issues, list) else ():
        if not isinstance(issue, dict):
            continue
        severity = issue.get("severity")
        path = issue.get("file")
        visible = (safe_name(path) and path_allowed(path, task.allowed_paths or [])
                   and all(public_text(part) for part in path.split("/")))
        result.append({
            "severity": severity if severity in ("critical", "major", "minor") else "unknown",
            "path": path if visible else None,
            "message": public_text(issue.get("message")),
            "advice": public_text(issue.get("advice")),
        })
    report = task.test_report or {} if hasattr(task, "test_report") else {}
    commands = report.get("commands") or []
    results = [dict(profile="python-project" if r.get("command") == "python -I -B -S tests/qf_verify.py" else
                            "diff_check" if r.get("command") == "git diff --check" else "other",
                    summary="超时" if r.get("timed_out") else "通过" if r.get("passed") is True else "失败或未启动",
                    exit_code=r.get("exit_code") if type(r.get("exit_code")) is int else None,
                    passed=r.get("passed") is True, timed_out=r.get("timed_out") is True)
               for r in commands[:12] if isinstance(r, dict)]
    kind = report.get("verification_kind")
    failure = public_error(audit.get("error_code")) if audit.get("error_code") else None
    return {"auditError": failure, "verification": dict(kind=kind if kind in ("diff_check","commands","existence","python-project") else "unknown",
            functional_tests=report.get("functional_tests") if report.get("functional_tests") in ("passed","failed","not_run") else "unknown",
            baseline=report.get("baseline") if re.fullmatch("[0-9a-f]{40}", str(report.get("baseline"))) else None,
            reviewed=report.get("reviewed_head") if re.fullmatch("[0-9a-f]{40}", str(report.get("reviewed_head"))) else None,
            delivery_ok=(report.get("deliverables") or {}).get("ok") is True,
            state="failed" if any(not r["passed"] for r in results) else
                  "passed" if results and len(results) == len(commands) and all(r["exit_code"] == 0 for r in results)
                  else "not_run" if not commands else "unknown", results=results),
            "summary": public_text(audit.get("summary")), "findings": result,
            "omitted": max(0, len(issues) - len(result)) if isinstance(issues, list) else 0}


def tool_metadata(event):
    if event.type != "tool" or not isinstance(event.payload, dict):
        return {}
    data = event.payload
    kind = data.get("tool")
    allowed = ("Read", "Write", "Edit", "Grep", "Glob", "Bash", "read_file", "write_file",
               "commandExecution", "command_execution", "mcpToolCall", "mcp_tool_call",
               "web_search", "tool_result")
    code = data.get("exit_code")
    return {"tool": kind if kind in allowed else "other",
            "exit_code": code if type(code) is int and -255 <= code <= 255 else None,
            "is_error": data.get("is_error") if type(data.get("is_error")) is bool else None}
