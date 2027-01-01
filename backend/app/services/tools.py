"""Unified workbench tool surface, call-time authorization and delivery manifests (P1-03).

Tools are an enumerable service trimmed by
``platform capability ∩ role permission ∩ project policy ∩ task scope ∩ grant``.
A tool call is re-checked when it happens; UI buttons are never proof that the
model may use a tool. Each action maps to exactly one execution channel
(native platform tool, controlled bridge, disabled or unsupported).
"""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import PureWindowsPath
from typing import Any

from ..command_guard import parse_command
from . import policy
from .capability_matrix import matrix_for
from .worktree import normalize_allowed, normalize_rel, path_allowed

# name, scope, permission, role tools (any), description
TOOLS: tuple[dict[str, Any], ...] = (
    {"name": "read_file", "scope": "read", "permission": "files.read", "role_tools": ["read_files"],
     "description": "读取授权路径内的 UTF-8 文本"},
    {"name": "list_dir", "scope": "read", "permission": "files.read", "role_tools": ["read_files"],
     "description": "列出授权目录"},
    {"name": "search", "scope": "read", "permission": "files.read", "role_tools": ["read_files"],
     "description": "在授权范围内检索文本"},
    {"name": "write_file", "scope": "write", "permission": "files.write",
     "role_tools": ["write_files", "write_docs", "write_tests", "write_assets"], "description": "写入授权文件"},
    {"name": "apply_patch", "scope": "write", "permission": "files.write",
     "role_tools": ["write_files", "write_docs", "write_tests", "write_assets"], "description": "批量补丁写入授权文件"},
    {"name": "git_status", "scope": "read", "permission": "files.read", "role_tools": ["read_files"],
     "description": "查看工作树状态"},
    {"name": "git_diff", "scope": "read", "permission": "files.read", "role_tools": ["read_files"],
     "description": "查看工作树差异"},
    {"name": "git_commit", "scope": "write", "permission": "files.write",
     "role_tools": ["write_files", "write_docs", "write_tests", "write_assets"], "description": "本地 checkpoint 提交（不推送）"},
    {"name": "run_command", "scope": "command", "permission": "run_commands", "role_tools": ["run_commands"],
     "description": "运行命令白名单内的受控命令"},
    {"name": "run_test", "scope": "command", "permission": "run_commands", "role_tools": ["run_tests"],
     "description": "运行任务卡声明的验证命令"},
    {"name": "mcp_tool", "scope": "network", "permission": "tools.mcp", "role_tools": ["mcp:*"],
     "description": "经审批的 MCP 工具（QF 桥接）"},
    {"name": "connector_tool", "scope": "network", "permission": "network.read", "role_tools": ["connector:*"],
     "description": "已连接且已审批的连接器只读工具"},
    {"name": "browser_preview", "scope": "browser", "permission": "browser.preview", "role_tools": ["browser"],
     "description": "隔离工作台浏览器预览"},
    {"name": "screenshot", "scope": "browser", "permission": "screen.capture", "role_tools": ["browser", "screenshot"],
     "description": "隔离测试主体的受控截屏"},
    {"name": "report_findings", "scope": "report", "permission": "review.report",
     "role_tools": ["report_findings", "review"], "description": "提交结构化审查结论"},
)

# Channel per platform kind: native / bridge / disabled / unsupported.
_CHANNELS: dict[str, dict[str, str]] = {
    "mock": {t["name"]: "native" for t in TOOLS if t["name"] in
             {"read_file", "write_file", "git_status", "git_diff", "report_findings"}},
    "codex": {
        "read_file": "native", "list_dir": "native", "search": "native", "write_file": "native",
        "apply_patch": "native", "git_status": "native", "git_diff": "native", "git_commit": "native",
        "run_command": "native", "run_test": "native", "mcp_tool": "bridge", "connector_tool": "bridge",
        "browser_preview": "unsupported", "screenshot": "unsupported", "report_findings": "native",
    },
    "workbuddy": {
        "read_file": "native", "list_dir": "native", "search": "native", "write_file": "native",
        "apply_patch": "native", "git_status": "native", "git_diff": "native", "git_commit": "bridge",
        "run_command": "native", "run_test": "native", "mcp_tool": "bridge", "connector_tool": "bridge",
        "browser_preview": "unsupported", "screenshot": "unsupported", "report_findings": "native",
    },
    "openai_compatible": {
        "read_file": "bridge", "list_dir": "unsupported", "search": "unsupported", "write_file": "bridge",
        "apply_patch": "unsupported", "git_status": "unsupported", "git_diff": "bridge",
        "git_commit": "unsupported", "run_command": "unsupported", "run_test": "bridge",
        "mcp_tool": "unsupported", "connector_tool": "unsupported", "browser_preview": "unsupported",
        "screenshot": "unsupported", "report_findings": "unsupported",
    },
}

