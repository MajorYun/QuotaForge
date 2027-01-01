"""Execution tiering and effective model-parameter resolution (P1-01).

Resolution order for reasoning effort (highest first):
explicit task override > explicit role config > task tier default > provider
default > built-in default. The resolved value is then intersected with what
the model actually declares; unknown capabilities are never faked: the value
is reported as ``sent: null`` with an explicit degradation reason instead of
passing an invented flag to the provider.
"""
from __future__ import annotations

from typing import Any

from .watchdog import TIERS

EFFORT_ORDER = ("minimal", "low", "medium", "high", "xhigh", "max")
# Model-facing reasoning levels that map onto the canonical effort ladder.
_LEVEL_ALIASES = {
    "minimal": "minimal", "none": "low", "low": "low", "medium": "medium",
    "high": "high", "xhigh": "xhigh", "max": "max",
}
DEFAULT_TIER_ORDER = ("S", "M", "L")

GOVERNANCE_WORDS = ("跨模块", "架构", "重构", "迁移", "跨平台", "多模块", "全仓", "安全", "授权", "预算")
SMALL_WORDS = ("文案", "单点", "注释", "错别字", "文案调整", "文档修改")


def normalize_effort(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    return _LEVEL_ALIASES.get(key)


def _levels_from(raw: Any) -> list[str] | None:
    """Return canonical supported levels, or ``None`` when the model is unknown."""
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)):
        levels: list[str] = []
        for item in raw:
            level = normalize_effort(item)
            if level and level not in levels:
                levels.append(level)
        if not levels:
            return None
        return sorted(levels, key=EFFORT_ORDER.index)
    return None


def model_levels(model: Any) -> list[str] | None:
    """Supported reasoning levels declared by the model record (None = unknown)."""
    if model is None:
        return None
    raw = getattr(model, "reasoning_levels", None)
    levels = _levels_from(raw)
    if levels is not None:
        return levels
    # Built-in mock models declare explicit levels; real records with an empty
    # list mean discovery did not report capabilities, so stay unknown.
    return None


def classify_tier(*, task_type: str = "", risk: str = "", paths: list[str] | None = None,
                  deliverables: list[str] | None = None, title: str = "", description: str = "",
                  tools: list[str] | None = None, override: str | None = None) -> dict:
    """Score a task into S / M / L with explicit reasons (shown to the CEO)."""
    if override in TIERS:
        return {"tier": override, "score": None, "reasons": [f"显式指定档位 {override}"], "overridden": True}
    score = 0
    reasons: list[str] = []
    targets = list(dict.fromkeys([*(paths or []), *(deliverables or [])]))
    if len(targets) >= 6:
        score += 3
        reasons.append(f"涉及 {len(targets)} 个目标路径")
    elif len(targets) >= 3:
        score += 2
        reasons.append(f"涉及 {len(targets)} 个目标路径")
    elif len(targets) == 2:
        score += 1
        reasons.append("涉及 2 个目标路径")
    kind = (task_type or "").strip().lower()
    if kind == "governance":
        score += 3
        reasons.append("治理类任务（授权/预算/计费/安全）")
    elif kind == "development":
        score += 1
        reasons.append("代码开发类任务")
    elif kind == "analysis":
        score += 1
        reasons.append("分析类任务")
    level = (risk or "").strip().lower()
    if level in ("high", "critical"):
        score += 3
        reasons.append(f"风险等级 {level}")
    elif level == "medium":
        score += 1
        reasons.append("风险等级 medium")
    text = f"{title} {description}"
    if any(word in text for word in GOVERNANCE_WORDS):
        score += 2
        reasons.append("标题/描述包含跨模块、架构或治理关键词")
    if any(word in text for word in SMALL_WORDS) and len(targets) <= 2:
        score -= 1
        reasons.append("小范围文案/单点修复")
    tool_set = set(tools or [])
    if "run_commands" in tool_set:
        score += 1
        reasons.append("需要运行命令")
    if score >= 4:
        tier = "L"
    elif score >= 1:
        tier = "M"
    else:
        tier = "S"
    return {"tier": tier, "score": score, "reasons": reasons or ["默认小任务档位"], "overridden": False}


def _clamp(level: str, supported: list[str]) -> tuple[str, bool]:
    if level in supported:
        return level, False
    target = EFFORT_ORDER.index(level)
    best = min(supported, key=lambda item: (abs(EFFORT_ORDER.index(item) - target), -EFFORT_ORDER.index(item)))
    return best, True


