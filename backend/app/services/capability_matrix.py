"""Declared per-platform capability matrix (P1-02).

Pure data checked by contract tests against each adapter's ``get_capabilities``
so marketing-style claims cannot drift from the real implementation. Status
values are limited to ``supported`` / ``unavailable`` / ``unknown``; anything
not verified on this machine stays ``unknown`` with a written reason.
"""
from __future__ import annotations

from typing import Any

STATUSES = ("supported", "unavailable", "unknown")

_CAP_KEYS = (
    "discover_models", "check_connection", "start_task", "stream_events",
    "resume_task", "cancel_task", "get_usage", "get_capabilities",
)

_MATRICES: dict[str, dict[str, Any]] = {
    "mock": {
        "label": "Mock（模拟平台，仅隔离测试）",
        "source": "simulated",
        "capabilities": {key: "supported" for key in _CAP_KEYS},
        "tools": {"mode": "simulated", "native": ["read_file", "write_file"], "bridge": [],
                  "detail": "模拟平台只写演示文件，不执行真实命令"},
        "reasoning": {"levels": ["low", "medium", "high"], "param": "simulated",
                      "mapping": {"low": "low", "medium": "medium", "high": "high"}},
        "limits": {"contextWindow": None, "maxOutputTokens": None},
        "session": {"streaming": True, "cancel": True, "steer": "unavailable", "resume": True,
                    "ephemeral": "unknown"},
        "billing": {"mode": "simulated", "source": "simulated", "balanceQuery": "unavailable",
                    "note": "模拟数据，不代表真实扣费"},
    },
    "codex": {
        "label": "OpenAI Codex（官方 App Server / CLI）",
        "source": "cli",
        "capabilities": {
            "discover_models": "supported", "check_connection": "supported", "start_task": "supported",
            "stream_events": "supported", "resume_task": "supported", "cancel_task": "supported",
            "get_usage": "supported", "get_capabilities": "supported",
        },
        "tools": {"mode": "native+controlled", "native": ["read_file", "write_file", "run_command", "git"],
                  "bridge": ["mcp_tool"], "detail": "原生工具由平台提供；MCP 经 QF 受控桥注入"},
        "reasoning": {"levels": "model_dependent", "param": "model_reasoning_effort / effort",
                      "mapping": {"low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh"}},
        "limits": {"contextWindow": None, "maxOutputTokens": None},
        "session": {"streaming": True, "cancel": True, "steer": "unavailable", "resume": True,
                    "ephemeral": "unknown", "ephemeralDetail": "conditional：仅在 schema 声明支持且一次性审计时临时化"},
        "billing": {"mode": "subscription_or_api", "source": "provider_reported", "balanceQuery": "supported",
                    "note": "订阅窗口由官方 App Server 返回；API Key 按配置单价估算"},
    },
    "workbuddy": {
        "label": "WorkBuddy / CodeBuddy（官方 CLI stream-json）",
        "source": "cli",
        "capabilities": {
            "discover_models": "supported", "check_connection": "supported", "start_task": "supported",
            "stream_events": "supported", "resume_task": "supported", "cancel_task": "supported",
            "get_usage": "unavailable", "get_capabilities": "supported",
        },
        "tools": {"mode": "native+controlled", "native": ["read_file", "write_file", "run_command"],
                  "bridge": ["mcp_tool", "connector_tool"], "detail": "原生工具由 --tools 白名单裁剪；MCP 经桥注入且需审批"},
        "reasoning": {"levels": ["minimal", "low", "medium", "high", "xhigh", "max"], "param": "--effort",
                      "mapping": {"minimal": "minimal", "low": "low", "medium": "medium", "high": "high",
                                  "xhigh": "xhigh", "max": "max"}},
        "limits": {"contextWindow": None, "maxOutputTokens": None},
        "session": {"streaming": True, "cancel": True, "steer": "unavailable", "resume": True,
                    "ephemeral": "unknown",
                    "steerDetail": "无原生中途插话；QF 通过控制意图在检查点暂停"},
        "billing": {"mode": "credits", "source": "provider_reported", "balanceQuery": "unavailable",
                    "note": "仅解析会话积分消耗；余额未知，可在控制台查看后手动补录"},
    },
    "openai_compatible": {
        "label": "OpenAI-compatible API（官方 DeepSeek / 兼容端点）",
        "source": "api",
        "capabilities": {
            "discover_models": "supported", "check_connection": "supported", "start_task": "supported",
            "stream_events": "supported", "resume_task": "unavailable", "cancel_task": "supported",
            "get_usage": "unavailable", "get_capabilities": "supported",
        },
        "tools": {"mode": "controlled_bridge", "native": [],
                  "bridge": ["read_file", "write_file", "diff", "verify"],
                  "detail": "仅 QF Workspace 受控工具；不执行 shell 或仓库脚本"},
        "reasoning": {"levels": ["low", "medium", "high"], "param": "reasoning_effort",
                      "mapping": {"low": "low", "medium": "medium", "high": "high"}},
        "limits": {"contextWindow": None, "maxOutputTokens": None},
        "session": {"streaming": True, "cancel": True, "steer": "unavailable", "resume": "unavailable",
                    "ephemeral": "unknown"},
        "billing": {"mode": "api", "source": "provider_reported", "balanceQuery": "unavailable",
                    "note": "按响应 usage 记录 token 与估算费用；余额以平台账单为准"},
    },
}


