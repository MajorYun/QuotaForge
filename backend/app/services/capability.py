"""Capability centre domain: expert category taxonomy, skill registry and provider
capability matrix.

Everything here is honest static metadata + real DB state. Nothing is invented:

* Expert categories map onto the existing role templates (``ROLE_TEMPLATES``) —
  the six templates are real executable configurations, and custom roles are
  real rows in the ``roles`` table. Categories that have no template are marked
  ``source="template_missing"`` so the UI never claims a built-in expert exists
  when the backend has none.
* Skills have no install/execute backend yet (see ``extensions_summary``). The
  registry below is the *local* read-only view of the skill packs that ship in
  the repository (if any). A skill row without a filesystem source is reported
  with ``status="unavailable"`` rather than being fabricated.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Expert categories (12 domains requested by the product spec)
# ---------------------------------------------------------------------------
EXPERT_CATEGORIES: list[dict[str, str]] = [
    {"key": "product", "label": "产品", "description": "需求分析、路线图与验收标准"},
    {"key": "architecture", "label": "架构", "description": "系统设计、模块边界与接口契约"},
    {"key": "frontend", "label": "前端", "description": "界面实现、交互与可访问性"},
    {"key": "backend", "label": "后端", "description": "服务、数据模型与接口实现"},
    {"key": "uiux", "label": "UI/UX", "description": "视觉体系、信息架构与体验评审"},
    {"key": "art", "label": "美术", "description": "视觉资源、插画与素材规范"},
    {"key": "qa", "label": "测试", "description": "测试策略、用例与缺陷验证"},
    {"key": "security", "label": "安全", "description": "威胁建模、凭据与权限审计"},
    {"key": "ops", "label": "运维", "description": "发布、部署与运行监控"},
    {"key": "database", "label": "数据库", "description": "数据建模、迁移与查询优化"},
    {"key": "writing", "label": "写作", "description": "文档、说明与用户文案"},
    {"key": "research", "label": "学术科研", "description": "文献综述、实验设计与论证"},
]

# Role templates that exist in ``services.prompts.ROLE_TEMPLATES`` and the
# categories they legitimately cover. A template may cover more than one
# category (e.g. the architect template also serves the architecture domain).
TEMPLATE_CATEGORY_MAP: dict[str, list[str]] = {
    "architect": ["architecture", "product"],
    "art_director": ["art", "uiux"],
    "developer": ["frontend", "backend"],
    "qa": ["qa"],
    "reviewer": ["security", "architecture"],
    "release_engineer": ["ops", "writing"],
}

# Categories that legitimately have no built-in template in this repository.
# They are reported explicitly instead of being silently dropped or faked.
CATEGORY_TEMPLATE_HONESTY: dict[str, str] = {
    "database": "仓库暂无数据库专用角色模板，可基于「开发工程师」模板创建自定义专家。",
    "research": "仓库暂无学术科研专用角色模板，可基于「技术总监」模板创建自定义专家。",
    "uiux": "UI/UX 目前由「美术总监」模板覆盖（视觉体系与体验评审），如需独立专家可自定义。",
    "writing": "写作目前由「发布工程师」模板覆盖（文档与发布说明），如需独立专家可自定义。",
}

# Tool names the product spec asks experts to configure. This is the *real*
# allowed_tools vocabulary: every value used by ``ROLE_TEMPLATES`` must be
# present here (``test_expert_tool_vocabulary_covers_role_templates`` enforces
# it), plus the MCP tool namespace (``mcp:<server>[:<tool>]``) and the UI-level
# tool keys requested by the product spec.
EXPERT_TOOL_KEYS: list[dict[str, str]] = [
    {"key": "read_files", "label": "读取文件", "description": "读取项目内允许路径的文件"},
    {"key": "write_files", "label": "写入文件", "description": "在允许路径内创建或修改文件"},
    {"key": "write_docs", "label": "写文档", "description": "产出说明、计划与文档"},
    {"key": "write_assets", "label": "写资源", "description": "产出图片、图标等资源文件"},
    {"key": "run_tests", "label": "运行测试", "description": "执行受守卫白名单约束的验证命令"},
    {"key": "run_commands", "label": "运行命令", "description": "执行受守卫白名单约束的命令"},
    {"key": "propose_plan", "label": "生成计划", "description": "拆分任务并给出验收标准"},
    {"key": "review", "label": "审查", "description": "审查产出并给出结论"},
    {"key": "image_generation", "label": "图像生成", "description": "调用图像生成工具（若平台支持）"},
    # Values that already appear in ROLE_TEMPLATES.allowed_tools (kept verbatim so
    # template configs never carry tool names missing from the vocabulary).
    {"key": "write_tests", "label": "编写测试", "description": "编写或补充自动化测试用例"},
    {"key": "inspect_diff", "label": "检查变更", "description": "阅读代码差异与受影响文件"},
    {"key": "report_findings", "label": "报告问题", "description": "输出审查发现与问题清单"},
    {"key": "changelog", "label": "生成变更记录", "description": "产出发布说明与变更日志"},
]

EXPERT_TOOL_KEY_SET: frozenset[str] = frozenset(t["key"] for t in EXPERT_TOOL_KEYS)


def category_label(key: str) -> str:
    for c in EXPERT_CATEGORIES:
        if c["key"] == key:
            return c["label"]
    return "未分类"


def categories_for_template(template_key: str) -> list[str]:
    return list(TEMPLATE_CATEGORY_MAP.get(template_key, []))


def templates_for_category(category: str) -> list[str]:
    return [k for k, cats in TEMPLATE_CATEGORY_MAP.items() if category in cats]


def honesty_for_category(category: str) -> str:
    return CATEGORY_TEMPLATE_HONESTY.get(category, "")


# ---------------------------------------------------------------------------
# Skills registry (local read-only view; no install/execute backend yet)
# ---------------------------------------------------------------------------
SKILL_CATEGORIES: list[dict[str, str]] = [
    {"key": "design", "label": "设计美化", "description": "界面视觉、排版与体验打磨"},
    {"key": "architecture", "label": "软件架构", "description": "架构设计、模块拆分与接口契约"},
    {"key": "development", "label": "编程开发", "description": "实现、重构与代码生成"},
    {"key": "quality", "label": "工程质量", "description": "测试、审查与质量门禁"},
    {"key": "writing", "label": "写作", "description": "文档、说明与用户文案"},
    {"key": "research", "label": "学术科研", "description": "文献、实验与论证"},
    {"key": "productivity", "label": "执行效率", "description": "流程自动化与工作提效"},
]

# A skill pack present in the repository. Only entries backed by a real
# ``SKILL.md`` path in the repo are listed with ``status="installed"``.
SKILLS_REGISTRY: list[dict[str, Any]] = [
    {
        "key": "impeccable",
        "name": "Impeccable 前端设计",
        "category": "design",
        "summary": "避免泛 AI 审美的前端设计规范与审查流程，覆盖排版、色彩、空间与动效。",
        "scenarios": ["界面重设计", "视觉走查", "设计系统规范化"],
        "example": "用它审查一个设置页面的层级与留白，给出可执行的 CSS 调整。",
        "source": "local",
        "source_ref": ".workbuddy/skills/impeccable/SKILL.md",
        "version": "local",
        "license": "Apache-2.0",
        "dependencies": [],
        "platforms": ["windows", "macos", "linux"],
        "status": "installed",
        "enabled": True,
        "note": "随仓库本地提供，未经过第三方安装与审核流程。",
    },
    {
        "key": "openai-docs",
        "name": "OpenAI 官方文档检索",
        "category": "research",
        "summary": "检索 OpenAI 官方文档以获得最新的平台 API 与工具链信息。",
        "scenarios": ["模型与 API 选型", "官方能力核对"],
        "example": "查询 Responses API 的最新参数并给出引用来源。",
        "source": "openai",
        "source_ref": "openai-docs",
        "version": "runtime",
        "license": "vendor",
        "dependencies": ["Codex 官方运行时"],
        "platforms": ["windows", "macos", "linux"],
        "status": "external",
        "enabled": False,
        "note": "由平台运行时提供；是否可用取决于当前登录的官方客户端，本机未验证。",
    },
]

# Honest capability flags for the Skills module. When the backend has no
# install/update/rollback endpoints, the UI must show them as unavailable
# instead of faking success.
SKILLS_CAPABILITIES: dict[str, dict[str, Any]] = {
    "read": {"state": "available", "note": "读取已登记的技能清单（内置本地技能 + 托管技能）。"},
    "read_file": {"state": "available", "note": "读取技能目录内 SKILL.md 原文与附件（只读，限允许根目录内）。"},
    "attachments": {"state": "available", "note": "列出技能目录内的附件与脚本清单（只读，不含文件内容）。"},
    "edit_skill_md": {"state": "available", "note": "写入托管技能目录内的文本文件（含 SKILL.md），带 sha256 冲突检测与版本快照；仓库/用户目录技能保持只读。"},
    "install": {"state": "available", "note": "从本机目录导入托管技能（需包含 SKILL.md）；Git 拉取待工件核验。"},
    "import": {"state": "available", "note": "上传 zip 压缩包导入为托管技能（拒绝越界路径）。"},
    "export": {"state": "available", "note": "把技能目录与元数据打包为 zip 导出。"},
    "update": {"state": "available", "note": "用新的 zip 包或本机目录更新托管技能，旧版本保留快照。"},
    "rollback": {"state": "available", "note": "回滚到历史版本快照。"},
    "uninstall": {"state": "available", "note": "卸载托管技能并解除专家启用绑定。"},
    "enable_scope": {"state": "available", "note": "保存专家与项目范围；未经工件审核的技能不会自动交给真实模型。"},
}

# Local skill directories are probed on every request: a skill is only reported
# as ``installed`` when a real ``SKILL.md`` exists on this machine. Repository
# checkout first, then the per-user WorkBuddy skill directory.
REPO_ROOT = Path(__file__).resolve().parents[3]
SKILL_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
MAX_SKILL_FILE_BYTES = 1_000_000
MAX_SKILL_FILES = 200

# Registry key -> directory name under a skill root (only for skills that ship as
# real local packs; external runtime-provided skills are not probed).
LOCAL_SKILL_DIRS: dict[str, str] = {"impeccable": "impeccable"}


def skill_roots() -> list[Path]:
    """Directories that may contain local skill packs (existing ones only)."""
    candidates = [REPO_ROOT / ".workbuddy" / "skills", Path.home() / ".workbuddy" / "skills"]
    out: list[Path] = []
    for root in candidates:
        try:
            if root.is_dir():
                out.append(root.resolve())
        except OSError:
            continue
    return out


def managed_skills_root() -> Path:
    """Directory holding installed/managed skill packs (``<data_dir>/skills``)."""
    from ..config import get_settings

    return (get_settings().data_dir / "skills").resolve()


def managed_skill_dir(skill_key: str) -> Path | None:
    """Real directory of a managed skill when it exists on disk (path-jailed)."""
    if not SKILL_KEY_RE.match(skill_key or ""):
        return None
    root = managed_skills_root()
    candidate = (root / skill_key).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    if candidate.is_dir() and (candidate / "SKILL.md").is_file():
        return candidate
    return None


def resolve_skill_dir(skill_key: str) -> Path | None:
    """Resolve the real directory of a skill pack, or ``None`` if absent.

    Managed (installed/imported) skills under ``<data_dir>/skills`` take precedence; otherwise
    the bundled/user directories from ``LOCAL_SKILL_DIRS`` are probed.
    """
    managed = managed_skill_dir(skill_key)
    if managed is not None:
        return managed
    dirname = LOCAL_SKILL_DIRS.get(skill_key)
    if not dirname or not SKILL_KEY_RE.match(dirname):
        return None
    for root in skill_roots():
        candidate = (root / dirname).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            continue
        if candidate.is_dir() and (candidate / "SKILL.md").is_file():
            return candidate
    return None


def is_writable_skill(skill_key: str) -> bool:
    """Only managed skills (``<data_dir>/skills/<key>``) accept writes; bundled/user packs stay read-only."""
    return managed_skill_dir(skill_key) is not None


def _display_path(path: Path) -> str:
    """Display path: repo-relative when inside the repo, ``~/...`` when inside home, else absolute."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        pass
    try:
        return "~/" + resolved.relative_to(Path.home().resolve()).as_posix()
    except ValueError:
        return resolved.as_posix()