def resolve_params(task: Any, role: Any, model: Any, provider: Any, *,
                   platform_timeout_seconds: float | None = None,
                   grant_remaining_seconds: float | None = None,
                   budget_seconds: float | None = None,
                   adapter: Any = None) -> dict:
    """Compute requested / resolved / sent parameters plus timeout derivation.

    Returns a JSON-serialisable dict stored on the task execution plan and run
    snapshot; ``confirmed`` stays null until the provider reports it back.
    """
    plan = dict(getattr(task, "execution_plan", None) or {})
    task_type = str(plan.get("taskType") or "")
    risk = str(plan.get("risk") or "")
    tier_info = classify_tier(
        task_type=task_type, risk=risk,
        paths=list(getattr(task, "allowed_paths", None) or []),
        deliverables=list(getattr(task, "deliverables", None) or []),
        title=str(getattr(task, "title", "") or ""), description=str(getattr(task, "description", "") or ""),
        tools=list(getattr(role, "allowed_tools", None) or []),
        override=plan.get("tier") if isinstance(plan.get("tier"), str) else None,
    )
    tier = tier_info["tier"]
    tier_limits = dict(TIERS[tier])

    # 1) reasoning effort with explicit precedence
    requested: str | None = None
    source = "default"
    task_effort = normalize_effort(plan.get("effort"))
    role_effort = normalize_effort(getattr(role, "reasoning_level", None))
    provider_effort = normalize_effort((getattr(provider, "config", None) or {}).get("effort"))
    if task_effort:
        requested, source = task_effort, "task_override"
    elif role_effort:
        requested, source = role_effort, "role_config"
    elif normalize_effort(tier_limits.get("effort")):
        requested, source = normalize_effort(tier_limits.get("effort")), "tier"
    elif provider_effort:
        requested, source = provider_effort, "provider"
    else:
        requested, source = "medium", "default"

    supported = model_levels(model)
    kind = str(getattr(provider, "kind", "") or "")
    config = getattr(provider, "config", None) or {}
    tool_actions = {"write_files", "write_docs", "write_tests", "write_assets", "run_tests", "run_commands"}
    uses_tools = bool(set(getattr(role, "allowed_tools", None) or []) & tool_actions)
    # Native agent CLIs (codex/workbuddy) and the simulated mock platform supply
    # their own tool channel. Only the chat-only OpenAI-compatible API depends on
    # a model-side tool capability, and it needs the controlled workspace bridge
    # explicitly enabled; otherwise a coding task can only spin without tools.
    needs_tools = uses_tools and kind == "openai_compatible"
    tools_supported = getattr(model, "supports_tools", None) if model is not None else None
    blocked_reason = ""
    if needs_tools and config.get("workspace_tools") is not True:
        blocked_reason = "tools_unsupported"
    degraded_reason = ""
    sent: str | None
    if supported is None:
        sent = None
        degraded_reason = "model_reasoning_unknown"
    else:
        sent, clamped = _clamp(requested, supported)
        if clamped:
            degraded_reason = "effort_clamped_to_model_support"
    status = "blocked" if blocked_reason else ("unknown" if sent is None else "sent")
    if blocked_reason:
        degraded_reason = blocked_reason

    # 2) bounded timeouts: min(platform, task, grant remaining, budget derived)
    components: dict[str, float | None] = {
        "platform": float(platform_timeout_seconds) if platform_timeout_seconds and platform_timeout_seconds > 0 else None,
        "tierDeadline": float(tier_limits["deadlineSeconds"]) + float(plan.get("extensionSeconds") or 0),
        "taskOverride": None,
        "grantRemaining": float(grant_remaining_seconds) if grant_remaining_seconds is not None else None,
        "budgetDerived": float(budget_seconds) if budget_seconds is not None else None,
    }
    override_timeout = plan.get("timeoutSeconds")
    if isinstance(override_timeout, (int, float)) and not isinstance(override_timeout, bool) and 0 < override_timeout <= 3600:
        components["taskOverride"] = float(override_timeout)
    present = {k: v for k, v in components.items() if v is not None and v > 0}
    timeout_source = min(present, key=lambda k: present[k]) if present else "default"
    resolved_timeout = int(present[timeout_source]) if present else 1800
    if resolved_timeout < 1:
        resolved_timeout = 1
    tier_limits["deadlineSeconds"] = min(tier_limits["deadlineSeconds"], resolved_timeout)

    # 3) tool mode from adapter capability matrix when available
    tool_mode = "controlled"
    try:
        from .capability_matrix import matrix_for
        tool_mode = str(matrix_for(kind).get("tools", {}).get("mode", tool_mode))
    except Exception:
        pass

    params = {
        "tier": {
            "tier": tier, "score": tier_info["score"], "reasons": tier_info["reasons"],
            "overridden": tier_info["overridden"],
        },
        "effort": {
            "requested": requested, "requestedSource": source,
            "resolved": sent if sent is not None else requested,
            "sent": sent,
            "confirmed": None,
            "status": status,
            "degradedReason": degraded_reason or None,
            "source": source,
            "modelSupported": supported,
            "modelCapabilityKnown": supported is not None,
            "toolsRequired": needs_tools,
            "toolsSupported": tools_supported,
            "blocked": bool(blocked_reason),
        },
        "timeoutSeconds": resolved_timeout,
        "timeout": {
            "resolved": resolved_timeout,
            "source": timeout_source,
            "components": components,
        },
        "toolsMode": tool_mode,
        "guard": {"tier": tier, "limits": tier_limits},
    }
    return params


def apply_to_request(req: Any, params: dict) -> None:
    """Attach resolved parameters to a TaskRequest without fabricating flags."""
    effort = params.get("effort") or {}
    sent = effort.get("sent")
    req.extra["execution_params"] = params
    req.extra["effective_effort"] = sent
    # When the model capability is unknown we must not send a made-up level.
    req.reasoning_level = sent or ""
    req.extra["timeout_seconds"] = params.get("timeoutSeconds")


def timeout_of(params: dict, fallback: float) -> float:
    value = params.get("timeoutSeconds")
    try:
        number = float(value)
    except (TypeError, ValueError):
        return float(fallback)
    return max(1.0, min(float(fallback), number)) if fallback and fallback > 0 else max(1.0, number)