def matrix_for(kind: str) -> dict[str, Any]:
    if kind not in _MATRICES:
        return {
            "label": kind or "unknown", "source": "unknown",
            "capabilities": {key: "unknown" for key in _CAP_KEYS},
            "tools": {"mode": "unknown", "native": [], "bridge": [], "detail": "未登记平台"},
            "reasoning": {"levels": [], "param": "", "mapping": {}},
            "limits": {"contextWindow": None, "maxOutputTokens": None},
            "session": {"streaming": "unknown", "cancel": "unknown", "steer": "unknown",
                        "resume": "unknown", "ephemeral": "unknown"},
            "billing": {"mode": "unknown", "source": "unknown", "balanceQuery": "unknown", "note": "未登记平台"},
        }
    # Return a deep-ish copy so callers cannot mutate the module table.
    import copy

    return copy.deepcopy(_MATRICES[kind])


def contract_errors(kind: str, live: dict[str, str]) -> list[str]:
    """Compare an adapter's live capability map with the declared matrix."""
    matrix = matrix_for(kind)
    errors: list[str] = []
    declared = matrix.get("capabilities") or {}
    for key, value in live.items():
        if value not in ("available", "unavailable"):
            errors.append(f"{kind}:{key} 未声明状态（{value}）")
        d = declared.get(key)
        if d is None:
            continue
        if value == "available" and d == "unavailable":
            errors.append(f"{kind}:{key} 矩阵声明不可用但适配器返回 available")
        if value == "unavailable" and d == "supported":
            errors.append(f"{kind}:{key} 矩阵声明可用但适配器返回 unavailable")
    for key in _CAP_KEYS:
        if key not in live:
            errors.append(f"{kind}:{key} 适配器未返回")
    for section in ("tools", "reasoning", "limits", "session", "billing"):
        if section not in matrix:
            errors.append(f"{kind}:{section} 缺失")
    for key in ("streaming", "cancel", "steer", "resume", "ephemeral"):
        value = (matrix.get("session") or {}).get(key)
        if isinstance(value, (str, bool)):
            status = "supported" if value is True else "unavailable" if value is False else value
            if status not in STATUSES:
                errors.append(f"{kind}:session.{key} 状态非法（{value}）")
    return errors


def public_matrix(kind: str, live: dict[str, str] | None = None, evidence_at: str | None = None) -> dict[str, Any]:
    matrix = matrix_for(kind)
    if live is not None:
        status_map = {"available": "supported", "unavailable": "unavailable"}
        for key, value in live.items():
            matrix["capabilities"][key] = status_map.get(value, "unknown")
    matrix["kind"] = kind
    matrix["evidenceAt"] = evidence_at
    matrix["contractErrors"] = contract_errors(kind, live) if live is not None else []
    return matrix


def kinds() -> list[str]:
    return list(_MATRICES)
