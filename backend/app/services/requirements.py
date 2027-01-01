"""On-demand team preflight shared by API, planner and execution gates.

Requirements are derived from the actual task type, touched paths, tools and
risk. A low-risk label cannot bypass code-review/security requirements when
code paths or dangerous tools are involved.
"""
from __future__ import annotations

from pathlib import PurePosixPath

from sqlalchemy import select

from ..models import Account, ModelRecord, Provider, Role
from .prompts import ROLE_TEMPLATE_BY_KEY

CODE_SUFFIXES = {".py", ".ts", ".tsx", ".js", ".jsx", ".rust", ".rs", ".go", ".css", ".html", ".sql"}
GOVERNANCE_KEYWORDS = ("billing", "quota", "secret", "credential", "auth", "billing", "update", "install",
                       "extension", "mcp", "connector", "budget", "ceo", "sign", "policy",
                       "授权", "计费", "更新", "扩展", "密钥")
DANGEROUS_TOOLS = {"run_commands", "write_files", "edit_files", "git_push", "terminal"}

CAPABILITY_BY_TEMPLATE = {
    "architect": {"analysis", "planning"},
    "art_director": {"design", "editing"},
    "developer": {"coding", "analysis", "writing"},
    "qa": {"testing", "analysis"},
    "reviewer": {"code_review"},
    "release_engineer": {"writing", "docs", "editing"},
    "security_engineer": {"security_review"},
}

TEMPLATE_BY_CAPABILITY = {
    "writing": "release_engineer",
    "editing": "art_director",
    "testing": "qa",
    "security_review": "security_engineer",
    "code_review": "reviewer",
    "coding": "developer",
}

FIX_ROUTES = {
    "writing": "团队 → 文档与发布工程师：绑定已授权模型",
    "editing": "团队 → 美术总监/发布工程师：配置可用模型",
    "testing": "团队 → 测试工程师：绑定已授权模型",
    "security_review": "团队 → 安全工程师：选择已授权 DeepSeek 模型",
    "code_review": "团队 → 代码审计员：绑定独立审计模型",
    "coding": "团队 → 开发工程师：绑定已授权模型",
    "analysis": "团队 → 架构师/开发：配置可用模型",
    "planning": "团队 → 架构师：配置可用模型",
}

GATES = {
    "writing": ["指定答案或文稿", "检查清单"],
    "docs_style": ["目标文件差异", "渲染或排版证据"],
    "development": ["受托双审（安全预审 + 独立代码审计）", "全部目标差异", "验证命令与退出码", "审查结论绑定提交"],
    "governance": ["安全预审在先", "独立审计", "必要的主人审批"],
}


def classify(task_type: str | None, risk: str | None, paths: list[str] | None, tools: list[str] | None) -> tuple[str, str, str]:
    """Return (normalized taskType, risk, reason for escalation)."""
    paths = [str(p).replace("\\", "/") for p in (paths or [])]
    tools = set(tools or [])
    lowered = [p.lower() for p in paths]
    code = any(PurePosixPath(p).suffix.lower() in CODE_SUFFIXES for p in lowered)
    governance = any(any(k in p for k in GOVERNANCE_KEYWORDS) for p in lowered) or bool(tools & {"git_push", "install_extensions"})
    kind = (task_type or "").strip().lower()
    requested_risk = (risk or "normal").strip().lower()
    if requested_risk not in ("low", "normal", "high", "critical"):
        requested_risk = "normal"
    reason = ""
    if kind in ("", "auto"):
        if code or tools & {"write_files", "edit_files", "run_commands"}:
            kind = "development"
        elif paths and all(p.startswith(("docs/", "assets/")) for p in paths):
            kind = "docs_style"
        else:
            kind = "writing"
    if kind in ("code", "dev", "development", "multi_file"):
        kind = "development"
    if governance and kind in ("writing", "analysis", "docs_style"):
        kind = "governance" if requested_risk in ("high", "critical") else "development"
    if governance:
        reason = "涉及计费、授权、更新、扩展或危险工具，提升为治理级审查"
        kind = "governance" if kind in ("governance", "development") else kind
    if code and kind in ("writing", "analysis", "docs_style"):
        kind = "development"
        reason = reason or "目标包含代码路径，写作标签不能绕过开发双审"
    if requested_risk == "low" and (code or tools & DANGEROUS_TOOLS) and kind in ("writing", "analysis", "docs_style"):
        kind = "development"
        reason = reason or "实际路径/工具触发风险提升"
    if kind in ("development", "governance") and requested_risk == "low":
        requested_risk = "normal"
        if not reason:
            reason = "开发任务最低按普通风险处理"
    if kind == "governance" and requested_risk in ("low", "normal"):
        requested_risk = "high"
    return kind, requested_risk, reason