def skill_view(entry: dict[str, Any]) -> dict[str, Any]:
    """Registry entry with live-verified local state (never claims installed when absent)."""
    out = {k: v for k, v in entry.items() if k != "local_dir"}
    if entry.get("key") in LOCAL_SKILL_DIRS:
        skill_dir = resolve_skill_dir(entry["key"])
        if skill_dir is not None:
            from ..config import get_settings
            out["status"] = "installed" if get_settings().allow_mock else "quarantined"
            out["enabled"] = bool(get_settings().allow_mock)
            out["source_ref"] = _display_path(skill_dir / "SKILL.md")
            out["note"] = "本机检测到真实 SKILL.md；可查看。未经工件、来源及权限核验的技能暂不注入真实模型。"
        else:
            out["status"] = "external"
            out["enabled"] = False
            out["note"] = "登记为本地技能，但本机技能目录中未找到 SKILL.md；不伪造安装状态。"
    return out


def skills_view() -> list[dict[str, Any]]:
    return [skill_view(s) for s in SKILLS_REGISTRY]


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_kind(rel: Path) -> str:
    suffix = rel.suffix.lower()
    if rel.name.lower() == "skill.md":
        return "skill_md"
    if suffix in (".py", ".js", ".mjs", ".ts", ".sh", ".ps1", ".bat", ".cmd"):
        return "script"
    if suffix in (".md", ".txt", ".rst"):
        return "doc"
    if suffix in (".json", ".yaml", ".yml", ".toml"):
        return "config"
    return "asset"


