"""Read-only Git history, commit diffs and working-tree status for the Git panel.

All commands are argv arrays executed by :func:`app.services.git_ops.run_git` in the project's
own working directory; nothing is pushed, committed or checked out from here. There is no
hosted pull-request provider configured, so PR-like review lives on the local task branches.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Project
from ..services import git_ops
from ..services.git_ops import GitError
from .deps import get_db

router = APIRouter(prefix="/api", tags=["git"])

_UNIT = "\x1f"
_RECORD = "\x1e"
MAX_DIFF_CHARS = 60000


async def _project(db: AsyncSession, project_id: int) -> Project:
    project = await db.get(Project, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="项目不存在")
    return project


def _sanitize_url(url: str) -> str:
    """Remove embedded credentials from remote URLs before showing them."""
    if not url:
        return ""
    if re.match(r"^[a-z][a-z0-9+.-]*://", url, re.IGNORECASE):
        try:
            parts = urlsplit(url)
            host = parts.hostname or ""
            if parts.port:
                host = f"{host}:{parts.port}"
            if parts.username and not parts.password:
                host = f"{parts.username}@{host}"
            return urlunsplit((parts.scheme, host, parts.path, "", ""))
        except ValueError:
            return ""
    return url


async def _head_branch(path: str) -> str:
    code, out, _ = await git_ops.run_git(["symbolic-ref", "--short", "-q", "HEAD"], cwd=path, check=False)
    if code == 0 and out:
        return out
    code, out, _ = await git_ops.run_git(["rev-parse", "--short", "HEAD"], cwd=path, check=False)
    return f"(detached {out})" if code == 0 and out else ""


@router.get("/projects/{project_id}/git/log")
async def git_log(project_id: int, limit: int = Query(default=40, ge=1, le=200), db: AsyncSession = Depends(get_db)):
    project = await _project(db, project_id)
    try:
        if not await git_ops.is_git_repo(project.path):
            raise HTTPException(status_code=400, detail="项目目录不是 Git 仓库")
        fmt = f"{_UNIT.join(['%H', '%h', '%P', '%an', '%ae', '%aI', '%D', '%s'])}{_RECORD}"
        code, out, err = await git_ops.run_git(
            ["log", f"-n{limit}", f"--pretty=format:{fmt}"], cwd=project.path, check=False
        )
        commits: list[dict[str, Any]] = []
        if code == 0 and out:
            for record in out.split(_RECORD):
                record = record.strip("\n")
                if not record:
                    continue
                parts = record.split(_UNIT)
                if len(parts) < 8:
                    continue
                sha, short, parents, author, email, date, refs, subject = parts[:8]
                ref_list = [r.strip() for r in refs.split(",") if r.strip()]
                head = "HEAD ->" in refs
                branch = None
                for r in ref_list:
                    if r.startswith("HEAD -> "):
                        branch = r[len("HEAD -> "):]
                commits.append({
                    "sha": sha, "short": short, "is_head": head, "branch": branch,
                    "parents": parents.split() if parents else [], "author": author, "email": email,
                    "date": date, "subject": subject, "refs": ref_list, "is_merge": len(parents.split()) > 1,
                })
        branches: list[dict[str, Any]] = []
        code_b, out_b, _ = await git_ops.run_git(
            ["for-each-ref", "--sort=-committerdate", "--format=%(refname:short)%1f%(objectname:short)%1f%(upstream:short)%1f%(upstream:track)%1f%(subject)", "refs/heads"],
            cwd=project.path, check=False,
        )
        if code_b == 0 and out_b:
            for line in out_b.splitlines():
                p = line.split(_UNIT)
                if len(p) < 5:
                    continue
                branches.append({"name": p[0], "commit": p[1], "upstream": p[2], "track": p[3], "subject": p[4], "current": p[0] == project.base_branch})
        code_r, out_r, _ = await git_ops.run_git(["remote", "-v"], cwd=project.path, check=False)
        remotes = []
        seen = set()
        if code_r == 0 and out_r:
            for line in out_r.splitlines():
                pieces = line.split()
                if len(pieces) >= 2 and pieces[0] not in seen:
                    seen.add(pieces[0])
                    remotes.append({"name": pieces[0], "url": _sanitize_url(pieces[1])})
        worktrees = await git_ops.list_worktrees(project.path)
        return {
            "commits": commits,
            "branches": branches,
            "current_branch": await _head_branch(project.path),
            "remotes": remotes,
            "worktrees": worktrees,
            "error": None if code == 0 else (err or "无法读取提交历史"),
        }
    except git_ops.GitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/projects/{project_id}/git/commit/{rev}")
async def git_commit(project_id: int, rev: str, db: AsyncSession = Depends(get_db)):
    project = await _project(db, project_id)
    if not re.fullmatch(r"[0-9a-fA-F]{4,40}", rev):
        raise HTTPException(status_code=400, detail="提交引用格式不正确")
    try:
        if not await git_ops.is_git_repo(project.path):
            raise HTTPException(status_code=400, detail="项目目录不是 Git 仓库")
        code, out, err = await git_ops.run_git(
            ["show", "--no-color", "--format=%H%n%an%n%ae%n%aI%n%s%n%b%x00", rev], cwd=project.path, check=False
        )
        if code != 0:
            raise HTTPException(status_code=404, detail=err or "提交不存在")
        if "\x00" in out:
            meta_raw, diff = out.split("\x00", 1)
        else:
            meta_raw, diff = out, ""
        meta = meta_raw.strip("\n").split("\n")
        meta += [""] * (5 - len(meta))
        trunc = len(diff) > MAX_DIFF_CHARS
        code_s, stat_out, _ = await git_ops.run_git(
            ["show", "--no-color", "--format=", "--numstat", rev], cwd=project.path, check=False
        )
        files = []
        for line in (stat_out if code_s == 0 else "").splitlines():
            parts = line.split("\t")
            if len(parts) == 3:
                files.append({"additions": parts[0], "deletions": parts[1], "path": parts[2]})
        return {
            "sha": meta[0], "short": meta[0][:8], "author": meta[1], "email": meta[2], "date": meta[3],
            "subject": meta[4], "body": "\n".join(meta[5:]).strip(),
            "diff": diff[:MAX_DIFF_CHARS], "truncated": trunc, "files": files,
        }
    except git_ops.GitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/projects/{project_id}/git/status")
async def git_status(project_id: int, db: AsyncSession = Depends(get_db)):
    project = await _project(db, project_id)
    try:
        if not await git_ops.is_git_repo(project.path):
            raise HTTPException(status_code=400, detail="项目目录不是 Git 仓库")
    except GitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    branch = await _head_branch(project.path)
    code, porcelain, _ = await git_ops.run_git(["status", "--porcelain=v1", "-b", "--untracked-files=all"], cwd=project.path, check=False)
    staged: list[dict[str, str]] = []
    unstaged: list[dict[str, str]] = []
    untracked: list[str] = []
    conflicts: list[str] = []
    ahead = behind = 0
    upstream = ""
    for line in (porcelain if code == 0 else "").splitlines():
        if line.startswith("## "):
            header = line[3:]
            if "..." in header:
                left, _, right = header.partition("...")
                upstream = right.split(" ")[0]
                if not branch:
                    branch = left.strip()
            m = re.search(r"ahead (\d+)", header)
            if m:
                ahead = int(m.group(1))
            m = re.search(r"behind (\d+)", header)
            if m:
                behind = int(m.group(1))
            continue
        if len(line) < 4:
            continue
        x, y, path = line[0], line[1], line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ")[-1]
        if x == "?" and y == "?":
            untracked.append({"path": path, "code": "??"})
        elif x == "U" or y == "U" or (x == "A" and y == "A") or (x == "D" and y == "D"):
            conflicts.append(path)
        else:
            if x not in (" ", "?"):
                staged.append({"path": path, "code": x})
            if y not in (" ", "?"):
                unstaged.append({"path": path, "code": y})
    _, stat_summary, _ = await git_ops.run_git(["diff", "--shortstat", "HEAD"], cwd=project.path, check=False) if staged or unstaged else (0, "", "")
    return {
        "branch": branch or project.base_branch, "upstream": upstream, "ahead": ahead, "behind": behind,
        "staged": staged, "unstaged": unstaged, "untracked": untracked, "conflicts": conflicts,
        "clean": not (staged or unstaged or untracked or conflicts), "summary": stat_summary.strip(),
        "conflict_support": "只读检测：消解冲突请在本机 Git 工具中完成，或驳回任务返工",
    }


@router.get("/projects/{project_id}/git/diff")
async def git_worktree_diff(
    project_id: int,
    path: str | None = Query(default=None, max_length=600),
    staged: bool = Query(default=False),
    db: AsyncSession = Depends(get_db),
):
    project = await _project(db, project_id)
    try:
        if not await git_ops.is_git_repo(project.path):
            raise HTTPException(status_code=400, detail="项目目录不是 Git 仓库")
        args = ["diff", "--no-color"]
        if staged:
            args.append("--cached")
        if path:
            if path.startswith("/") or ".." in path.replace("\\", "/").split("/") or path.startswith("\\"):
                raise HTTPException(status_code=400, detail="文件路径不合法")
            args.extend(["--", path])
        code, out, err = await git_ops.run_git(args, cwd=project.path, check=False)
        if code != 0:
            raise HTTPException(status_code=400, detail=err or "无法读取工作区差异")
        return {"diff": out[:MAX_DIFF_CHARS], "truncated": len(out) > MAX_DIFF_CHARS, "path": path, "staged": staged}
    except GitError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
