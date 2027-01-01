"""Title policy for CEO drafts/cards and team names.

Signature verification always happens over the original canonical bytes before
this module runs. This policy only validates the user-visible title and keeps
safe Chinese punctuation such as the full-width colon in "开发：双文件验收".
Generic secret/path filtering in ``bridge_evidence.public_text`` is intentionally
not relaxed here.
"""
from __future__ import annotations

import re
import unicodedata

from .problem import ApiProblem

MAX_TITLE = 120

# Generic credential-shaped patterns. Deliberately excludes the drive-letter
# rule `[A-Za-z]:` used by public_text: after NFKC a title like "QF：授权"
# becomes "QF:授权" and must not be rejected as a Windows path.
_SECRET = re.compile(
    r"token|secret|passw|passwd|authorization|bearer|cookie|credential|"
    r"private.?key|api.?key|access.?key|auth.?key|密钥|密码|令牌|凭据|"
    r"sk-|gh[pousr]_|github_pat_",
    re.I,
)
_OPAQUE = re.compile(r"[A-Za-z0-9_+=.-]{40,}")
_LINK = re.compile(r"://|(?i:\bwww\.)")
_DRIVE = re.compile(r"(?i)(?<![A-Za-z0-9])[a-z]:(?:[\\/]|$)")
_BIDI = {
    "\u200e", "\u200f", "\u202a", "\u202b", "\u202c", "\u202d", "\u202e",
    "\u2066", "\u2067", "\u2068", "\u2069",
}


class TitleRejected(ApiProblem):
    """Raised after authentication when a supplied title/name is unsafe."""

    def __init__(self, message_zh: str, field: str | None = None):
        super().__init__(code="invalid_title", message_zh=message_zh, field=field,
                         action="请修改标题后重试", status_code=422)


def _inspect(text: str) -> str | None:
    """Return a fixed Chinese reason when text is unsafe, else None."""
    if not text or len(text) > MAX_TITLE:
        return f"长度需在 1–{MAX_TITLE} 个字符之间"
    normalized = unicodedata.normalize("NFKC", text).strip()
    if not normalized or len(normalized) > MAX_TITLE:
        return f"归一化后长度需在 1–{MAX_TITLE} 个字符之间"
    for value in (text, normalized):
        for ch in value:
            cat = unicodedata.category(ch)
            if ch in _BIDI or cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
                return "不能包含控制字符或不可见字符"
        if not value.isprintable():
            return "只能是可打印文本"
        if "/" in value or "\\" in value or _DRIVE.search(value):
            return "不能包含文件路径"
        if _LINK.search(value):
            return "不能包含链接"
        if _SECRET.search(value) or _OPAQUE.search(value):
            return "包含敏感或凭据样式文本"
    return None


def validate_title(value, field: str = "title") -> str:
    """Validate and return the stripped original (never the NFKC copy)."""
    if not isinstance(value, str):
        raise TitleRejected("标题必须是文本", field=field)
    stripped = value.strip()
    reason = _inspect(stripped)
    if reason:
        raise TitleRejected(f"标题不合法：{reason}", field=field)
    return stripped


def is_safe_title(value) -> bool:
    return isinstance(value, str) and _inspect(value.strip()) is None


def display_title(value: str) -> str | None:
    """Public projection used by events/lists; returns None for unsafe input."""
    return value.strip() if is_safe_title(value) else None
