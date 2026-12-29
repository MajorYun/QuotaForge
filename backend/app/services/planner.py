"""Requirement → structured task plan (rule-based, deterministic, offline).

The rule planner produces a DAG with non-overlapping write scopes so that
independent implementation and art tasks can run in parallel. When the
architect role is bound to an LLM provider, the scheduler/API may refine the
plan with the architect's system prompt; invalid LLM output falls back to this
deterministic plan and records the reason.
"""
from __future__ import annotations

import json
from typing import Any

from ..command_guard import CommandRejected, parse_command
from ..utils import clip, slugify
from .prompts import ROLE_TEMPLATES
from .worktree import normalize_allowed, normalize_rel


def task_specs_deps_map(specs: list[dict], id_by_key: dict[str, int] | None = None) -> dict[int, list[int]]:
    """Return {task_id: [dep ids]} for either keyed specs or DB tasks."""
    deps: dict[int, list[int]] = {}
    for i, spec in enumerate(specs):
        tid = id_by_key.get(spec.get("key") or "", -1) if id_by_key is not None else i
        dlist = spec.get("depends_on") or []
        out: list[int] = []
        for d in dlist:
            if isinstance(d, int):
                out.append(d)
            elif isinstance(d, str) and d in (id_by_key or {}):
                out.append(id_by_key[d])
            elif isinstance(d, str) and d in (specs[i].get("depends_on_keys") or []):
                pass
        if id_by_key is None:
            # deps are integer indices into specs, or keys resolved by caller
            out = []
            for d in dlist:
                if isinstance(d, int):
                    out.append(d)
        deps[tid if tid >= 0 else i] = out
    return deps


def validate_dag(deps: dict[int, list[int]]) -> list[str]:
    """Validate dependency graph: return list of error strings (empty = valid)."""
    errors: list[str] = []
    nodes = set(deps.keys())
    for node, dlist in deps.items():
        for d in dlist:
            if d == node:
                errors.append(f"任务 {node} 不能依赖自身")
            if d not in nodes:
                errors.append(f"任务 {node} 依赖了不存在的任务 {d}")
    # Kahn's algorithm
    indeg = {n: 0 for n in nodes}
    children: dict[int, list[int]] = {n: [] for n in nodes}
    for node, dlist in deps.items():
        seen = set()
        for d in dlist:
            if d in nodes and d not in seen:
                seen.add(d)
                indeg[node] += 1
                children[d].append(node)
    queue = sorted([n for n in nodes if indeg[n] == 0])
    visited = 0
    while queue:
        cur = queue.pop(0)
        visited += 1
        for ch in children[cur]:
            indeg[ch] -= 1
            if indeg[ch] == 0:
                queue.append(ch)
    if visited != len(nodes) and not errors:
        errors.append("任务依赖存在环，无法形成 DAG")
    return errors


def topo_order(nodes: list[int], deps: dict[int, list[int]]) -> list[int]:
    """Topological order preserving input order among ready nodes; falls back to input order on cycles."""
    remaining = {n: {d for d in deps.get(n, []) if d in nodes and d != n} for n in nodes}
    order: list[int] = []
    while remaining:
        ready = [n for n in nodes if n in remaining and not remaining[n]]
        if not ready:
            return list(nodes)  # cycle – caller validates separately
        for n in ready:
            order.append(n)
            remaining.pop(n)
        for n in remaining:
            remaining[n] -= set(ready)
    return order


