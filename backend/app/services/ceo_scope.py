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


_ATTRS = ("text", "eol", "crlf", "filter", "ident", "working-tree-encoding")


def _git_blob(raw, oid):
    # Check the actual locked Git object identity without running clean/smudge
    # filters, decoding binary output, or using an untrusted path as an argv.
    require(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid))
    content = b"blob " + str(len(raw)).encode("ascii") + b"\0" + raw
    return (hashlib.sha1(content) if len(oid) == 40 else hashlib.sha256(content)).hexdigest() == oid


def _pure_lf(raw):
    # Only a homogeneous textual newline conversion qualifies. Never map
    # mixed line endings, bare CR or arbitrary whitespace to an approved blob.
    if b"\r" not in raw:
        return raw
    if b"\r" in raw.replace(b"\r\n", b"") or b"\n" in raw.replace(b"\r\n", b""):
        return None
    return raw.replace(b"\r\n", b"\n")


def _metadata(root, project_root):
    root, project = Path(root), Path(project_root)
    for path in (root, project, project/".git", project/".git"/"config",
                 project/".git"/"info", project/".git"/"info"/"attributes"):
        safe_path(path)
    require(root.is_absolute() and root.resolve(strict=True) == root
            and project.is_absolute() and project.resolve(strict=True) == project
            and (project/".git").is_dir())
    git = root/".git"
    safe_path(git)
    if root == project:
        meta = git
    else:
        # Independently check the linked worktree metadata before invoking
        # Git here, including at the later fixed-test execution boundary.
        require(root.parent == project/".quotaforge"/"worktrees"
                and re.fullmatch(r"task-[0-9]+", root.name))
        for path in (root.parent.parent, root.parent, project/".git"/"worktrees"):
            safe_path(path)
        require(git.is_file() and git.stat().st_size <= 4096)
        pointer = git.read_text("utf8").strip()
        require(pointer.startswith("gitdir: "))
        meta = Path(pointer.removeprefix("gitdir: "))
        if not meta.is_absolute():
            meta = root/meta
        meta = Path(os.path.abspath(meta))
        require(meta.parent == project/".git"/"worktrees")
        safe_path(meta)
        require(meta.resolve(strict=True) == meta)
        for path in (meta/"gitdir", meta/"commondir"):
            safe_path(path)
            require(path.is_file() and path.stat().st_size <= 4096)
        backlink = Path((meta/"gitdir").read_text("utf8").strip())
        if not backlink.is_absolute():
            backlink = meta/backlink
        require(Path(os.path.abspath(backlink)) == git and backlink.resolve(strict=True) == git)
        common = Path(os.path.abspath(meta/Path((meta/"commondir").read_text("utf8").strip())))
        require(common == project/".git" and common.resolve(strict=True) == common)
    for path in (meta/"HEAD", meta/"index", meta/"config.worktree"):
        safe_path(path)
    return root


async def _attrs(root, rel):
    p = Path(root)
    for component in ["", *rel.split("/")[:-1]]:
        p /= component
        attr_file = p/".gitattributes"
        safe_path(attr_file)
        require(not attr_file.exists() or attr_file.is_file())
    async def read(cached):
        _, out, _ = await git_ops.run_git(
            ["check-attr", *(["--cached"] if cached else []), "-z", *_ATTRS, "--", rel],
            cwd=str(root))
        entries = out.split("\0")
        require(entries[-1] == "" and len(entries) == len(_ATTRS)*3 + 1)
        result = {}
        for i in range(0, len(entries)-1, 3):
            file, key, value = entries[i:i+3]
            require(file == rel and key in _ATTRS and key not in result)
            result[key] = value
        return result
    values = await read(True)
    require(values == await read(False))
    # These attributes imply transformations other than EOL checkout or an
    # external process. They are not covered by this owner's text-file grant.
    require(values["crlf"] == "unspecified")
    require(all(values[k] in ("unspecified", "unset") for k in
                ("filter", "ident", "working-tree-encoding")))
    return values


