"""Strict, bounded final-artifact protocol for delegated model calls.

A message, a tool invocation, or text that resembles code is not an artifact.
Reject malformed finals, never repair, truncate, or retry them automatically.
"""
from __future__ import annotations

import json
from pathlib import PurePosixPath
import re
import unicodedata

from ..providers.base import ProviderError
from ..secrets_store import redact

MAX_FINAL_BYTES = 131072
MAX_FILE_BYTES = 32768

# Recognize both ASCII and full-width model-control tokens (e.g. <｜DSML｜invoke>),
# including escaped forms after JSON decoding. NFKC is detection-only.
_PROTOCOL_MARKERS = re.compile(
    r"(?i)(?:\|\s*dsml\s*\||[<\[]\s*\|[^\n]{0,100}\|\s*[>\]]|"
    r"<\s*/?\s*(?:\|\s*)?(?:dsml|tool[_-]?(?:call|use|result)s?|function[_-]?calls?|think(?:ing)?|analysis)"
    r"(?=[\s|/>_:]|$))"
)
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")


class DeliveryRejected(ProviderError):
    """Safe owner-facing message; never includes untrusted final content."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message, code=code, retryable=False)


def reject(code: str, message: str) -> None:
    raise DeliveryRejected(code, message)


def bounded_text(value: object, maximum: int, code: str) -> str:
    if not isinstance(value, str):
        reject(code, "最终交付须为非空文本")
    # Do not encode arbitrary large strings before applying the cheap bound.
    if len(value) > maximum:
        reject("delivery_size", "交付超过大小限制")
    if not value.strip():
        reject(code, "最终交付须为非空文本")
    try:
        length = len(value.encode("utf8", errors="strict"))
    except UnicodeError:
        reject("delivery_encoding", "交付包含无效 Unicode 字符")
    if length > maximum:
        reject("delivery_size", "交付超过 UTF-8 大小限制")
    return value


def no_protocol(text: str) -> None:
    if _PROTOCOL_MARKERS.search(unicodedata.normalize("NFKC", text)) or _CONTROLS.search(text):
        reject("delivery_protocol_markup", "最终交付混入模型工具/思考协议或非法控制字符，已拒绝且未写入文件")


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            reject("delivery_duplicate_path", "交付 JSON 包含重复键，已拒绝")
        result[key] = value
    return result


def parse_delivery(body: object, expected_paths: list[str]) -> dict[str, str]:
    """Validate every file before any write. Return exact, unmodified content."""
    text = bounded_text(body, MAX_FINAL_BYTES, "delivery_final_missing")
    no_protocol(text)
    try:
        files = json.loads(text, object_pairs_hook=unique_object)
    except DeliveryRejected:
        raise
    except (ValueError, RecursionError):
        reject("delivery_invalid_json", "最终交付须为唯一 JSON 对象，不得含普通文本、Markdown 围栏或附加内容")
    if (not isinstance(files, dict) or not expected_paths or len(expected_paths) > 8
            or len(set(path.casefold() for path in expected_paths)) != len(expected_paths)
            or set(files) != set(expected_paths)):
        reject("delivery_path_mismatch", "交付文件集合与任务指定路径不一致，已拒绝全部文件")
    for path in expected_paths:
        content = bounded_text(files[path], MAX_FILE_BYTES, "delivery_invalid_content")
        no_protocol(content)
        if content.lstrip().startswith("```"):
            reject("delivery_invalid_content", "交付文件包含 Markdown 代码围栏，已拒绝")
        if redact(content) != content:
            reject("delivery_sensitive_content", "交付文件疑含凭据，已拒绝")
        suffix = PurePosixPath(path).suffix.lower()
        try:
            if suffix == ".py":
                compile(content, path, "exec", dont_inherit=True)
            elif suffix == ".json":
                json.loads(content)
        except (SyntaxError, ValueError, RecursionError) as exc:
            # Path came from the authorized task, not the model. Never echo source lines.
            line = getattr(exc, "lineno", None)
            reject("delivery_syntax", f"交付文件语法检查失败：{path}" + (f"（第 {line} 行）" if line else ""))
    return files
