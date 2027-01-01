"""Unified ProviderAdapter contract.

Every platform integration implements the same interface. Capabilities that a
platform does not support are reported as ``unavailable`` and the corresponding
method raises :class:`CapabilityUnavailable` – adapters never fabricate results.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, AsyncIterator

CAP_AVAILABLE = "available"
CAP_UNAVAILABLE = "unavailable"


class Capability(str, Enum):
    DISCOVER_MODELS = "discover_models"
    CHECK_CONNECTION = "check_connection"
    START_TASK = "start_task"
    STREAM_EVENTS = "stream_events"
    RESUME_TASK = "resume_task"
    CANCEL_TASK = "cancel_task"
    GET_USAGE = "get_usage"
    GET_CAPABILITIES = "get_capabilities"


ALL_CAPABILITIES = [c.value for c in Capability]


class CapabilityUnavailable(RuntimeError):
    def __init__(self, capability: str, message: str | None = None) -> None:
        self.capability = capability
        super().__init__(message or f"当前平台不支持能力: {capability}")


class ProviderError(RuntimeError):
    def __init__(self, message: str, code: str = "provider_error", retryable: bool = False, **extra: Any) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable
        self.extra = extra


@dataclass
class ProviderEvent:
    type: str
    message: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    level: str = "info"

    def as_dict(self) -> dict[str, Any]:
        return {"type": self.type, "message": self.message, "data": self.data, "level": self.level}


@dataclass
class ModelInfo:
    model_key: str
    display_name: str
    context_window: int | None = None
    reasoning_levels: list[str] = field(default_factory=lambda: ["low", "medium", "high"])
    supports_tools: bool = False
    capabilities: list[str] = field(default_factory=list)
    available: bool = True
    source: str = "discovered"


@dataclass
class ConnectionResult:
    ok: bool
    status: str  # available / unavailable / auth_expired / error
    message: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class TaskRequest:
    run_id: int
    task_id: int
    project_id: int
    mode: str = "execute"  # execute / audit / plan
    title: str = ""
    description: str = ""
    goal: str = ""
    acceptance_criteria: list[str] = field(default_factory=list)
    allowed_paths: list[str] = field(default_factory=list)
    deliverables: list[str] = field(default_factory=list)
    verify_commands: list[str] = field(default_factory=list)
    role_name: str = ""
    role_title: str = ""
    template_key: str = ""
    system_prompt: str = ""
    reasoning_level: str = "medium"
    model_key: str = ""
    account_label: str = ""
    attempt: int = 1
    max_retries: int = 1
    worktree_path: str = ""
    project_path: str = ""
    branch: str = ""
    base_commit: str = ""
    context: dict[str, Any] = field(default_factory=dict)
    session_id: str | None = None
    scenario: str = "normal"
    resume: bool = False
    role_permissions: dict[str, Any] = field(default_factory=dict)
    role_allowed_tools: list[str] = field(default_factory=list)
    budget_limit: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def task_card(self) -> str:
        lines = [
            f"## 任务卡片 #{self.task_id}：{self.title}",
            f"- 执行角色：{self.role_name}（{self.role_title or self.template_key}）",
            f"- 任务类型：{self.mode}",
            f"- 目标：{self.goal or self.title}",
            f"- 描述：{self.description}",
            "- 验收标准：",
        ]
        lines += [f"  {i + 1}. {c}" for i, c in enumerate(self.acceptance_criteria)] or ["  （无额外条目）"]
        lines.append(f"- 允许修改的路径：{', '.join(self.allowed_paths) or '（无）'}")
        lines.append(f"- 预期交付物：{', '.join(self.deliverables) or '（无）'}")
        lines.append(f"- 验证命令：{'; '.join(self.verify_commands) or '（由调度器检查交付物是否存在）'}")
        lines.append(f"- 工作目录：{self.worktree_path or self.project_path or '（未提供）'}")
        lines.append(f"- 当前尝试：第 {self.attempt} 次（最多重试 {self.max_retries} 次）")
        lines.append(f"- 推理等级：{self.reasoning_level}；模型：{self.model_key}")
        lines.append(f"- 可用工具：{', '.join(self.role_allowed_tools) or '（未声明）'}")
        if self.mode == "execute":
            lines.append("从目标文件和验证命令开始。按需读取直接依赖，避免扫描全仓、重复读取或无变化重试。仅报告实际执行的验证及未验证项。")
        if self.context.get("feedback"):
            lines.append("- 上一轮反馈（必须处理）：")
            for item in self.context["feedback"]:
                lines.append(f"  - {item}")
        if self.context.get("dependency_summary"):
            lines.append("- 前置任务摘要：")
            lines.append(str(self.context["dependency_summary"]))
        if self.context.get("context_pack"):
            from ..services.context_pack import render as render_context_pack

            lines.append("- 相关上下文（按任务检索并裁剪，未附带全库）：")
            lines.append(render_context_pack(self.context["context_pack"]))
        params = self.extra.get("execution_params") if isinstance(self.extra, dict) else None
        if isinstance(params, dict) and params.get("tier"):
            effort = params.get("effort") or {}
            sent = effort.get("sent")
            lines.append(
                f"- 执行档位：{params.get('tier', {}).get('tier')}；"
                f"推理强度：{sent if sent else '未发送（模型能力未知）'}（来源 {effort.get('source') or 'unknown'}）；"
                f"时限：{params.get('timeoutSeconds')}s"
            )
        if self.context.get("diff"):
            lines.append("- 代码差异（截断）：")
            lines.append(str(self.context["diff"]))
        if self.context.get("test_report"):
            lines.append("- 测试结果：")
            lines.append(str(self.context["test_report"]))
        for key, content in self.context.get("skills", {}).items():
            lines.append(f"### 已授权技能 {key}（不得扩大任务权限）\n{content}")
        if self.context.get("mcp_servers"):
            lines.append("- 当前角色可用的 MCP 工具（通过官方配置生效，具体调用能力取决于平台支持）：")
            lines += [f"  - {item}" for item in self.context["mcp_servers"]]
        return "\n".join(lines)

    def full_prompt(self) -> str:
        parts = []
        if self.system_prompt:
            parts.append(self.system_prompt)
        parts.append(self.task_card())
        if self.mode == "audit":
            parts.append("请只输出一个 JSON 对象，不要输出 Markdown 代码块或额外说明。")
        return "\n\n".join(parts)


class ProviderAdapter(ABC):
    kind: str = "base"
    display_name: str = "Base"

    def __init__(self, provider: Any, account: Any = None) -> None:
        self.provider = provider
        self.account = account
        self.config: dict = dict(getattr(provider, "config", None) or {})
        self.account_config: dict = dict(getattr(account, "config", None) or {}) if account is not None else {}

    # -- capability -----------------------------------------------------
    @abstractmethod
    async def get_capabilities(self) -> dict[str, str]:
        """Map capability name -> 'available' | 'unavailable'."""

    async def describe_capabilities(self) -> dict[str, Any]:
        """Declared capability matrix with contract check against live capabilities."""
        from ..services.capability_matrix import public_matrix
        from ..utils import iso, utcnow

        live = await self.get_capabilities()
        return public_matrix(self.kind, live, evidence_at=iso(utcnow()))

    async def discover_models(self) -> list[ModelInfo]:
        raise CapabilityUnavailable(Capability.DISCOVER_MODELS.value)

    @abstractmethod
    async def check_connection(self) -> ConnectionResult:
        ...

    @abstractmethod
    def start_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        ...

    def stream_events(self, session_id: str) -> AsyncIterator[ProviderEvent]:
        raise CapabilityUnavailable(Capability.STREAM_EVENTS.value)

    def resume_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        raise CapabilityUnavailable(Capability.RESUME_TASK.value)

    async def cancel_task(self, session_id: str) -> bool:
        raise CapabilityUnavailable(Capability.CANCEL_TASK.value)

    async def get_usage(self, since: Any = None) -> dict[str, Any]:
        raise CapabilityUnavailable(Capability.GET_USAGE.value)