async def _config(root, name, default, *, boolean=False):
    code, value, _ = await git_ops.run_git(["config", "--get", name], cwd=str(root), check=False)
    require(code in (0, 1))
    if code == 1:
        return default
    if boolean and value.lower() != "input":
        _, value, _ = await git_ops.run_git(["config", "--type=bool", "--get", name], cwd=str(root))
    return value.lower()


async def _git_identity(root, rel, head):
    require(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head))
    _, entry, _ = await git_ops.run_git(["ls-tree", head, "--", rel], cwd=str(root))
    match = re.fullmatch(r"(100644|100755) blob ([0-9a-f]{40}|[0-9a-f]{64})\t" + re.escape(rel), entry)
    require(match is not None)
    mode, oid = match.groups()
    _, entry, _ = await git_ops.run_git(["ls-files", "--stage", "--", rel], cwd=str(root))
    require(entry == f"{mode} {oid} 0\t{rel}")
    _, entry, _ = await git_ops.run_git(["ls-files", "--eol", "-z", "--", rel], cwd=str(root))
    match = re.fullmatch(r"i/(lf|crlf|mixed|none|-text) +w/(lf|crlf|mixed|none|-text) +attr/[^\0]*\t"
                         + re.escape(rel) + r"\0", entry)
    require(match is not None)
    classified, working = match.groups()
    attrs = await _attrs(root, rel)
    autocrlf = await _config(root, "core.autocrlf", "false", boolean=True)
    eol = await _config(root, "core.eol", "native")
    require(autocrlf in ("true", "false", "input") and eol in ("native", "lf", "crlf"))
    return {"blob": oid, "mode": mode, "index_eol": classified, "attributes": attrs,
            "autocrlf": autocrlf, "core_eol": eol}, working


def _checkout_eol(identity):
    attrs = identity["attributes"]
    text = attrs["text"]
    if identity["index_eol"] != "lf" or text == "unset":
        return None
    if text not in ("set", "auto", "unspecified") or attrs["eol"] not in ("lf", "crlf", "unspecified", "unset"):
        return None
    if attrs["eol"] in ("lf", "crlf"):
        return attrs["eol"]
    if text == "unspecified" and identity["autocrlf"] == "false":
        return None
    if identity["autocrlf"] == "true":
        return "crlf"
    if identity["autocrlf"] == "input":
        return "lf"
    return ("crlf" if os.linesep == "\r\n" else "lf") if identity["core_eol"] == "native" else identity["core_eol"]


async def _root_pin(root, rel, head):
    digest, text = inspect(root, rel, True)
    raw = text.encode("utf8")
    identity, working = await _git_identity(root, rel, head)
    normalized = _pure_lf(raw)
    checkout_eol = _checkout_eol(identity)
    # An LF/CRLF owner root that is clean under Git's actual text rules
    # may have bytes different from the locked object. Its exact raw digest
    # is always preserved independently from the proof of checkout bytes.
    require(_git_blob(raw, identity["blob"]) or
            (checkout_eol is not None and normalized is not None and working in ("lf", "crlf")
             and _git_blob(normalized, identity["blob"])))
    expected = None
    if (checkout_eol and normalized is not None and working in ("lf", "crlf")
            and _git_blob(normalized, identity["blob"])):
        converted = normalized.replace(b"\n", b"\r\n") if checkout_eol == "crlf" else normalized
        expected = hashlib.sha256(converted).hexdigest()
    return digest, {**identity, "checkout_digest": expected}


async def _recheck_root(root, rel, scope):
    root = _metadata(root, root)
    require(await git_ops.rev_parse(str(root), "HEAD") == scope["head"])
    # Retain the original raw pin even when Git regards CRLF and LF equivalent.
    require(inspect(root, rel, True)[0] == scope["inputs"][rel])
    if "checkout" in scope:
        digest, proof = await _root_pin(root, rel, scope["head"])
        require(digest == scope["inputs"][rel] and proof == scope["checkout"][rel])
    else:
        await _attrs(root, rel)
    await git_ops.run_git(["diff", "--no-ext-diff", "--no-textconv", "--quiet", scope["head"], "--", rel], cwd=str(root))
    require(inspect(root, rel, True)[0] == scope["inputs"][rel])