def _default_specs(requirement: str, project: Any) -> list[dict]:
    slug = slugify(requirement)
    code_dir = (getattr(project, "code_dir", None) or "src").strip("/") or "src"
    art_dir = (getattr(project, "art_dir", None) or "assets").strip("/") or "assets"
    req_short = clip(requirement.strip().replace("\n", " "), 180)
    code_file = f"{code_dir}/{slug}.py"
    art_file = f"{art_dir}/{slug}-cover.svg"
    qa_file = f"tests/test_{slug}.py"
    arch_file = f"docs/architecture-{slug}.md"
    release_file = f"docs/release-{slug}.md"
    return [
        {
            "key": "arch",
            "title": "架构设计与任务拆分",
            "role_key": "architect",
            "description": f"针对需求「{req_short}」制定技术方案：模块边界、接口契约、文件所有权、验收标准与风险。",
            "goal": "产出可执行的技术方案与验收标准，作为后续开发、美术、测试的契约。",
            "acceptance_criteria": [
                "明确核心模块、接口契约与数据流",
                "为开发、美术、测试分别定义验收标准与文件所有权",
                "列出主要风险与回滚方案",
                f"方案文档保存到 {arch_file}",
            ],
            "depends_on_keys": [],
            "allowed_paths": ["docs/"],
            "deliverables": [arch_file],
            "verify_commands": [],
            "budget_limit": 20.0,
            "max_retries": 1,
            "priority": 10,
        },
        {
            "key": "dev",
            "title": "核心功能实现",
            "role_key": "developer",
            "description": f"依据架构方案实现需求「{req_short}」的核心功能，只在 {code_dir}/ 下新增或修改文件，并提供可编译的 Python 模块。",
            "goal": "交付可编译、结构清晰的核心功能代码，满足架构方案定义的接口契约。",
            "acceptance_criteria": [
                f"核心模块位于 {code_file} 且通过语法编译检查",
                "实现架构方案中定义的入口函数与返回结构",
                "不修改授权路径之外的文件",
            ],
            "depends_on_keys": ["arch"],
            "allowed_paths": [f"{code_dir}/"],
            "deliverables": [code_file],
            "verify_commands": [f"python -m py_compile {code_file}"],
            "budget_limit": 40.0,
            "max_retries": 2,
            "priority": 8,
        },
        {
            "key": "art",
            "title": "视觉素材与界面资源",
            "role_key": "art_director",
            "description": f"为需求「{req_short}」定义视觉方向并产出主视觉素材（SVG），统一命名、尺寸与配色规范，全部保存在 {art_dir}/。",
            "goal": "交付可直接预览的视觉素材与设计说明，风格与产品定位一致。",
            "acceptance_criteria": [
                f"主视觉素材保存到 {art_file}，可被浏览器正确渲染",
                "素材使用统一命名与配色，并在文档中记录尺寸与用途",
                "不修改代码目录或文档目录",
            ],
            "depends_on_keys": ["arch"],
            "allowed_paths": [f"{art_dir}/"],
            "deliverables": [art_file],
            "verify_commands": [],
            "budget_limit": 25.0,
            "max_retries": 1,
            "priority": 6,
        },
        {
            "key": "qa",
            "title": "自动化测试",
            "role_key": "qa",
            "description": f"为需求「{req_short}」编写自动化测试，覆盖正常路径、边界条件与失败路径，测试文件位于 {qa_file}，只允许修改 tests/。",
            "goal": "交付可编译、可独立运行的自动化测试，真实校验验收标准。",
            "acceptance_criteria": [
                f"测试文件位于 {qa_file} 且通过语法编译检查",
                "覆盖至少一个正常路径与一个边界条件",
                "不修改被测实现文件",
            ],
            "depends_on_keys": ["dev"],
            "allowed_paths": ["tests/"],
            "deliverables": [qa_file],
            "verify_commands": [f"python -m py_compile {qa_file}"],
            "budget_limit": 25.0,
            "max_retries": 2,
            "priority": 5,
        },
        {
            "key": "docs",
            "title": "使用文档与发布说明",
            "role_key": "release_engineer",
            "description": f"汇总需求「{req_short}」的实现成果，编写使用说明、验证方式、已知限制与发布清单，保存到 {release_file}。",
            "goal": "交付面向使用者的中文文档，准确描述已实现能力与已知限制。",
            "acceptance_criteria": [
                f"发布说明保存到 {release_file}",
                "包含功能说明、验证命令与已知限制",
                "不夸大未验证的能力，不写入任何密钥",
            ],
            "depends_on_keys": ["dev", "art"],
            "allowed_paths": ["docs/"],
            "deliverables": [release_file],
            "verify_commands": [],
            "budget_limit": 15.0,
            "max_retries": 1,
            "priority": 4,
        },
    ]


def build_rule_plan(requirement: str, project: Any, team_roles: list[Any]) -> dict:
    """Build a deterministic plan spec using the team's actual roles."""
    role_by_key = {}
    for r in team_roles:
        role_by_key.setdefault(getattr(r, "template_key", "custom"), r)
    specs = _default_specs(requirement, project)
    tasks_out: list[dict] = []
    warnings: list[str] = []
    for spec in specs:
        role = role_by_key.get(spec["role_key"])
        if role is None:
            warnings.append(f"团队缺少「{ROLE_TEMPLATE_BY_KEY_NAME(spec['role_key'])}」角色，任务需手动指派")
        tasks_out.append({
            **spec,
            "role_id": getattr(role, "id", None),
            "depends_on_keys": spec["depends_on_keys"],
        })
    summary = (
        f"针对需求「{clip(requirement.strip().replace(chr(10), ' '), 140)}」生成 {len(tasks_out)} 个任务："
        "技术方案 →（并行）核心功能实现 / 视觉素材 → 自动化测试 / 使用文档；"
        "每个任务在独立 Git Worktree 中执行，测试通过后由审计角色复核，最后等待用户验收合并。"
    )
    return {"summary": summary, "tasks": tasks_out, "planner": "rule_based", "warnings": warnings}


