"""Actionable, structured API problems for authenticated in-scope callers.

Never include raw exception text, prompts, credentials or paths in the payload.
Unauthenticated or out-of-scope requests keep the generic denial response.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field as dc_field


@dataclass
class ApiProblem(Exception):
    code: str
    message_zh: str
    field: str | None = None
    action: str | None = None
    request_id: str | None = None
    retryable: bool = False
    status_code: int = 422
    extra: dict = dc_field(default_factory=dict)

    def __str__(self) -> str:  # pragma: no cover - diagnostics only
        return f"{self.code}: {self.message_zh}"

    def to_dict(self, request_id: str | None = None) -> dict:
        payload = {
            "code": self.code,
            "messageZh": self.message_zh,
            "field": self.field,
            "action": self.action,
            "requestId": request_id or self.request_id or secrets.token_hex(8),
            "retryable": bool(self.retryable),
        }
        payload.update(self.extra)
        return payload