async def checkout_input(root, project_root, rel, scope, *, snapshot=None):
    """Return exact raw checkout bytes' digest and text after Git-aware proof."""
    await _recheck_root(project_root, rel, scope)
    root = _metadata(root, project_root)
    digest, text = inspect(root, rel, True)
    if snapshot is not None:
        require(digest == snapshot)
    proof = scope.get("checkout", {}).get(rel)
    if proof is not None:
        identity, working = await _git_identity(root, rel, scope["head"])
        require(identity == {k: v for k, v in proof.items() if k != "checkout_digest"})
        if digest != scope["inputs"][rel]:
            # Only the exact byte sequence derived from the pinned blob and
            # checkout policy may differ. A mixed/binary working classification
            # or altered Git index/attributes/config must fail closed.
            expected = proof["checkout_digest"]
            require(expected and digest == expected and working == _checkout_eol(identity))
    else:
        # Old saved grants without a checkout proof never receive conversion
        # authority retroactively.
        require(digest == scope["inputs"][rel])
    require(inspect(root, rel, True)[0] == digest)
    return digest, text


async def baseline(project, edits, profiles):
    require(type(edits) is list and len(edits) <= 8 and all(allowed(f) for f in edits))
    require(len(set(f.casefold() for f in edits)) == len(edits) and profiles in ([], [PROFILE]))
    if not edits and not profiles:
        return {}
    root = _metadata(project.path, project.path)
    head = await git_ops.rev_parse(str(root), project.base_branch)
    require(await git_ops.rev_parse(str(root), "HEAD") == head)
    entries, checkout = {}, {}
    for rel in edits + ([TEST] if profiles else []):
        digest, proof = await _root_pin(root, rel, head)
        await git_ops.run_git(["diff", "--no-ext-diff", "--no-textconv", "--quiet", head, "--", rel], cwd=str(root))
        entries[rel], checkout[rel] = digest, proof
    return dict(head=head, inputs=entries, checkout=checkout)


async def validate(task, project, scope, rules, head):
    require(set(rules["edit"]) <= set(task.deliverables))
    if scope:
        require(head == scope["head"] and await git_ops.rev_parse(project.path, "HEAD") == head)
        if rules["verify"]:
            await _recheck_root(project.path, TEST, scope)
    for rel in task.deliverables:
        present = rel in rules["edit"]
        value = inspect(project.path, rel, present)
        if present:
            require(value[0] == scope["inputs"][rel])
            await _recheck_root(project.path, rel, scope)
        else:
            _, entry, _ = await git_ops.run_git(["ls-tree", head, "--", rel], cwd=project.path)
            require(not entry)


async def verify(root, scope, forbidden, *, project_root=None, checkout_digest=None):
    if project_root is not None:
        digest, _ = await checkout_input(root, project_root, TEST, scope, snapshot=checkout_digest)
    else:
        require("checkout" not in scope and inspect(root, TEST, True)[0] == scope["inputs"][TEST])
        digest = scope["inputs"][TEST]
    # Resolve on the desktop host before changing child cwd. Never fall back
    # to searching the generated worktree for the interpreter.
    binary = shutil.which("python")
    require(binary and os.path.isabs(binary) and not Path(binary).resolve().is_relative_to(Path(root)))
    require(inspect(root, TEST, True)[0] == digest)
    if project_root is not None:
        require(inspect(project_root, TEST, True)[0] == scope["inputs"][TEST])
    result = await run_verify_command(COMMAND, cwd=str(root), timeout=30, allowed={"python"},
                                      extra_forbidden=forbidden, output_limit=512, discard_output=True)
    if project_root is not None:
        await checkout_input(root, project_root, TEST, scope, snapshot=digest)
    else:
        require(inspect(root, TEST, True)[0] == digest)
    result.output = "项目测试超时" if result.timed_out else "项目测试通过" if result.passed else "项目测试失败或无法启动"
    return result.to_dict()