def list_skill_files(skill_key: str) -> list[dict[str, Any]] | None:
    """List files inside a real skill directory (hidden files skipped). ``None`` if not installed."""
    skill_dir = resolve_skill_dir(skill_key)
    if skill_dir is None:
        return None
    files: list[dict[str, Any]] = []
    for path in sorted(skill_dir.rglob("*")):
        if len(files) >= MAX_SKILL_FILES:
            break
        if not path.is_file():
            continue
        rel = path.relative_to(skill_dir)
        if any(part.startswith(".") for part in rel.parts):
            continue
        try:
            resolved = path.resolve()
            resolved.relative_to(skill_dir)
            size = resolved.stat().st_size
        except (OSError, ValueError):
            continue
        files.append({
            "path": rel.as_posix(),
            "kind": _file_kind(rel),
            "size": size,
            "sha256": _sha256_file(resolved) if size <= MAX_SKILL_FILE_BYTES else "",
        })
    return files


def read_skill_file(skill_key: str, rel_path: str = "SKILL.md") -> dict[str, Any] | None:
    """Read one UTF-8 text file inside a skill directory.

    Returns ``None`` when the skill is not installed; raises ``ValueError`` for path
    traversal, missing files or non-text/binary content.
    """
    skill_dir = resolve_skill_dir(skill_key)
    if skill_dir is None:
        return None
    clean = (rel_path or "SKILL.md").replace("\\", "/").strip()
    if not clean or clean.startswith("/") or "\x00" in clean:
        raise ValueError("文件路径不合法")
    target = (skill_dir / clean).resolve()
    try:
        target.relative_to(skill_dir)
    except ValueError as exc:
        raise ValueError("文件路径越出技能目录") from exc
    if not target.is_file():
        raise FileNotFoundError(clean)
    size = target.stat().st_size
    if size > MAX_SKILL_FILE_BYTES:
        raise ValueError(f"文件超过 {MAX_SKILL_FILE_BYTES} 字节上限，不支持在线预览")
    raw = target.read_bytes()
    try:
        content = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("非 UTF-8 文本文件，不支持在线预览") from exc
    return {
        "path": target.relative_to(skill_dir).as_posix(),
        "content": content,
        "encoding": "utf-8",
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def skill_category_label(key: str) -> str:
    for c in SKILL_CATEGORIES:
        if c["key"] == key:
            return c["label"]
    return "未分类"


# ---------------------------------------------------------------------------
# Provider / connector capability taxonomy
# ---------------------------------------------------------------------------
PLUGIN_CATEGORIES: list[dict[str, str]] = [
    {"key": "dev", "label": "代码托管", "description": "GitHub 等代码仓库与 PR 工具"},
    {"key": "browser", "label": "浏览器自动化", "description": "Playwright 等浏览器与页面操作"},
    {"key": "docs", "label": "官方文档", "description": "厂商官方文档与 API 参考"},
    {"key": "database", "label": "数据库", "description": "数据库查询与管理"},
    {"key": "design", "label": "设计工具", "description": "Figma、Ardot 等设计协作"},
    {"key": "search", "label": "搜索", "description": "网页搜索与知识检索"},
    {"key": "research", "label": "科研数据", "description": "论文、数据集与实验平台"},
]


def plugin_category_label(key: str) -> str:
    for c in PLUGIN_CATEGORIES:
        if c["key"] == key:
            return c["label"]
    return "未分类"
