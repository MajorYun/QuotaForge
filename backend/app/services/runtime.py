"""Task-scoped authorization and prompt assembly."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..command_guard import parse_command
from ..config import get_settings
from ..models import Provider, Role, SkillRecord, SkillScope
from . import capability, mcp_service, policy
from .worktree import normalize_allowed, path_allowed

WRITE_TOOLS = {"write_files", "write_docs", "write_assets", "write_tests"}


def grants(role: Role) -> list[str]:
    perms = role.permissions or {}
    result = [k for k, v in perms.items() if v is True and k not in ("files.write", "files.read", "*") and not k.endswith(".*")]
    tools = set(role.allowed_tools or [])
    if "read_files" in tools:
        result.append("files.read")
    if tools & WRITE_TOOLS and perms.get("edit_files") is True:
        result.append("files.write")
    return result


def task_denial(role, task) -> str:
    if "files.write" not in grants(role):
        return "执行角色缺少写入工具或 edit_files 权限"
    perms = role.permissions or {}
    paths = perms.get("allowed_paths", [])
    if not isinstance(paths, list) or not all(isinstance(p, str) and p.strip() for p in paths):
        return "专家工作范围无效"
    try:
        scope = normalize_allowed(paths)
        requested = normalize_allowed(task.allowed_paths)
        roots = [s for s in scope if not set(s).intersection("*?[]")]
        if not requested or scope and "**" not in scope and any(
            p not in scope and not path_allowed(p, roots) for p in requested
        ):
            return "任务路径超出专家工作范围"
        for cmd in task.verify_commands or []:
            argv = parse_command(cmd)
            if perms.get("run_commands") is not True:
                return "执行角色未获命令权限"
            if "run_commands" in role.allowed_tools:
                continue
            test = argv[0] in ("pytest", "vitest") or (
                argv[0] in ("python", "python3") and argv[1:3] in (["-m", "py_compile"], ["-m", "pytest"], ["-m", "unittest"])
            ) or (argv[0] in ("npm", "pnpm", "yarn", "cargo", "go") and argv[1:2] == ["test"])
            if not test or "run_tests" not in role.allowed_tools:
                return "验证命令超出角色工具权限"
    except ValueError as exc:
        return str(exc)
    return ""


def skill_context(conn, role, project_id):
    result = {}
    with Session(bind=conn) as db:
        # Imported prompts may themselves contain malicious instructions. Preserve
        # local editing/inspection, but do not inject any unverified pack into a
        # real provider. The isolated mock provider is used for scope regression.
        provider = db.get(Provider, role.provider_id) if role.provider_id else None
        if not (get_settings().allow_mock and provider and provider.is_mock and provider.kind == "mock"):
            return result
        for ref in dict.fromkeys(role.allowed_tools or []):
            if not ref.startswith("skill:"):
                continue
            key = ref[6:]
            record = db.scalar(select(SkillRecord).where(SkillRecord.key == key))
            scope = db.scalar(select(SkillScope).where(SkillScope.skill_key == key))
            if scope and ((scope.project_ids and project_id not in scope.project_ids)
                          or (scope.expert_ids and role.id not in scope.expert_ids)):
                continue
            if bool(record) != bool(capability.managed_skill_dir(key)):
                continue
            required = list(record.permissions or []) if record else []
            if record and record.source_id is not None:
                if not mcp_service._source_allowed_sync(conn, record):
                    continue
                required.extend(mcp_service._source_sync(conn, record.source_id).permissions or [])
            if policy.permission_gaps(grants(role), required):
                continue
            try:
                doc = capability.read_skill_file(key)
            except (ValueError, OSError):
                continue
            if doc and doc["content"].strip():
                result[key] = doc["content"]
    return result
