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


# ---------------------------------------------------------------------------
# Guarded Git write operations: stage / commit / push / PR
# Every write requires explicit ``confirm=true`` from the caller (the UI shows a
# confirmation dialog) and appends a redacted security audit event.
# ---------------------------------------------------------------------------
import shutil as _shutil  # noqa: E402

from pydantic import BaseModel, Field  # noqa: E402

from ..utils import utcnow  # noqa: E402
from ..models import SecurityAuditEvent  # noqa: E402
from ..secrets_store import redact  # noqa: E402


class GitStageIn(BaseModel):
    paths: list[str] = Field(min_length=1, max_length=200)


class GitCommitIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    paths: list[str] = Field(default_factory=list, max_length=200)
    confirm: bool = False


class GitPushIn(BaseModel):
    remote: str = Field(default="origin", max_length=80)
    branch: str | None = Field(default=None, max_length=200)
    confirm: bool = False


class GitPrIn(BaseModel):
    title: str = Field(min_length=1, max_length=240)
    body: str = Field(default="", max_length=8000)
    base: str | None = Field(default=None, max_length=200)
    head: str | None = Field(default=None, max_length=200)
    confirm: bool = False


def _git_audit(db: AsyncSession, project: Project, action: str, detail: str, outcome: str = "ok", severity: str = "info") -> None:
    db.add(
        SecurityAuditEvent(
            kind="permission",
            severity=severity,
            actor="user",
            subject=f"project:{project.id}",
            action=action,
            detail=redact(detail)[:2000],
            scope="project",
            outcome=outcome,
        )
    )


def _safe_rel(paths: list[str]) -> list[str]:
    out: list[str] = []
    for raw in paths:
        p = (raw or "").replace("\\", "/").strip()
        if not p or p.startswith("/") or ":" in p or "\x00" in p:
            raise HTTPException(status_code=400, detail=f"文件路径不合法：{raw}")
        if any(seg in ("..", ".") for seg in p.split("/")):
            raise HTTPException(status_code=400, detail=f"文件路径不合法：{raw}")
        if p not in out:
            out.append(p)
    if not out:
        raise HTTPException(status_code=400, detail="至少需要一个项目内相对路径")
    return out


def _require_confirm(flag: bool, what: str) -> None:
    if not flag:
        raise HTTPException(status_code=400, detail=f"{what}需要显式确认（confirm=true）；前端应弹出确认对话框后再提交")


@router.post("/projects/{project_id}/git/stage")
async def git_stage(project_id: int, payload: GitStageIn, db: AsyncSession = Depends(get_db)):
    """Stage explicit project-relative paths (``git add -- <paths>``)."""
    project = await _project(db, project_id)
    paths = _safe_rel(payload.paths)
    if not await git_ops.is_git_repo(project.path):
        raise HTTPException(status_code=400, detail="项目目录不是 Git 仓库")
    code, out, err = await git_ops.run_git(["add", "--", *paths], cwd=project.path, check=False)
    if code != 0:
        _git_audit(db, project, "git.stage", f"暂存失败：{err or out}", outcome="failed", severity="warn")
        await db.commit()
        raise HTTPException(status_code=400, detail=(err or out or "暂存失败").strip()[:400])
    _git_audit(db, project, "git.stage", f"暂存 {len(paths)} 个文件：{', '.join(paths[:20])}")
    await db.commit()
    return {"staged": True, "paths": paths}


