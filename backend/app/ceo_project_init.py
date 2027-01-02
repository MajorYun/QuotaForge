"""One-shot, owner-approved local clone/branch/import. Never pushes or merges.

The signed client cannot pick a URL, path, ref, connector or branch at execution.
The owner previews all of those fields, including the actual workspace root.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
import re
import secrets
import shutil
import stat
import tempfile
import time

from sqlalchemy import select

from .command_guard import _kill_tree
from .config import get_settings
from .models import ConnectorRecord, Project, SecurityAuditEvent
from .providers.workspace_tools import safe_path
from .services import github_import
from .services.delegation import GrantError, digest
from .services.title_policy import display_title,validate_title

_URL_PREFIX = "https://github.com/"
_REPO = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9_.-]{1,100}")
_DIR = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
_BRANCH = re.compile(r"(?:qf|candidate)/[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
MAX_REPO_KIB=256*1024
MAX_STAGE_BYTES=512*1024*1024
MAX_STAGE_ENTRIES=20_000
MIN_FREE_BYTES=1024*1024*1024
CLONE_DEADLINE_SECONDS=180
MAX_GIT_OUTPUT=65536


def require(ok, message="项目初始化授权无效"):
    if not ok:
        raise GrantError(message)


def _workspace_directories(path):
    # Inspect each lexical component before resolving aliases. On Windows
    # lstat, unlike a followed stat, also detects directory reparse points.
    for item in [*reversed(path.parents), path]:
        info = item.lstat()
        require(stat.S_ISDIR(info.st_mode) and
                not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT),
                "工作区不得经过符号链接、联接点或其他重解析点")
        safe_path(item)


def root_identity():
    settings = get_settings()
    raw = settings.workspace_dir.absolute()
    require(".." not in raw.parts and
            (os.name != "nt" or re.fullmatch(r"[A-Za-z]:", raw.drive)),
            "工作区根目录已变动或不是受支持的本地目录")
    _workspace_directories(raw)
    root = raw.resolve(strict=True)
    # Windows TEMP can be a legitimate DOS 8.3 path such as RUNNER~1.
    # Only accept a different spelling on Windows if both directory chains
    # are safe and the filesystem confirms the same actual directory.
    require(root.is_dir() and root != Path(root.anchor) and
            (root == raw or (os.name == "nt" and raw.samefile(root))) and
            (os.name != "nt" or re.fullmatch(r"[A-Za-z]:", root.drive)),
            "工作区根目录已变动或不是受支持的本地目录")
    _workspace_directories(root)
    data = settings.data_dir.resolve()
    require(root != data and data not in root.parents and root not in data.parents,
            "工作区不能包含程序数据目录")
    # Never create a nested repository inside an existing source tree.
    for item in (root, *root.parents):
        require(not (item/".git").exists(), "工作区须位于独立项目存放目录")
    st = root.stat()
    return root, digest("ceo-init-root", str(root), st.st_dev, st.st_ino)


async def connector_pin(db):
    row = await db.scalar(select(ConnectorRecord).where(ConnectorRecord.kind=="github"))
    require(row and row.status in ("authorized","connected") and row.credential_ref,
            "GitHub 连接器尚未授权")
    # Hash only the identity/reference metadata. Do not resolve a secret here.
    return digest("ceo-init-connector", row.id, row.created_at, row.auth_mode,
                  row.credential_ref, row.config)


def target_identity(root, directory):
    require(type(directory) is str and _DIR.fullmatch(directory) and not PureWindowsPath(directory).is_reserved(),
            "目标目录只允许一个安全名称，不允许路径或保留字")
    target = root/directory
    safe_path(target)
    require(target.resolve()==target and not target.exists() and not target.is_symlink(),
            "目标必须是不存在的新目录，不会覆盖已有文件")
    return target


async def unoccupied(db, target):
    for raw in await db.scalars(select(Project.path)):
        p = Path(raw).resolve()
        require(p!=target and target not in p.parents and p not in target.parents,
                "目标路径与已有项目重叠")


async def prepare(db, proposals, selected):
    """Owner-only, local metadata validation. Stable IDs across preview/confirm."""
    from . import ceo_routine_ops as ops
    require(type(proposals) is list and len(proposals)<=4, "最多批准四个项目初始化")
    if not proposals:
        return {}
    require(len(selected["projects"])+len(proposals)<=64,"项目授权数量超过上限")
    root, root_pin = root_identity()
    connector = await connector_pin(db)
    out = {}
    used = set()
    for p in proposals:
        require(type(p) is dict and set(p)=={"repositoryId","fullName","ref","branch","directory","team","name"},
                "项目初始化字段不完整")
        repo_id = p["repositoryId"]
        full = p["fullName"]
        require(type(repo_id) is int and 0<repo_id<2**53 and type(full) is str and _REPO.fullmatch(full)
                and not full.split("/")[1].startswith(".") and not full.endswith(".git") and ".." not in full,
                "请输入准确的 GitHub 仓库编号和 Owner/Repo 名称")
        try:
            ref=github_import.normalize_ref(p["ref"])
            branch=github_import.normalize_ref(p["branch"])
        except github_import.GitHubError:
            raise GrantError("来源分支或本地候选分支格式不合法") from None
        require(type(p["ref"]) is str and ref==p["ref"] and type(p["branch"]) is str
                and branch==p["branch"] and branch!=ref and _BRANCH.fullmatch(branch),
                "必须使用明确来源分支和新的 qf/ 或 candidate/ 本地候选分支")
        target=target_identity(root,p["directory"])
        require(target.name.casefold() not in used,"初始化目标不可重复")
        used.add(target.name.casefold())
        await unoccupied(db,target)
        tid=p["team"]
        team_name=None
        if tid is not None:
            selected_team=await ops.team(db,selected,tid,mutate=True)
            team_name=display_title(selected_team.name) or f"团队 #{tid}"
        name=validate_title(p["name"],field="name")
        rec=dict(repositoryId=repo_id,fullName=full,ref=ref,branch=branch,directory=target.name,
                 team=tid,teamName=team_name,name=name,targetPath=str(target),root=str(root),rootPin=root_pin,
                 connectorPin=connector)
        key=hashlib.sha256(json.dumps(rec,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        out[key]=rec
    return out


def proposal_view(entries):
    return [dict(id=k,repo=_URL_PREFIX+r["fullName"]+".git",ref=r["ref"],branch=r["branch"],
                 targetPath=r["targetPath"],name=r["name"],team=r["team"],teamName=r.get("teamName") or "未绑定团队")
            for k,r in entries.items()]


def _check_stage(root):
    """Bound observed disk usage and file count; no links/special files."""
    require(shutil.disk_usage(root).free>=MIN_FREE_BYTES,"工作区剩余磁盘空间不足")
    count=0
    total=0
    for directory, dirs, files in os.walk(root, followlinks=False):
        for name in [*dirs,*files]:
            count+=1
            require(count<=MAX_STAGE_ENTRIES,"仓库文件数量超过初始化限制")
            p=Path(directory)/name
            try:
                info=p.lstat()
            except FileNotFoundError:
                continue  # Git may rename a temporary pack between scans.
            require(not stat.S_ISLNK(info.st_mode)
                    and not getattr(info,"st_file_attributes",0)&stat.FILE_ATTRIBUTE_REPARSE_POINT
                    and (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)),
                    "克隆阶段出现链接或特殊文件")
            if stat.S_ISREG(info.st_mode):
                total+=info.st_size
                require(total<=MAX_STAGE_BYTES,"克隆阶段磁盘占用超过初始化限制")


async def _git(args, cwd, env, *, stage, deadline, valid):
    require(valid() and time.monotonic()<deadline,"初始化授权已撤销或超过总时限")
    # Child Git can spawn helpers (remote-https, index-pack). Kill the process
    # tree on cancellation, time/size breach or oversized stdout. Never expose
    # stderr, which may contain transport or account details.
    kwargs={"start_new_session":True} if os.name!="nt" else {}
    try:
        proc=await asyncio.create_subprocess_exec("git",*args,cwd=str(cwd),env=env,
            stdin=asyncio.subprocess.DEVNULL,stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,**kwargs)
    except OSError:
        raise GrantError("本地 Git 启动失败") from None
    async def read():
        out=bytearray()
        while chunk:=await proc.stdout.read(8192):
            out.extend(chunk)
            require(len(out)<=MAX_GIT_OUTPUT,"Git 输出超过安全限制")
        return bytes(out)
    reader=asyncio.create_task(read())
    try:
        while proc.returncode is None or not reader.done():
            require(valid() and time.monotonic()<deadline,"初始化授权已撤销或超过总时限")
            if reader.done():
                reader.result()
            await asyncio.to_thread(_check_stage,stage)
            if proc.returncode is not None and reader.done():
                break
            await asyncio.sleep(0.25)
        result=reader.result()
        require(proc.returncode==0,"受限 Git 操作失败，未发布任何变更")
        await asyncio.to_thread(_check_stage,stage)
        return result.decode("utf8",errors="strict").strip()
    except UnicodeError:
        raise GrantError("Git 输出编码异常") from None
    finally:
        if proc.returncode is None:
            await _kill_tree(proc)
        if not reader.done():
            reader.cancel()
        await asyncio.gather(reader,return_exceptions=True)


async def _clone(source, ref, branch, target, private_dir, token, valid):
    """Official HTTPS only. File transport exists solely for isolated test fixtures."""
    is_file=source.startswith("file:")
    require(source.startswith(_URL_PREFIX) or (is_file and get_settings().github_allow_local_stub),
            "Git 克隆来源不受信")
    meta=private_dir/"meta"
    meta.mkdir()
    hooks=meta/"hooks"; hooks.mkdir()
    template=meta/"template"; template.mkdir()
    cfg=meta/"gitconfig"; cfg.write_text("",encoding="utf8")
    env=github_import._git_env("file:" if is_file else _URL_PREFIX.rstrip("/"),token,
                              str(hooks),str(template),str(cfg))
    # No redirect, no protocol fallback, no hooks or inherited config.
    env["GIT_ALLOW_PROTOCOL"]="file" if is_file else "https"
    for k,v in [("http.followRedirects","false"),("http.sslVerify","true"),("protocol.http.allow","never"),
                ("protocol.ext.allow","never"),("protocol.ssh.allow","never")]:
        i=int(env["GIT_CONFIG_COUNT"])
        env[f"GIT_CONFIG_KEY_{i}"]=k; env[f"GIT_CONFIG_VALUE_{i}"]=v
        env["GIT_CONFIG_COUNT"]=str(i+1)
    deadline=time.monotonic()+CLONE_DEADLINE_SECONDS
    await asyncio.to_thread(_check_stage,private_dir)
    async def run(args,cwd):
        return await _git(args,cwd,env,stage=private_dir,deadline=deadline,valid=valid)
    require(valid(),"授权已撤销")
    remote=await run(["ls-remote","--exit-code","--heads",source,"refs/heads/"+ref],private_dir)
    lines=remote.splitlines()
    require(len(lines)==1 and re.fullmatch(r"[0-9a-f]{40}\s+refs/heads/"+re.escape(ref),lines[0]),
            "远端分支不存在或引用格式异常")
    commit=lines[0].split()[0]
    require(valid(),"授权已撤销")
    await run(["clone","--depth","1","--single-branch","--branch",ref,"--no-tags",
                "--no-recurse-submodules","--",source,str(target)],private_dir)
    require(valid(),"授权已撤销")
    require(await run(["remote","get-url","origin"],target)==source,"克隆来源不一致")
    require(await run(["rev-parse","HEAD"],target)==commit,"远端分支在克隆时发生变化")
    require(not await run(["status","--porcelain"],target),"克隆工作区不干净")
    # No force/reset/push, create strictly new local branch.
    await run(["switch","-c",branch],target)
    require(await run(["symbolic-ref","--short","HEAD"],target)==branch
            and await run(["rev-parse","HEAD"],target)==commit,"候选分支校验失败")
    require(not await run(["status","--porcelain"],target),"候选工作区不干净")
    return commit


async def initialize(db, g, args):
    """Caller consumes active proposal before any network request and owns DB commit."""
    from . import ceo_routine_ops as ops
    require(type(args) is dict and set(args)=={"proposal"} and isinstance(args["proposal"],str),
            "只能指定已经批准的初始化编号")
    key=args["proposal"]
    rec=g.get("initializations",{}).get(key)
    require(rec and g["_valid"]() and isinstance(g.get("_rollback"),list),"初始化未授权或已用完")
    root,pin=root_identity()
    require(pin==rec["rootPin"] and str(root)==rec["root"],"工作区身份已经变化")
    require(await connector_pin(db)==rec["connectorPin"],"GitHub 连接器身份已经变化")
    target=target_identity(root,rec["directory"])
    require(str(target)==rec["targetPath"],"目标路径身份已经变化")
    await unoccupied(db,target)
    if rec["team"] is not None:
        selected_team=await ops.team(db,g,rec["team"],mutate=True)
        require((display_title(selected_team.name) or f"团队 #{rec['team']}")==rec["teamName"],
                "选定团队名称已改变，请重新批准")
    require(github_import.api_base()=="https://api.github.com" and github_import.web_base()=="https://github.com",
            "GitHub 连接配置必须使用官方端点")
    require(g["_valid"](),"授权已撤销")
    # Existing owner-approved connector resolves the token only here.
    try:
        token=await github_import._github_token(db)
        repo=await github_import.verify_repository(token,rec["repositoryId"])
    except github_import.GitHubError:
        raise GrantError("GitHub 仓库身份验证失败或连接器失效") from None
    require(repo["canRead"] and not repo["archived"] and repo["fullName"]==rec["fullName"],
            "仓库身份或读取权限不匹配")
    require(type(repo.get("sizeKiB")) is int and 0<=repo["sizeKiB"]<=MAX_REPO_KIB,
            "GitHub 仓库大小未知或超过 256 MiB 初始化限制")
    require(shutil.disk_usage(root).free>=MIN_FREE_BYTES,"工作区剩余磁盘空间不足")
    source=_URL_PREFIX+rec["fullName"]+".git"
    with tempfile.TemporaryDirectory(prefix=".qf-init-",dir=str(root)) as private:
        stage=Path(private)/"repo"
        commit=await _clone(source,rec["ref"],rec["branch"],stage,Path(private),token,g["_valid"])
        require(g["_valid"](),"授权已撤销")
        current,pin2=root_identity()
        require(current==root and pin2==pin and await connector_pin(db)==rec["connectorPin"],
                "初始化期间工作区或连接器身份已变化")
        require(target_identity(root,rec["directory"])==target,"目标已被占用")
        await unoccupied(db,target)
        # Stage is an isolated clone. Reserve the exact destination with an
        # exclusive mkdir before moving its children. This works on Windows,
        # avoids replacing an existing directory even in a collision, and
        # nothing is published in the database until all moves succeed.
        target.mkdir(exist_ok=False)
        st=target.stat()
        owner=(st.st_dev,st.st_ino)
        def rollback():
            # Preserve request-owned bytes in recovery instead of recursively
            # deleting any path that another local program may have modified.
            try:
                if root_identity()!=(root,pin):
                    return
                safe_path(target)
                now=target.stat()
                if (now.st_dev,now.st_ino)!=owner:
                    return
                recovery=root/(".qf-init-rollback-"+secrets.token_hex(12))
                if recovery.exists():
                    return
                os.rename(target,recovery)
            except (OSError,PermissionError,GrantError,RuntimeError):
                # Never delete/overwrite a conflicting path.
                return
        g["_rollback"].append(rollback)
        for item in stage.iterdir():
            dest=target/item.name
            require(not dest.exists() and not dest.is_symlink(),"初始化目标在迁移中被占用")
            os.rename(item,dest)
        project=Project(name=rec["name"],path=str(target),description="CEO 授权初始化候选项目",
                        base_branch=rec["branch"],base_commit=commit,team_id=rec["team"],
                        source="import",code_dir="src",art_dir="assets",status="active")
        db.add(project)
        await db.flush()
        g["projects"][str(project.id)]=ops.project_stamp(project)
        g["initializations"].pop(key)
        db.add(SecurityAuditEvent(kind="permission",severity="info",actor="CEO",
            subject="project:"+str(project.id),action="ceo.project.initialize",
            detail=f"批准仓库 {rec['fullName']}，候选分支 {rec['branch']}，基线 {commit[:12]}",
            scope="project:"+str(project.id),outcome="ok"))
        await db.flush()
        require(g["_valid"](),"授权已撤销")
        return dict(project=ops.project_view(project),commit=commit,branch=rec["branch"],
                    proposal=key,network="approved_git_read",pushed=False,merged=False)


async def prepare_maintenance(db, proposals, selected):
    """Separate exact protected-file draft permission on a locked candidate.

    This does not authorize local code execution, protected credential/config
    paths, a live installation, branch merge or a reusable wildcard exception.
    """
    from . import ceo_routine_ops as ops
    from .services import ceo_scope
    require(type(proposals) is list and len(proposals)<=4,"最多批准四个受保护维护草稿")
    out={}
    for proposal in proposals:
        require(type(proposal) is dict and set(proposal)=={"project","files","head","reason"},
                "受保护维护字段不完整")
        p=await ops.project(db,selected,proposal["project"])
        require(_BRANCH.fullmatch(p.base_branch),"受保护维护只能在 qf/ 或 candidate/ 候选分支")
        root=ops.root_path(p)
        data=get_settings().data_dir.resolve()
        require(root!=data and data not in root.parents and root not in data.parents,
                "受保护维护不得针对程序数据目录")
        files=proposal["files"]
        require(type(files) is list and 1<=len(files)<=8 and all(ceo_scope.allowed(f) for f in files)
                and len({f.casefold() for f in files})==len(files)
                and any(not ops.ordinary_path(f) for f in files),
                "受保护维护只允许明确代码文件，禁止凭据、配置和任意路径")
        require(type(proposal["head"]) is str and re.fullmatch("[0-9a-f]{40}",proposal["head"]),
                "受保护维护必须明确锁定候选提交")
        reason=ops.content(proposal["reason"],400)
        rules,base=await ops.baseline(p,files,False,None)
        require(base["head"]==proposal["head"] and rules["edit"]==files,
                "受保护维护只允许当前锁定提交中的现有小型文本文件")
        rec=dict(project=p.id,projectName=display_title(p.name) or f"项目 #{p.id}",
                 projectPin=ops.project_stamp(p),files=files,head=base["head"],
                 branch=p.base_branch,reason=reason,rules=rules,scope=base)
        key=hashlib.sha256(json.dumps(rec,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        require(key not in out,"重复的受保护维护申请")
        out[key]=rec
    return out


def maintenance_view(entries):
    return [dict(id=k,project=v["project"],projectName=v["projectName"],branch=v["branch"],head=v["head"],
                 files=v["files"],paths=v["files"],reason=v["reason"],fixedTests=False,manualMerge=True)
            for k,v in entries.items()]


def maintenance_matches(p, record, files, rules, base):
    from . import ceo_routine_ops as ops
    from .services import ceo_scope
    require(type(record) is dict and record.get("project")==p.id
            and record.get("projectPin")==ops.project_stamp(p) and record.get("branch")==p.base_branch
            and bool(_BRANCH.fullmatch(p.base_branch)) and type(files) is list
            and all(ceo_scope.allowed(f) for f in files) and record.get("files")==files
            and record.get("head")==base.get("head") and record.get("scope")==base
            and record.get("rules")==rules and rules.get("edit")==files and not rules.get("verify"),
            "受保护维护文件、候选分支或基线与业主批准不一致")
