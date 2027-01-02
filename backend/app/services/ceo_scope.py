"""Exact owner-approved existing inputs and one fixed project test profile."""
import hashlib
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import unicodedata

from ..command_guard import run_verify_command
from ..providers.workspace_tools import safe_path
from ..secrets_store import redact
from . import git_ops

TEST = "tests/qf_verify.py"
PROFILE = "python-project"
COMMAND = "python -I -B -S " + TEST


def require(ok):
    if not ok:
        raise PermissionError


def allowed(rel):
    from ..dot_views import safe_name
    return (safe_name(rel) and rel != TEST and
            re.fullmatch(r"(backend|frontend|src|docs|tests)/(?:[A-Za-z0-9_-]+/){0,8}[A-Za-z_][A-Za-z0-9_-]*\.(py|md|txt|ts|tsx|css|js|rs|go|html)", rel)
            and not re.search(r"(?i)node_modules|venv|conftest|sitecustomize|usercustomize|__init__|secrets?|settings|passwd|password|qf_verify|id_rsa|signing|private|credential|vault", rel)
            and not PureWindowsPath(rel).is_reserved())


def inspect(root, rel, exists):
    require(rel == TEST or allowed(rel))
    p = Path(root)
    safe_path(p)
    require(p.is_absolute() and p.resolve(strict=True) == p)
    for component in rel.split("/"):
        p /= component
        safe_path(p)
    require(p.exists() == exists)
    if not exists:
        return None
    require(p.is_file() and p.stat().st_size <= 32768)
    raw = p.read_bytes()
    text = raw.decode("utf8")
    require(len(raw) <= 32768 and "\0" not in text)
    if rel != TEST:
        normalized = unicodedata.normalize("NFKC",text)
        for value in (text, normalized):
            require(redact(value) == value and not re.search(
                r"(?i)BEGIN .*PRIVATE KEY|(?:secret|token|password|api[_-]?key|authorization)\s*['\"]?\s*[:=]\s*['\"]?\S+",
                value))
    return hashlib.sha256(raw).hexdigest(), text


async def baseline(project, edits, profiles):
    require(type(edits) is list and len(edits) <= 8 and all(allowed(f) for f in edits))
    require(len(set(f.casefold() for f in edits)) == len(edits) and profiles in ([], [PROFILE]))
    if not edits and not profiles:
        return {}
    root = project.path
    head = await git_ops.rev_parse(root, project.base_branch)
    require(await git_ops.rev_parse(root, "HEAD") == head)
    entries = {}
    for rel in edits + ([TEST] if profiles else []):
        digest, _ = inspect(root, rel, True)
        _, entry, _ = await git_ops.run_git(["ls-tree", head, "--", rel], cwd=root)
        require(entry.startswith(("100644 blob ", "100755 blob ")) and entry.endswith("\t" + rel))
        await git_ops.run_git(["diff", "--no-ext-diff", "--no-textconv", "--quiet", head, "--", rel], cwd=root)
        entries[rel] = digest
    return dict(head=head, inputs=entries)


async def validate(task, project, scope, rules, head):
    require(set(rules["edit"]) <= set(task.deliverables))
    if scope:
        require(head == scope["head"] and await git_ops.rev_parse(project.path, "HEAD") == head)
        if rules["verify"]:
            require(inspect(project.path, TEST, True)[0] == scope["inputs"][TEST])
    for rel in task.deliverables:
        present = rel in rules["edit"]
        value = inspect(project.path, rel, present)
        if present:
            require(value[0] == scope["inputs"][rel])
        else:
            _, entry, _ = await git_ops.run_git(["ls-tree", head, "--", rel], cwd=project.path)
            require(not entry)


async def verify(root, scope, forbidden):
    require(inspect(root, TEST, True)[0] == scope["inputs"][TEST])
    # Resolve on the desktop host before changing child cwd. Never fall back
    # to searching the generated worktree for the interpreter.
    binary = shutil.which("python")
    require(binary and os.path.isabs(binary) and not Path(binary).resolve().is_relative_to(Path(root)))
    result = await run_verify_command(COMMAND, cwd=str(root), timeout=30, allowed={"python"},
                                      extra_forbidden=forbidden, output_limit=512, discard_output=True)
    result.output = "项目测试超时" if result.timed_out else "项目测试通过" if result.passed else "项目测试失败或无法启动"
    return result.to_dict()
