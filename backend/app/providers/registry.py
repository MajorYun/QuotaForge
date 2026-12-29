"""Provider adapter registry."""
from __future__ import annotations

from typing import Any

from .base import ProviderAdapter
from .codex import CodexAdapter
from .mock import MockAdapter
from .openai_compatible import OpenAICompatibleAdapter
from .workbuddy import WorkBuddyAdapter

ADAPTERS: dict[str, type[ProviderAdapter]] = {
    "mock": MockAdapter,
    "codex": CodexAdapter,
    "workbuddy": WorkBuddyAdapter,
    "openai_compatible": OpenAICompatibleAdapter,
}

PROVIDER_KINDS = [
    {
        "kind": "mock",
        "display_name": "Mock（模拟平台）",
        "is_mock": True,
        "description": "仅用于开发、测试与离线演示的模拟平台，不访问任何真实服务。",
        "auth_modes": ["none"],
        "default_config": {"scenario": "normal", "step_delay": 0.12},
        "config_fields": [
            {"key": "scenario", "label": "模拟场景", "type": "select",
             "options": ["normal", "slow", "test_fail_once", "audit_fail_once", "quota_exhausted",
                         "auth_expired", "crash_once"]},
            {"key": "step_delay", "label": "每步延迟（秒）", "type": "number"},
        ],
    },
    {
        "kind": "codex",
        "display_name": "OpenAI Codex",
        "is_mock": False,
        "description": "通过官方 codex CLI（codex exec --json）执行任务；支持 ChatGPT 官方登录与 API Key 两种方式，订阅额度与 API 计费分开记录。",
        "auth_modes": ["chatgpt_login", "api_key"],
        "default_config": {"cli_path": "codex", "sandbox_mode": "workspace-write"},
        "config_fields": [
            {"key": "cli_path", "label": "CLI 路径", "type": "text"},
            {"key": "sandbox_mode", "label": "沙盒模式", "type": "select",
             "options": ["workspace-write", "read-only"]},
            {"key": "default_model", "label": "默认模型标识", "type": "text"},
            {"key": "timeout_seconds", "label": "超时（秒）", "type": "number"},
        ],
    },
    {
        "kind": "workbuddy",
        "display_name": "WorkBuddy / CodeBuddy",
        "is_mock": False,
        "description": "通过官方 codebuddy CLI（-p --output-format stream-json）执行任务，复用官方登录；积分余额以官方控制台为准，可手动补录。",
        "auth_modes": ["cli_login"],
        "default_config": {"cli_path": "codebuddy", "permission_mode": "auto"},
        "config_fields": [
            {"key": "cli_path", "label": "CLI 路径", "type": "text"},
            {"key": "permission_mode", "label": "权限模式", "type": "select",
             "options": ["auto", "acceptEdits", "dontAsk", "default"]},
            {"key": "default_model", "label": "默认模型标识", "type": "text"},
            {"key": "timeout_seconds", "label": "超时（秒）", "type": "number"},
        ],
    },
    {
        "kind": "openai_compatible",
        "display_name": "OpenAI-compatible API",
        "is_mock": False,
        "description": "用户自行配置的兼容 Chat Completions 的官方接口，适用于架构规划、审计与文档等文本任务；不直接修改仓库文件。",
        "auth_modes": ["api_key", "none"],
        "default_config": {"base_url": "", "include_usage": True},
        "config_fields": [
            {"key": "base_url", "label": "Base URL（需包含 /v1）", "type": "text"},
            {"key": "default_model", "label": "默认模型", "type": "text"},
            {"key": "timeout_seconds", "label": "超时（秒）", "type": "number"},
        ],
    },
]


def build_adapter(provider: Any, account: Any = None) -> ProviderAdapter:
    cls = ADAPTERS.get(provider.kind)
    if cls is None:
        raise ValueError(f"未知的 Provider 类型: {provider.kind}")
    return cls(provider, account)