def required_capabilities(kind: str) -> list[str]:
    if kind in ("writing", "analysis"):
        return ["writing" if kind == "writing" else "analysis"]
    if kind == "docs_style":
        return ["editing"]
    if kind == "development":
        return ["coding", "security_review", "code_review", "testing"]
    if kind == "governance":
        return ["coding", "security_review", "code_review", "testing", "planning"]
    return ["analysis"]


def role_capabilities(role: Role) -> set[str]:
    caps = set(CAPABILITY_BY_TEMPLATE.get(role.template_key, set()))
    if role.template_key == "custom":
        perms = role.permissions or {}
        tools = set(role.allowed_tools or [])
        if perms.get("edit_files") or tools & {"write_file", "edit_file", "edit_files"}:
            caps.update({"coding", "analysis"})
        if perms.get("run_commands"):
            caps.add("testing")
        if not caps:
            caps.add("analysis")
    return caps


def estimated_limits(kind: str, paths: list[str], risk: str) -> dict:
    count = len(paths or [])
    if kind in ("writing", "analysis"):
        tier = "S"
    elif count <= 2 and risk in ("low", "normal"):
        tier = "S" if count <= 1 else "M"
    elif count <= 5:
        tier = "M"
    else:
        tier = "L"
    limits = {
        "S": dict(effort="low", noProgressSeconds=45, firstArtifactSeconds=90, deadlineSeconds=180, maxTools=8, maxTurns=3),
        "M": dict(effort="medium", noProgressSeconds=90, firstArtifactSeconds=240, deadlineSeconds=600, maxTools=24, maxTurns=6),
        "L": dict(effort="high", noProgressSeconds=180, firstArtifactSeconds=480, deadlineSeconds=1200, maxTools=48, maxTurns=10),
    }
    return {"tier": tier, **limits[tier]}


async def preflight(db, team, task_type: str | None = None, risk: str | None = None,
                    paths: list[str] | None = None, tools: list[str] | None = None) -> dict:
    kind, normalized_risk, reason = classify(task_type, risk, paths, tools)
    caps = required_capabilities(kind)
    roles = list(await db.scalars(select(Role).where(Role.team_id == team.id).order_by(Role.id)))

    async def role_ready(role: Role) -> tuple[bool, str]:
        if role.account_id is None or role.model_id is None or role.provider_id is None:
            return False, "未绑定账号或模型"
        provider = await db.get(Provider, role.provider_id)
        account = await db.get(Account, role.account_id)
        model = await db.get(ModelRecord, role.model_id)
        if not provider or not provider.enabled:
            return False, "平台不可用或已禁用"
        if provider.is_mock:
            from .pool import mock_enabled
            if not mock_enabled():
                return False, "生产环境禁用模拟平台"
        if not account or account.provider_id != provider.id or account.status != "active":
            return False, "账号不可用"
        if not model or model.provider_id != provider.id or not model.available:
            return False, "模型不可用"
        return True, ""

    required, missing, candidates = [], [], []
    for cap in caps:
        template = TEMPLATE_BY_CAPABILITY.get(cap)
        matching = [r for r in roles if cap in role_capabilities(r)]
        ready_roles = []
        for role in matching:
            ready, why = await role_ready(role)
            entry = {
                "roleId": role.id, "roleName": role.name, "templateKey": role.template_key,
                "capability": cap, "ready": ready, "reason": why,
            }
            candidates.append(entry)
            if ready:
                ready_roles.append(role)
        required.append({"capability": cap, "roleTemplate": template})
        if not ready_roles:
            expected_role = matching[0] if matching else None
            tpl = ROLE_TEMPLATE_BY_KEY.get(template or "")
            role_id = expected_role.id if expected_role else None
            role_name = expected_role.name if expected_role else (tpl["name"] if tpl else template)
            why = "团队缺少该角色" if not matching else "角色缺少可用模型"
            missing.append({
                "roleId": role_id, "roleName": role_name, "capability": cap,
                "reason": why, "fixRoute": FIX_ROUTES.get(cap, "团队 → 角色配置：绑定可用模型"),
            })
    # Independence: reviewer/security roles must be distinct from the developer role.
    if kind in ("development", "governance"):
        dev_ids = {c["roleId"] for c in candidates if c["capability"] == "coding" and c["ready"]}
        for cap in ("code_review", "security_review"):
            if any(c["roleId"] in dev_ids for c in candidates if c["capability"] == cap and c["ready"]):
                missing.append({
                    "roleId": None, "roleName": cap, "capability": cap,
                    "reason": "审查角色必须独立于开发执行者",
                    "fixRoute": FIX_ROUTES.get(cap, "团队 → 角色配置"),
                })
    return {
        "taskType": kind,
        "risk": normalized_risk,
        "riskReason": reason or None,
        "required": required,
        "missing": missing,
        "candidates": candidates,
        "estimatedLimits": estimated_limits(kind, paths or [], normalized_risk),
        "deliveryGate": GATES.get(kind, GATES["writing"]),
        "ready": not missing,
    }