def ROLE_TEMPLATE_BY_KEY_NAME(key: str) -> str:
    names = {
        "architect": "技术总监",
        "art_director": "美术总监",
        "developer": "开发工程师",
        "qa": "测试工程师",
        "reviewer": "代码审计员",
        "release_engineer": "文档与发布工程师",
        "custom": "自定义角色",
    }
    return names.get(key, key)


def validate_llm_plan(raw_text: str, project: Any) -> dict:
    """Parse and validate an LLM-produced plan JSON; raises ValueError on problems."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("模型输出中没有 JSON 对象")
    data = json.loads(text[start:end + 1])
    tasks = data.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("计划中没有任务列表")
    specs: list[dict] = []
    keys: set[str] = set()
    for i, t in enumerate(tasks):
        key = f"t{i}"
        role_key = str(t.get("role_key") or t.get("role_template") or "")
        role_names = {r["template_key"] for r in ROLE_TEMPLATES}
        if role_key not in role_names:
            raise ValueError(f"任务 {i + 1} 的角色模板无效: {role_key}")
        allowed = normalize_allowed(t.get("allowed_paths") or [])
        deliverables = [normalize_rel(d) for d in (t.get("deliverables") or [])]
        verify = []
        for cmd in (t.get("verify_commands") or []):
            try:
                parse_command(str(cmd))
            except CommandRejected as exc:
                raise ValueError(f"任务 {i + 1} 的验证命令被拒绝: {exc}") from exc
            verify.append(str(cmd))
        deps = t.get("depends_on") or []
        if not isinstance(deps, list):
            raise ValueError(f"任务 {i + 1} 的 depends_on 必须是数组")
        specs.append({
            "key": key,
            "title": clip(str(t.get("title") or f"任务 {i + 1}"), 120),
            "role_key": role_key,
            "description": str(t.get("description") or ""),
            "goal": str(t.get("goal") or t.get("title") or ""),
            "acceptance_criteria": [str(c) for c in (t.get("acceptance_criteria") or [])],
            "depends_on": [d for d in deps if isinstance(d, int) and 0 <= d < len(tasks)],
            "allowed_paths": allowed,
            "deliverables": deliverables,
            "verify_commands": verify,
            "budget_limit": float(t.get("budget_limit") or 20.0),
            "max_retries": max(0, min(int(t.get("max_retries") or 1), 5)),
            "priority": int(t.get("priority") or 0),
        })
        keys.add(key)
    deps_map = {i: spec["depends_on"] for i, spec in enumerate(specs)}
    errors = validate_dag(deps_map)
    if errors:
        raise ValueError("；".join(errors))
    return {"summary": str(data.get("summary") or ""), "tasks": specs, "planner": "llm", "warnings": []}


def llm_plan_prompt(requirement: str, project: Any) -> str:
    role_lines = "\n".join(
        f"- {r['template_key']}（{r['name']}）：{r['description']}" for r in ROLE_TEMPLATES
    )
    return (
        "请根据下面的用户需求生成开发任务计划，并只输出一个 JSON 对象。\n"
        "JSON 结构：{\"summary\":\"...\",\"tasks\":[{\"title\":\"...\",\"role_key\":\"developer\","
        "\"description\":\"...\",\"goal\":\"...\",\"acceptance_criteria\":[\"...\"],\"depends_on\":[0],"
        "\"allowed_paths\":[\"src/\"],\"deliverables\":[\"src/x.py\"],\"verify_commands\":[\"python -m py_compile src/x.py\"],"
        "\"budget_limit\":20,\"max_retries\":2,\"priority\":5}]}\n"
        "可用角色模板（role_key）：\n" + role_lines + "\n"
        f"项目代码目录：{project.code_dir}/；美术目录：{project.art_dir}/；测试目录：tests/；文档目录：docs/。\n"
        "硬性约束：\n"
        "1. 并行任务不得有重叠的 allowed_paths；\n"
        "2. 每个任务只能写 allowed_paths 下的文件；\n"
        "3. depends_on 是任务在数组中的下标，必须构成无环 DAG；\n"
        "4. 不要包含需要联网、删除文件、提权或任意 shell 的验证命令；\n"
        "5. 任务数量控制在 3 到 8 个。\n\n"
        f"用户需求：\n{requirement}"
    )
