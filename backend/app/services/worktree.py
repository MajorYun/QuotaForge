"""Pure path-ownership helpers (allowed paths, conflict detection, deliverable checks)."""
from __future__ import annotations

import fnmatch
import re
from pathlib import PurePosixPath

_WILDCARD = re.compile(r"[*?\[\]]")


def normalize_rel(path: str) -> str:
    """Normalize a repository-relative path; raise ValueError for unsafe input."""
    if not isinstance(path, str):
        raise ValueError("路径必须是字符串")
    raw = path.strip().replace("\\", "/")
    if not raw:
        raise ValueError("路径不能为空")
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ValueError(f"不允许绝对路径: {path}")
    parts: list[str] = []
    for part in raw.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            raise ValueError(f"路径不允许包含 '..': {path}")
        if part.rstrip(" .").lower() in (".git", ".quotaforge") or ":" in part:
            raise ValueError(f"禁止访问内部路径: {path}")
        parts.append(part)
    if not parts:
        raise ValueError(f"无效路径: {path}")
    return "/".join(parts)


def normalize_allowed(paths: list[str]) -> list[str]:
    out: list[str] = []
    for p in paths or []:
        if not isinstance(p, str) or not p.strip():
            continue
        raw = p.strip().replace("\\", "/")
        if raw in (".", "./", "**", "*"):
            out.append("**")
            continue
        normalize_rel(raw)
        parts: list[str] = []
        for part in raw.split("/"):
            if part in ("", "."):
                continue
            if part == "..":
                raise ValueError(f"允许路径不允许包含 '..': {p}")
            parts.append(part)
        if not parts:
            raise ValueError(f"无效的允许路径: {p}")
        trailing = "/" if raw.endswith("/") else ""
        out.append("/".join(parts) + trailing)
    # de-duplicate preserving order
    seen: set[str] = set()
    result = []
    for p in out:
        if p not in seen:
            seen.add(p)
            result.append(p)
    return result


def _scope(pattern: str) -> str:
    """Directory-like scope prefix of an allowed path spec."""
    p = pattern.strip().replace("\\", "/")
    p = p.lstrip("./") if p.startswith("./") else p
    if p in ("", ".", "**", "*"):
        return ""
    # strip glob segments
    if _WILDCARD.search(p):
        # keep literal prefix before the first wildcard segment
        segs = []
        for seg in p.split("/"):
            if _WILDCARD.search(seg):
                break
            segs.append(seg)
        p = "/".join(segs)
    return p.rstrip("/")


def path_allowed(rel_path: str, allowed: list[str]) -> bool:
    try:
        rel = normalize_rel(rel_path).lower()
    except ValueError:
        return False
    if not allowed:
        return False
    for spec in allowed:
        s = spec.strip().replace("\\", "/").lower()
        if s in ("**", "*", ".", "./", "/"):
            return True
        s = s.lstrip("./") if s.startswith("./") else s
        s = s.lstrip("/")
        if s.endswith("/"):
            prefix = s.rstrip("/")
            if rel == prefix or rel.startswith(prefix + "/"):
                return True
            continue
        if _WILDCARD.search(s):
            if fnmatch.fnmatch(rel, s):
                return True
            if fnmatch.fnmatch(rel, s.rstrip("/") + "/*"):
                return True
            continue
        # Non-wildcard spec: match exact file, or a directory prefix.
        if rel == s or rel.startswith(s + "/"):
            return True
    return False


def find_violations(changed_files: list[str], allowed: list[str]) -> list[str]:
    return [f for f in changed_files if not path_allowed(f, allowed)]


def paths_overlap(a: list[str], b: list[str]) -> bool:
    """True if two allowed-path sets could write to the same files."""
    for sa in a or []:
        ra = _scope(sa).lower()
        for sb in b or []:
            rb = _scope(sb).lower()
            if ra == "" or rb == "":
                return True
            if ra == rb or ra.startswith(rb + "/") or rb.startswith(ra + "/"):
                return True
    return False


def safe_join(root: str, rel_path: str) -> str:
    """Join a relative path under root, raising ValueError on traversal."""
    rel = normalize_rel(rel_path)
    return str(PurePosixPath(root.replace("\\", "/")) / rel)


def artifact_kind(path: str) -> str:
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico", ".fig", ".psd"}:
        return "art"
    if suffix in {".md", ".markdown", ".txt", ".rst", ".adoc", ".pdf"}:
        return "doc"
    return "code"


def deliverables_satisfied(worktree: str, deliverables: list[str], changed: list[str] | None = None) -> tuple[bool, list[str]]:
    """Check that every deliverable exists (file) or contains at least one file (dir)."""
    from pathlib import Path

    root = Path(worktree)
    missing: list[str] = []
    for d in deliverables or []:
        raw = d.strip().replace("\\", "/")
        if not raw:
            continue
        try:
            rel = normalize_rel(raw.rstrip("/"))
        except ValueError:
            missing.append(d)
            continue
        from ..providers.workspace_tools import safe_path
        target = root / rel
        try:
            current = root
            safe_path(current)
            for component in rel.split("/"):
                current = current / component
                safe_path(current)
        except OSError:
            missing.append(d)
            continue
        if raw.endswith("/") or target.is_dir():
            if not target.is_dir() or not any(p.is_file() for p in target.rglob("*")):
                missing.append(d)
        elif not target.is_file():
            missing.append(d)
    return (len(missing) == 0), missing
