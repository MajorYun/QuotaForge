"""Compact, cacheable task context pack (P1-02).

Replaces dumping whole repositories into prompts: relevant snippets are
selected by token overlap with the task text, deduplicated against the task
card fields, capped by a character budget, and keyed for caching by commit,
file digest and permission digest. Changes to any of those invalidate the key.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

from .sessions import permission_digest

MAX_SNIPPETS = 6
DEFAULT_BUDGET = 4000
_CACHE: dict[str, dict] = {}


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}|[\u4e00-\u9fff]{2,}", (text or "").lower())
    return set(words[:200])


def cache_key(*, commit: str, files: list[tuple[str, str]], role, purpose: str = "execute") -> str:
    h = hashlib.sha256()
    h.update((commit or "").encode())
    h.update(permission_digest(role).encode())
    h.update((purpose or "").encode())
    for path, content in sorted(files, key=lambda item: item[0]):
        h.update(path.encode())
        h.update(hashlib.sha256((content or "").encode()).digest())
    return h.hexdigest()


def _snip(path: str, lines: list[str], index: int, context: int = 2) -> dict:
    start = max(0, index - context)
    end = min(len(lines), index + context + 1)
    text = "\n".join(lines[start:end])
    if len(text) > 600:
        text = text[:600]
    return {"path": path, "startLine": start + 1, "endLine": end, "text": text}


def build(*, task, role, commit: str, files: list[tuple[str, str]], purpose: str = "execute",
          budget_chars: int = DEFAULT_BUDGET, use_cache: bool = True) -> dict[str, Any]:
    """Select bounded relevant snippets; return context pack with cache metadata."""
    files = [(str(p), str(c)) for p, c in (files or []) if p and isinstance(c, str)]
    query_text = " ".join(filter(None, [getattr(task, "title", ""), getattr(task, "description", ""),
                                        getattr(task, "goal", ""), " ".join(getattr(task, "acceptance_criteria", None) or []),
                                        " ".join(getattr(task, "deliverables", None) or [])]))
    key = hashlib.sha256((cache_key(commit=commit, files=files, role=role, purpose=purpose)
                          + "|" + str(budget_chars) + "|" + query_text).encode()).hexdigest()
    if use_cache and key in _CACHE:
        cached = dict(_CACHE[key])
        cached["cacheHit"] = True
        return cached
    query = _tokens(query_text)
    candidates: list[tuple[int, str, int, dict]] = []
    total_chars = 0
    for path, content in files:
        lines = content.splitlines()
        if not lines or len(content) > 200_000:
            continue
        best_index, best_score = -1, 0
        for idx, line in enumerate(lines):
            score = len(query & _tokens(line))
            if score > best_score:
                best_index, best_score = idx, score
        if best_index >= 0:
            candidates.append((best_score, path, best_index, _snip(path, lines, best_index)))
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
    snippets: list[dict] = []
    dropped = 0
    seen_paths: list[str] = []
    for score, path, _idx, snippet in candidates:
        if len(snippets) >= MAX_SNIPPETS:
            dropped += 1
            continue
        size = len(snippet["text"])
        if total_chars + size > max(0, budget_chars):
            dropped += 1
            continue
        snippets.append(snippet)
        total_chars += size
        if path not in seen_paths:
            seen_paths.append(path)
    pack = {
        "cacheKey": key, "cacheHit": False, "commit": commit, "purpose": purpose,
        "snippets": snippets, "usedChars": total_chars, "budgetChars": int(budget_chars),
        "dropped": dropped, "sources": [{"path": p, "chars": sum(len(s["text"]) for s in snippets if s["path"] == p)}
                                        for p in seen_paths],
    }
    if use_cache:
        if len(_CACHE) >= 64:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = pack
    return dict(pack)


def clear_cache() -> None:
    _CACHE.clear()


def render(pack: dict) -> str:
    """Render a short prompt block. Task card fields are not repeated here."""
    lines = [f"- 上下文包 cacheKey={pack.get('cacheKey', '')[:12]}（仅含相关片段，未附带全库）"]
    for item in pack.get("snippets") or []:
        lines.append(f"### {item['path']}:{item['startLine']}-{item['endLine']}")
        lines.append("```")
        lines.append(item["text"])
        lines.append("```")
    if not pack.get("snippets"):
        lines.append("- （未找到与任务直接相关的片段）")
    return "\n".join(lines)