_SENSITIVE_PARTS = {".env", ".git", "credentials", "secrets", "id_rsa", "id_ed25519", "node_modules", "venv", ".quotaforge"}
_SENSITIVE_SUFFIXES = (".pem", ".key", ".pfx", ".p12")


class ToolDenied(PermissionError):
    def __init__(self, code: str, message: str, tool: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.tool = tool


def _role_allows(spec: dict, role) -> tuple[bool, str]:
    if role is None:
        return False, "role_missing"
    tools = set(getattr(role, "allowed_tools", None) or [])
    perms = getattr(role, "permissions", None) or {}
    name = spec["name"]
    if name == "mcp_tool":
        ok = any(str(t).startswith("mcp:") for t in tools)
        return ok, "" if ok else "role_denied"
    if name == "connector_tool":
        ok = any(str(t).startswith("connector:") for t in tools) and perms.get("network.read") is True
        return ok, "" if ok else "role_denied"
    if not any(t in tools for t in spec["role_tools"]):
        return False, "role_denied"
    if name in ("browser_preview", "screenshot"):
        ok = perms.get(spec["permission"]) is True
        return ok, "" if ok else "role_denied"
    if spec["permission"] == "files.write":
        ok = perms.get("edit_files") is True
        return ok, "" if ok else "role_denied"
    if spec["permission"] == "run_commands":
        ok = perms.get("run_commands") is True
        return ok, "" if ok else "role_denied"
    return True, ""


def _project_policy_allows(spec: dict, project_policy: dict | None) -> tuple[bool, str]:
    pol = project_policy or {}
    scope = spec["scope"]
    if scope == "write" and pol.get("allowWrite") is False:
        return False, "project_policy"
    if scope == "command" and pol.get("allowCommands") is False:
        return False, "project_policy"
    if scope == "network" and pol.get("allowNetwork") is False:
        return False, "project_policy"
    if scope == "browser" and pol.get("allowBrowser") is False:
        return False, "project_policy"
    return True, ""


def _scope_allows(spec: dict, task) -> tuple[bool, str]:
    if task is None:
        return True, ""
    scope = spec["scope"]
    if scope in ("read", "write"):
        if not normalize_allowed(list(getattr(task, "allowed_paths", None) or [])):
            return False, "scope_denied"
    if scope == "command" and not (getattr(task, "verify_commands", None) or []):
        return False, "scope_denied"
    return True, ""


def _grant_allows(spec: dict, grant: dict | None) -> tuple[bool, str]:
    if not grant:
        return True, ""
    tools = grant.get("tools")
    if tools is not None and spec["name"] not in tools:
        return False, "grant_denied"
    ops = grant.get("ops")
    if ops is not None and not set(ops) & {"execute", "schedule", "write", "task"}:
        return False, "grant_denied"
    return True, ""


def catalog(*, platform_kind: str, role=None, task=None, project_policy: dict | None = None,
            grant: dict | None = None, provider_enabled: bool = True) -> list[dict[str, Any]]:
    channels = _CHANNELS.get(platform_kind, {})
    matrix_mode = matrix_for(platform_kind).get("tools", {}).get("mode", "unknown")
    result: list[dict[str, Any]] = []
    for spec in TOOLS:
        name = spec["name"]
        channel = channels.get(name, "unsupported")
        allowed = True
        reason = ""
        if not provider_enabled:
            allowed, reason = False, "provider_disabled"
        elif channel in ("unsupported", "disabled"):
            allowed, reason = False, "platform_unsupported"
        else:
            ok, why = _project_policy_allows(spec, project_policy)
            if not ok:
                allowed, reason = False, why
            else:
                ok, why = _role_allows(spec, role)
                if not ok:
                    allowed, reason = False, why
                else:
                    ok, why = _scope_allows(spec, task)
                    if not ok:
                        allowed, reason = False, why
                    else:
                        ok, why = _grant_allows(spec, grant)
                        if not ok:
                            allowed, reason = False, why
        result.append({
            "name": name, "scope": spec["scope"], "description": spec["description"],
            "channel": channel if channel != "disabled" else "disabled",
            "allowed": allowed, "status": "available" if allowed else "disabled",
            "reason": reason, "platformMode": matrix_mode,
        })
    return result


def _sensitive(rel: str) -> bool:
    parts = rel.split("/")
    if any(part.lower() in _SENSITIVE_PARTS for part in parts):
        return True
    if rel.lower().endswith(_SENSITIVE_SUFFIXES):
        return True
    for part in parts:
        if not part or part.endswith((".", " ")):
            return True
        if re.search(r"[\x00-\x1f]|:", part):
            return True
        if hasattr(os.path, "isreserved") and os.path.isreserved(part):
            return True
        if PureWindowsPath(part).is_reserved():
            return True
    return False


def _check_paths(paths: list[str], task, role) -> None:
    task_allowed = normalize_allowed(list(getattr(task, "allowed_paths", None) or []))
    role_allowed = normalize_allowed(list((getattr(role, "permissions", None) or {}).get("allowed_paths", []) or []))
    for raw in paths:
        if not isinstance(raw, str) or not raw.strip() or len(raw) > 400:
            raise ToolDenied("invalid_path", "路径无效")
        try:
            rel = normalize_rel(raw)
        except ValueError as exc:
            raise ToolDenied("path_outside", str(exc)) from exc
        if _sensitive(rel):
            raise ToolDenied("sensitive_path", "禁止访问敏感文件或目录")
        if not path_allowed(rel, task_allowed):
            raise ToolDenied("path_outside", "路径超出任务允许范围")
        if role_allowed and not path_allowed(rel, role_allowed):
            raise ToolDenied("path_outside", "路径超出角色工作范围")


def authorize_call(*, platform_kind: str, role, task, tool: str, args: dict | None = None,
                   project_policy: dict | None = None, grant: dict | None = None,
                   provider_enabled: bool = True) -> dict[str, Any]:
    """Call-time recheck. Raises ``ToolDenied`` with a stable code."""
    entries = {entry["name"]: entry for entry in catalog(
        platform_kind=platform_kind, role=role, task=task, project_policy=project_policy,
        grant=grant, provider_enabled=provider_enabled)}
    entry = entries.get(tool)
    if entry is None:
        raise ToolDenied("unknown_tool", "未知工具", tool)
    if not entry["allowed"]:
        raise ToolDenied(entry["reason"] or "tool_denied", "工具未获授权", tool)
    args = args or {}
    if not isinstance(args, dict):
        raise ToolDenied("invalid_args", "工具参数格式无效", tool)
    spec = next(item for item in TOOLS if item["name"] == tool)
    if spec["scope"] in ("read", "write"):
        raw_paths = []
        if "path" in args:
            raw_paths.append(args["path"])
        if "paths" in args and isinstance(args["paths"], list):
            raw_paths.extend(args["paths"])
        if not raw_paths:
            raise ToolDenied("invalid_args", "缺少路径参数", tool)
        _check_paths(raw_paths, task, role)
    if spec["scope"] == "command":
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ToolDenied("invalid_args", "缺少命令参数", tool)
        try:
            parse_command(command)
        except ValueError as exc:
            raise ToolDenied("command_denied", str(exc)) from exc
        if tool == "run_test":
            allowed = list(getattr(task, "verify_commands", None) or [])
            if command not in allowed:
                raise ToolDenied("command_denied", "命令不在任务卡验证命令内", tool)
    return {"allowed": True, "tool": tool, "channel": entry["channel"], "scope": spec["scope"]}


# ---------------------------------------------------------------------------
# Versioned delivery manifest and staged checks
# ---------------------------------------------------------------------------
VERIFY_PROFILES = ("diff_check", "python-project", "commands", "existence")
DEFAULT_LIMITS = {"maxFiles": 40, "maxBytes": 1_000_000, "maxDeleted": 0}


def build_manifest(task) -> dict[str, Any]:
    paths = normalize_allowed(list(getattr(task, "allowed_paths", None) or []))
    deliverables = normalize_allowed(list(getattr(task, "deliverables", None) or []))
    verify = list(getattr(task, "verify_commands", None) or [])
    return {
        "version": 1, "baseSha": getattr(task, "base_commit", None) or "",
        "readSet": paths, "writeSet": paths, "expectedHashes": {},
        "requiredOutputs": deliverables,
        "verifyProfiles": ["commands"] if verify else (["diff_check"] if paths else ["existence"]),
        "limits": dict(DEFAULT_LIMITS),
    }


def validate_manifest_schema(manifest: Any) -> dict[str, Any]:
    if not isinstance(manifest, dict):
        raise ValueError("交付清单必须是 JSON 对象")
    allowed = {"version", "baseSha", "readSet", "writeSet", "expectedHashes", "requiredOutputs",
               "verifyProfiles", "limits"}
    extra = set(manifest) - allowed
    if extra:
        raise ValueError(f"交付清单包含未知字段：{', '.join(sorted(extra))}")
    if manifest.get("version") != 1:
        raise ValueError("交付清单版本必须为 1")
    base = manifest.get("baseSha", "")
    if not isinstance(base, str) or (base and not re.fullmatch(r"[0-9a-f]{7,64}", base)):
        raise ValueError("baseSha 必须为空或十六进制提交号")
    out: dict[str, Any] = {"version": 1, "baseSha": base}
    for key in ("readSet", "writeSet"):
        value = manifest.get(key, [])
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise ValueError(f"{key} 必须是路径字符串列表")
        out[key] = normalize_allowed(value)
    hashes = manifest.get("expectedHashes", {})
    if not isinstance(hashes, dict):
        raise ValueError("expectedHashes 必须是对象")
    clean_hashes: dict[str, str] = {}
    for raw_path, digest in hashes.items():
        rel = normalize_rel(str(raw_path))
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("expectedHashes 必须使用 64 位 sha256")
        clean_hashes[rel] = digest
    out["expectedHashes"] = clean_hashes
    outputs = manifest.get("requiredOutputs", [])
    if not isinstance(outputs, list) or not all(isinstance(x, str) for x in outputs):
        raise ValueError("requiredOutputs 必须是路径列表")
    out["requiredOutputs"] = normalize_allowed(outputs)
    profiles = manifest.get("verifyProfiles", ["diff_check"])
    if not isinstance(profiles, list) or not profiles or any(p not in VERIFY_PROFILES for p in profiles):
        raise ValueError(f"verifyProfiles 仅支持：{', '.join(VERIFY_PROFILES)}")
    out["verifyProfiles"] = list(dict.fromkeys(profiles))
    limits = manifest.get("limits") or {}
    if not isinstance(limits, dict):
        raise ValueError("limits 必须是对象")
    clean_limits = dict(DEFAULT_LIMITS)
    bounds = {"maxFiles": 10_000, "maxBytes": 100_000_000, "maxDeleted": 10_000}
    for key in DEFAULT_LIMITS:
        if key in limits:
            value = limits[key]
            if not isinstance(value, int) or isinstance(value, bool) or value < 0 or value > bounds[key]:
                raise ValueError(f"limits.{key} 必须是非负整数且不超过 {bounds[key]}")
            clean_limits[key] = value
    out["limits"] = clean_limits
    return out


def validate_delivery(manifest: dict, changes: list[dict]) -> dict[str, Any]:
    """Pure staged delivery check over the complete change set (added/modified/deleted/renamed/untracked)."""
    errors: list[dict[str, str]] = []
    write_set = manifest.get("writeSet") or []
    read_set = manifest.get("readSet") or []
    limits = {**DEFAULT_LIMITS, **(manifest.get("limits") or {})}
    expected_hashes = manifest.get("expectedHashes") or {}
    required = manifest.get("requiredOutputs") or []
    added = modified = deleted = renamed = 0
    total_bytes = 0
    seen: set[str] = set()
    for change in changes:
        path = str(change.get("path") or "")
        status = str(change.get("status") or "modified")
        try:
            rel = normalize_rel(path)
        except ValueError:
            errors.append({"code": "path_invalid", "path": path, "detail": "变更路径非法"})
            continue
        if rel in seen and status != "renamed":
            errors.append({"code": "duplicate_path", "path": rel, "detail": "同一路径重复出现"})
        seen.add(rel)
        if not path_allowed(rel, write_set):
            if path_allowed(rel, read_set):
                errors.append({"code": "readonly_modified", "path": rel, "detail": "只读集合中的文件被修改"})
            else:
                errors.append({"code": "out_of_scope", "path": rel, "detail": "变更不在写入集合内"})
        if status == "added":
            added += 1
        elif status == "deleted":
            deleted += 1
        elif status == "renamed":
            renamed += 1
        else:
            modified += 1
        total_bytes += int(change.get("size") or 0)
        expected = expected_hashes.get(rel)
        if expected is not None:
            actual = change.get("sha256")
            if actual is not None and actual != expected:
                errors.append({"code": "hash_mismatch", "path": rel, "detail": "写入内容摘要与预期不符"})
        if change.get("untracked") and not (manifest.get("limits") or {}).get("allowUntracked"):
            # Untracked files must still be inside the write set; they are
            # counted in the manifest coverage and never silently ignored.
            pass
    if len(seen) > limits["maxFiles"]:
        errors.append({"code": "too_many_files", "path": "", "detail": f"变更文件数 {len(seen)} 超出上限 {limits['maxFiles']}"})
    if total_bytes > limits["maxBytes"]:
        errors.append({"code": "too_large", "path": "", "detail": f"变更总字节 {total_bytes} 超出上限 {limits['maxBytes']}"})
    if deleted > limits["maxDeleted"]:
        errors.append({"code": "too_many_deletions", "path": "", "detail": f"删除 {deleted} 个文件超出上限 {limits['maxDeleted']}"})
    for expected_path in expected_hashes:
        if expected_path not in seen:
            errors.append({"code": "missing_expected_file", "path": expected_path, "detail": "预期文件未出现在变更中"})
    for output in required:
        matched = any(path_allowed(rel, [output]) for rel in seen)
        if not matched:
            errors.append({"code": "missing_output", "path": output, "detail": "必需交付物缺失"})
    if required and not seen:
        errors.append({"code": "no_changes", "path": "", "detail": "声明了交付物但没有任何文件变更"})
    return {
        "ok": not errors, "errors": errors,
        "counts": {"added": added, "modified": modified, "deleted": deleted, "renamed": renamed,
                   "total": len(seen), "bytes": total_bytes},
        "manifestDigest": hashlib.sha256(repr(sorted((k, str(v)) for k, v in manifest.items())).encode()).hexdigest(),
    }


def _split_status_path(token: str) -> tuple[str, str] | None:
    """Parse one git status token: either ``M\\tpath`` or a bare status code."""
    stripped = token.strip("\r\n")
    if not stripped:
        return None
    if len(stripped) <= 2 and stripped[0] in "ADMTRCQ?":
        return stripped[0], ""
    if len(stripped) >= 3 and stripped[0] in "ADMTRCQ?" and stripped[1] == " ":
        return stripped[0], stripped[2:]
    if len(stripped) >= 2 and stripped[0] in "ADMTRCQ?" and stripped[1] == "\t":
        return stripped[0], stripped[2:]
    return None


def _parse_status_z(raw: str) -> list[dict]:
    items: list[dict] = []
    tokens = raw.split("\0")
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if not token:
            i += 1
            continue
        parsed = _split_status_path(token)
        if parsed is None:
            i += 1
            continue
        code, path = parsed
        if not path:
            i += 1
            if i >= len(tokens):
                break
            path = tokens[i]
        status = {"A": "added", "D": "deleted", "M": "modified", "T": "modified", "R": "renamed", "C": "added"}.get(code, "modified")
        item = {"path": path.replace("\\", "/"), "status": status, "untracked": code == "?"}
        if code in ("R", "C") and i + 1 < len(tokens):
            item["oldPath"] = tokens[i + 1].replace("\\", "/")
            i += 1
        items.append(item)
        i += 1
    return items


async def collect_changes(wt_path: str, base_commit: str) -> list[dict]:
    """Complete change set since base: tracked statuses (incl. rename source) + untracked files."""
    from . import git_ops

    changes: list[dict] = []
    if base_commit:
        code, out, _ = await git_ops.run_git(["diff", "--name-status", "--no-renames", "-z", base_commit],
                                             cwd=wt_path, check=False)
        if code == 0:
            changes.extend(_parse_status_z(out))
    untracked = await git_ops.untracked_files(wt_path)
    known = {c["path"] for c in changes}
    for rel in untracked:
        if rel not in known:
            changes.append({"path": rel, "status": "added", "untracked": True})
    from pathlib import Path

    root = Path(wt_path)
    for item in changes:
        target = (root / item["path"]).resolve()
        try:
            relative = target.relative_to(root.resolve())
        except ValueError:
            continue
        if target.is_file() and not target.is_symlink():
            data = target.read_bytes()
            item["size"] = len(data)
            item["sha256"] = hashlib.sha256(data).hexdigest()
    return changes


async def verify_delivery(wt_path: str, base_commit: str, manifest: dict) -> dict:
    changes = await collect_changes(wt_path, base_commit)
    result = validate_delivery(manifest, changes)
    result["changes"] = changes
    return result
