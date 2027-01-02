"""Git operations for local projects (argv arrays only, never pushes)."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from ..command_guard import scrubbed_env
from ..utils import clip

IDENTITY = ["-c", "user.name=QuotaForge", "-c", "user.email=quotaforge@local"]
DEFAULT_GITIGNORE = """.quotaforge/
__pycache__/
*.pyc
.venv/
node_modules/
.env
.env.*
*.key
*.pem
"""


class GitError(RuntimeError):
    pass


class DirtyWorktreeError(GitError):
    pass


class MergeConflictError(GitError):
    pass


async def run_git(args: list[str], cwd: str, check: bool = True, timeout: float = 90.0) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            # Project metadata is user-trusted, but QF itself never executes
            # implicit local hooks or filesystem-monitor commands.
            "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false",
            *args,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.DEVNULL,
            env=scrubbed_env(),
        )
    except FileNotFoundError as exc:
        raise GitError("未找到 git，请先安装 Git 并加入 PATH") from exc
    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        raise GitError(f"git 命令超时: {' '.join(args[:3])}")
    out = (out_b or b"").decode("utf-8", errors="replace")
    err = (err_b or b"").decode("utf-8", errors="replace")
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args[:4])} 失败: {clip(err or out, 600)}")
    return proc.returncode or 0, out if "-z" in args else out.strip(), err.strip()


async def is_git_repo(path: str | Path) -> bool:
    p = Path(path)
    if not p.is_dir():
        return False
    code, out, _ = await run_git(["rev-parse", "--is-inside-work-tree"], cwd=str(p), check=False)
    return code == 0 and out.strip() == "true"


async def rev_parse(path: str | Path, rev: str = "HEAD") -> str:
    code, out, err = await run_git(["rev-parse", "--verify", f"{rev}^{{commit}}"], cwd=str(path), check=False)
    if code != 0 or not out:
        raise GitError(f"无法解析 Git 引用 {rev}: {clip(err, 300)}")
    return out.strip().splitlines()[0].strip()


async def current_branch(path: str | Path) -> str:
    code, out, _ = await run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=str(path), check=False)
    if code != 0 or not out:
        return ""
    return out.strip()


async def branch_exists(path: str | Path, branch: str) -> bool:
    code, _, _ = await run_git(["rev-parse", "--verify", f"refs/heads/{branch}"], cwd=str(path), check=False)
    return code == 0


async def list_branches(path: str | Path) -> list[str]:
    code, out, _ = await run_git(["branch", "--format=%(refname:short)"], cwd=str(path), check=False)
    if code != 0:
        return []
    return [b.strip() for b in out.splitlines() if b.strip()]


async def ensure_exclude(project_path: str | Path) -> None:
    code, out, _ = await run_git(["rev-parse", "--git-dir"], cwd=str(project_path), check=False)
    if code != 0:
        return
    git_dir = Path(out.strip())
    if not git_dir.is_absolute():
        git_dir = Path(project_path) / git_dir
    exclude = git_dir / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    lines = existing.splitlines()
    if ".quotaforge/" not in lines:
        with exclude.open("a", encoding="utf-8") as fh:
            if existing and not existing.endswith("\n"):
                fh.write("\n")
            fh.write(".quotaforge/\n")


async def init_repo(path: str | Path, branch: str = "main") -> dict:
    p = Path(path)
    if p.exists() and any(p.iterdir()):
        if not await is_git_repo(p):
            raise GitError("目标目录非空且不是 Git 仓库；新建项目请选择空目录，导入请使用导入模式")
    p.mkdir(parents=True, exist_ok=True)
    _, out, _ = await run_git(["rev-parse", "--is-inside-work-tree"], cwd=str(p), check=False)
    if out.strip() != "true":
        await run_git(["init", "-b", branch], cwd=str(p))
    else:
        existing_branch = await current_branch(p)
        if existing_branch and existing_branch != "HEAD":
            branch = existing_branch
    await ensure_exclude(p)
    gitignore = p / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(DEFAULT_GITIGNORE, encoding="utf-8")
    code, head, _ = await run_git(["rev-parse", "--verify", "HEAD"], cwd=str(p), check=False)
    if code != 0:
        if not gitignore.exists():
            gitignore.write_text(DEFAULT_GITIGNORE, encoding="utf-8")
        await run_git(["add", ".gitignore"], cwd=str(p))
        await run_git([*IDENTITY, "commit", "-m", "chore: initialize project"], cwd=str(p))
    commit = await rev_parse(p, "HEAD")
    return {"branch": branch, "commit": commit, "path": str(p.resolve())}


async def inspect_repo(path: str | Path) -> dict:
    p = Path(path)
    if not await is_git_repo(p):
        raise GitError("目标目录不是 Git 仓库")
    branch = await current_branch(p)
    commit = await rev_parse(p, "HEAD")
    branches = await list_branches(p)
    code, status, _ = await run_git(["status", "--porcelain"], cwd=str(p), check=False)
    dirty = bool(status.strip())
    code, remote, _ = await run_git(["remote", "-v"], cwd=str(p), check=False)
    return {"branch": branch, "commit": commit, "branches": branches, "dirty": dirty, "remotes": remote}


async def worktree_add(project_path: str, wt_path: str, branch: str, base_commit: str) -> None:
    await ensure_exclude(project_path)
    wt = Path(wt_path)
    if wt.exists() and ((wt / ".git").exists() or (wt / ".git").is_file()):
        return
    wt.parent.mkdir(parents=True, exist_ok=True)
    await run_git(["worktree", "prune"], cwd=project_path, check=False)
    if await branch_exists(project_path, branch):
        await run_git(["worktree", "remove", "--force", str(wt)], cwd=project_path, check=False)
        await run_git(["branch", "-D", branch], cwd=project_path, check=False)
    await run_git(["worktree", "add", "-b", branch, str(wt), base_commit], cwd=project_path)


async def worktree_remove(project_path: str, wt_path: str | None, branch: str | None = None,
                          delete_branch: bool = True) -> None:
    if wt_path:
        await run_git(["worktree", "remove", "--force", wt_path], cwd=project_path, check=False)
    await run_git(["worktree", "prune"], cwd=project_path, check=False)
    if delete_branch and branch:
        await run_git(["branch", "-D", branch], cwd=project_path, check=False)


async def commit_all(cwd: str, message: str) -> str | None:
    code, status, _ = await run_git(["status", "--porcelain"], cwd=cwd, check=False)
    if not status.strip():
        return None
    await run_git(["add", "-A"], cwd=cwd)
    await run_git([*IDENTITY, "commit", "-m", message], cwd=cwd)
    return await rev_parse(cwd, "HEAD")


async def changed_files(cwd: str, base_commit: str) -> list[str]:
    _, out, _ = await run_git(["diff", "--no-renames", "--name-only", "-z", base_commit], cwd=cwd)
    return [name for name in out.split("\0") if name]


async def untracked_files(cwd: str) -> list[str]:
    code, out, _ = await run_git(["ls-files", "--others", "--exclude-standard"], cwd=cwd, check=False)
    if code != 0:
        return []
    return [line.strip().replace("\\", "/") for line in out.splitlines() if line.strip()]


async def diff_text(cwd: str, base_commit: str, limit: int = 60000) -> str:
    code, out, _ = await run_git(["diff", "--no-ext-diff", "--no-textconv", "--no-color", base_commit], cwd=cwd, check=False)
    if code != 0:
        return ""
    return clip(out, limit)


async def diff_stat(cwd: str, base_commit: str) -> dict:
    code, out, _ = await run_git(["diff", "--no-ext-diff", "--no-textconv", "--numstat", base_commit], cwd=cwd, check=False)
    files = 0
    insertions = 0
    deletions = 0
    if code == 0:
        for line in out.splitlines():
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            files += 1
            if parts[0].isdigit():
                insertions += int(parts[0])
            if parts[1].isdigit():
                deletions += int(parts[1])
    code2, shortstat, _ = await run_git(["diff", "--no-ext-diff", "--no-textconv", "--shortstat", base_commit], cwd=cwd, check=False)
    return {"files": files, "insertions": insertions, "deletions": deletions,
            "summary": shortstat.strip() if code2 == 0 else ""}


async def revert_paths(cwd: str, base_commit: str, paths: list[str]) -> None:
    """Restore out-of-scope paths to their state at base_commit, then commit the revert."""
    for rel in paths:
        code, _, _ = await run_git(["--literal-pathspecs", "checkout", base_commit, "--", rel], cwd=cwd, check=False)
        if code != 0:
            # Path did not exist at base_commit → remove it from index and disk.
            await run_git(["--literal-pathspecs", "rm", "-f", "--ignore-unmatch", "--cached", "--", rel], cwd=cwd, check=False)
            target = Path(cwd) / rel
            try:
                if target.is_dir():
                    import shutil

                    shutil.rmtree(target, ignore_errors=True)
                elif target.exists():
                    target.unlink()
            except OSError:
                pass
    code, status, _ = await run_git(["status", "--porcelain"], cwd=cwd, check=False)
    if code == 0 and status.strip():
        await run_git([*IDENTITY, "commit", "-am", "qf: revert out-of-scope changes"], cwd=cwd, check=False)


async def is_dirty(path: str) -> bool:
    code, out, _ = await run_git(["status", "--porcelain"], cwd=path, check=False)
    return code == 0 and bool(out.strip())


async def merge_branch(project_path: str, base_branch: str, branch: str, message: str) -> str:
    if await is_dirty(project_path):
        raise DirtyWorktreeError("主工作区存在未提交的修改，已拒绝合并以避免覆盖；请先提交或清理后再审批")
    cur = await current_branch(project_path)
    if cur != base_branch:
        code, _, err = await run_git(["checkout", base_branch], cwd=project_path, check=False)
        if code != 0:
            raise GitError(f"无法切换到基准分支 {base_branch}: {clip(err, 300)}")
    code, out, err = await run_git(
        [*IDENTITY, "merge", "--no-ff", "--no-edit", "-m", message, branch],
        cwd=project_path, check=False,
    )
    if code != 0:
        await run_git(["merge", "--abort"], cwd=project_path, check=False)
        raise MergeConflictError(f"合并 {branch} 到 {base_branch} 失败（可能冲突）: {clip(out + err, 500)}")
    return await rev_parse(project_path, "HEAD")


async def list_worktrees(project_path: str) -> list[dict]:
    code, out, _ = await run_git(["worktree", "list", "--porcelain"], cwd=project_path, check=False)
    if code != 0:
        return []
    items: list[dict] = []
    cur: dict = {}
    for line in out.splitlines():
        if not line.strip():
            if cur:
                items.append(cur)
                cur = {}
            continue
        if line.startswith("worktree "):
            cur["path"] = line[len("worktree "):]
        elif line.startswith("branch "):
            cur["branch"] = line[len("branch "):].replace("refs/heads/", "")
        elif line.startswith("HEAD "):
            cur["commit"] = line[len("HEAD "):]
    if cur:
        items.append(cur)
    return items


def branch_name_for(task_id: int) -> str:
    return f"qf/task-{task_id}"