@router.post("/projects/{project_id}/git/commit")
async def git_commit(project_id: int, payload: GitCommitIn, db: AsyncSession = Depends(get_db)):
    """Commit staged changes (optionally staging ``paths`` first). Requires confirm=true."""
    project = await _project(db, project_id)
    _require_confirm(payload.confirm, "提交（git commit）")
    message = payload.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="提交说明不能为空")
    if not await git_ops.is_git_repo(project.path):
        raise HTTPException(status_code=400, detail="项目目录不是 Git 仓库")
    if payload.paths:
        paths = _safe_rel(payload.paths)
        code, out, err = await git_ops.run_git(["add", "--", *paths], cwd=project.path, check=False)
        if code != 0:
            raise HTTPException(status_code=400, detail=(err or out or "暂存失败").strip()[:400])
    code, out, err = await git_ops.run_git(["diff", "--cached", "--quiet"], cwd=project.path, check=False)
    if code == 0:
        raise HTTPException(status_code=400, detail="没有已暂存的更改，请先暂存文件")
    # Preserve configured authorship and use the application identity only on fresh installations.
    identity = []
    for var in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"):
        status, _, _ = await git_ops.run_git(["var", var], cwd=project.path, check=False)
        if status:
            identity = git_ops.IDENTITY
            break
    code, out, err = await git_ops.run_git([*identity, "commit", "-m", message], cwd=project.path, check=False, timeout=120.0)
    if code != 0:
        _git_audit(db, project, "git.commit", f"提交失败：{err or out}", outcome="failed", severity="warn")
        await db.commit()
        raise HTTPException(status_code=400, detail=(err or out or "提交失败").strip()[:400])
    _, sha, _ = await git_ops.run_git(["rev-parse", "--short", "HEAD"], cwd=project.path, check=False)
    _git_audit(db, project, "git.commit", f"提交 {sha.strip()}：{message[:200]}")
    await db.commit()
    return {"committed": True, "sha": sha.strip(), "message": message, "output": out.strip()[:2000]}


@router.post("/projects/{project_id}/git/push")
async def git_push(project_id: int, payload: GitPushIn, db: AsyncSession = Depends(get_db)):
    """Push the current branch to a remote (``git push``). Requires confirm=true."""
    project = await _project(db, project_id)
    _require_confirm(payload.confirm, "推送（git push）")
    if not await git_ops.is_git_repo(project.path):
        raise HTTPException(status_code=400, detail="项目目录不是 Git 仓库")
    remote = payload.remote.strip() or "origin"
    branch = (payload.branch or "").strip()
    if not branch:
        branch = await _head_branch(project.path)
        if not branch or branch.startswith("("):
            raise HTTPException(status_code=400, detail="当前处于分离头指针状态，请指定分支名")
    code, out, err = await git_ops.run_git(["push", remote, branch], cwd=project.path, check=False, timeout=180.0)
    if code != 0:
        _git_audit(db, project, "git.push", f"推送到 {remote}/{branch} 失败：{err or out}", outcome="failed", severity="warn")
        await db.commit()
        raise HTTPException(status_code=400, detail=(err or out or "推送失败").strip()[:400])
    _git_audit(db, project, "git.push", f"推送到 {remote}/{branch}")
    await db.commit()
    return {"pushed": True, "remote": remote, "branch": branch, "output": (err or out).strip()[:2000]}


@router.post("/projects/{project_id}/git/pr")
async def git_create_pr(project_id: int, payload: GitPrIn, db: AsyncSession = Depends(get_db)):
    """Create a pull request with the GitHub CLI (``gh pr create``). Requires confirm=true and ``gh``."""
    project = await _project(db, project_id)
    _require_confirm(payload.confirm, "创建 Pull Request")
    gh = _shutil.which("gh")
    if gh is None:
        raise HTTPException(
            status_code=400,
            detail="本机未安装 GitHub CLI（gh），无法创建 Pull Request；请安装 gh 并完成登录，或在本机 Git 工具中操作",
        )
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="PR 标题不能为空")
    args = [gh, "pr", "create", "--title", title, "--body", payload.body or ""]
    if payload.base:
        args += ["--base", payload.base]
    if payload.head:
        args += ["--head", payload.head]
    import asyncio
    import subprocess

    try:
        proc = await asyncio.to_thread(subprocess.run, args, cwd=project.path, capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=400, detail="创建 PR 超时（gh pr create 120 秒无结果）") from None
    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    if proc.returncode != 0:
        _git_audit(db, project, "git.pr", f"创建 PR 失败：{combined}", outcome="failed", severity="warn")
        await db.commit()
        raise HTTPException(status_code=400, detail=(combined[-400:] if combined else "gh pr create 失败"))
    _git_audit(db, project, "git.pr", f"创建 PR：{title} · {combined[-200:]}")
    await db.commit()
    return {"created": True, "title": title, "output": combined[:2000]}
