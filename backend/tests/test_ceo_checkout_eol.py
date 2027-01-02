"""Proof of legitimate Git checkout conversion, never normalized authorization."""
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import ceo_scope, git_ops

REL = "src/old.py"
LF = b"a = 1\nb = 2\n"
CRLF = b"a = 1\r\nb = 2\r\n"
TEST_LF = b"assert 1 + 1 == 2\n"


async def fixture(tmp_path, *, autocrlf=True, attrs=None, raw=LF):
    root = tmp_path/"owner"
    root.mkdir()
    await git_ops.run_git(["init", "-b", "main"], cwd=str(root))
    await git_ops.run_git(["config", "--local", "core.autocrlf", str(autocrlf).lower()], cwd=str(root))
    (root/"src").mkdir()
    (root/"tests").mkdir()
    (root/REL).write_bytes(raw)
    (root/ceo_scope.TEST).write_bytes(TEST_LF)
    if attrs:
        (root/".gitattributes").write_bytes(attrs)
    await git_ops.commit_all(str(root), "approved fixture")
    project = SimpleNamespace(path=str(root), base_branch="main")
    wt = root/".quotaforge"/"worktrees"/"task-1"
    return root, project, wt


async def create_checkout(tmp_path, **kwargs):
    root, project, wt = await fixture(tmp_path, **kwargs)
    scope = await ceo_scope.baseline(project, [REL], [ceo_scope.PROFILE])
    config = (root/".git/config").read_bytes()
    await git_ops.worktree_add(str(root), str(wt), "qf/task-1", scope["head"])
    assert (root/".git/config").read_bytes() == config
    return root, wt, scope


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", ["autocrlf", "attribute", "owner-crlf"])
async def test_real_git_checkout_eol_and_exact_owner_pin(tmp_path, policy):
    options = ({"autocrlf": False, "attrs": b"*.py text eol=crlf\n"} if policy=="attribute" else
               {"raw": CRLF} if policy=="owner-crlf" else {})
    root, wt, scope = await create_checkout(tmp_path, **options)
    assert (wt/REL).read_bytes() == CRLF
    assert scope["inputs"][REL] == hashlib.sha256(options.get("raw", LF)).hexdigest()
    assert scope["checkout"][REL]["checkout_digest"] == hashlib.sha256(CRLF).hexdigest()
    digest, text = await ceo_scope.checkout_input(wt, root, REL, scope)
    assert digest == hashlib.sha256(CRLF).hexdigest() and text.encode() == CRLF
    test_digest, _ = await ceo_scope.checkout_input(wt, root, ceo_scope.TEST, scope)
    assert (await ceo_scope.verify(wt, scope, [], project_root=root, checkout_digest=test_digest))["passed"]
    # Owner's root bytes are not silently rewritten, even though a normalized
    # Git diff considers the LF and CRLF versions equivalent.
    owner_bytes = (root/REL).read_bytes()
    changed = LF if owner_bytes == CRLF else CRLF
    (root/REL).write_bytes(changed)
    _, diff, _ = await git_ops.run_git(["diff", "--no-ext-diff", "--no-textconv", "--", REL], cwd=str(root))
    assert not diff
    with pytest.raises(PermissionError):
        await ceo_scope.checkout_input(wt, root, REL, scope)


@pytest.mark.asyncio
@pytest.mark.parametrize("raw,replacement", [
    (LF, CRLF),
    (b"a = 1\r\nb = 2\n", LF),
    (b"a = 1\rb = 2\n", LF),
])
async def test_no_eol_authority_without_git_proof(tmp_path, raw, replacement):
    root, wt, scope = await create_checkout(tmp_path, autocrlf=False, raw=raw)
    assert scope["checkout"][REL]["checkout_digest"] is None
    assert (await ceo_scope.checkout_input(wt, root, REL, scope))[1].encode() == raw
    (wt/REL).write_bytes(replacement)
    with pytest.raises(PermissionError):
        await ceo_scope.checkout_input(wt, root, REL, scope)


@pytest.mark.asyncio
@pytest.mark.parametrize("tamper", ["content", "mixed", "style-after-read", "index", "policy", "metadata", "test"])
async def test_checkout_and_test_must_remain_authorized(tmp_path, tamper):
    root, wt, scope = await create_checkout(tmp_path)
    digest, _ = await ceo_scope.checkout_input(wt, root, REL, scope)
    test_digest, _ = await ceo_scope.checkout_input(wt, root, ceo_scope.TEST, scope)
    if tamper == "content":
        (wt/REL).write_bytes(CRLF.replace(b"2", b"3"))
    elif tamper == "mixed":
        (wt/REL).write_bytes(b"a = 1\r\nb = 2\n")
    elif tamper == "style-after-read":
        (wt/REL).write_bytes(LF)
        _, diff, _ = await git_ops.run_git(["diff", "--no-ext-diff", "--no-textconv", "--", REL], cwd=str(wt))
        assert not diff
    elif tamper == "index":
        (wt/REL).write_bytes(CRLF.replace(b"2", b"3"))
        await git_ops.run_git(["add", REL], cwd=str(wt))
        (wt/REL).write_bytes(CRLF)
    elif tamper == "policy":
        await git_ops.run_git(["config", "--local", "core.autocrlf", "false"], cwd=str(root))
    elif tamper == "metadata":
        git = wt/".git"
        # Git for Windows hides the gitdir pointer; CREATE_ALWAYS on a
        # hidden file fails before any security checks. Replace the actual
        # pointer with a forged one, then restore the original fixture file.
        saved = wt/".git-original-fixture"
        git.rename(saved)
        try:
            git.write_text("gitdir: " + str(root/".git"/"unapproved-metadata") + "\n", encoding="utf8")
            with pytest.raises((PermissionError, OSError)):
                await ceo_scope.checkout_input(wt, root, REL, scope, snapshot=digest)
        finally:
            git.unlink(missing_ok=True)
            saved.rename(git)
        return
    else:
        (root/ceo_scope.TEST).write_bytes(TEST_LF.replace(b"\n", b"\r\n"))
        with pytest.raises(PermissionError):
            await ceo_scope.verify(wt, scope, [], project_root=root, checkout_digest=test_digest)
        return
    with pytest.raises((PermissionError, OSError)):
        await ceo_scope.checkout_input(wt, root, REL, scope, snapshot=digest)


@pytest.mark.asyncio
@pytest.mark.parametrize("attrs", [b"*.py filter=unsafe\n", b"*.py ident\n",
                                   b"*.py working-tree-encoding=UTF-8\n"])
async def test_other_checkout_transforms_not_covered(tmp_path, attrs):
    root, project, _ = await fixture(tmp_path, attrs=attrs)
    with pytest.raises(PermissionError):
        await ceo_scope.baseline(project, [REL], [])


@pytest.mark.asyncio
async def test_explicit_binary_and_legacy_scope_do_not_gain_conversion(tmp_path):
    root, wt, scope = await create_checkout(tmp_path, attrs=b"src/*.py -text\n")
    assert (wt/REL).read_bytes() == LF
    assert scope["checkout"][REL]["checkout_digest"] is None
    (wt/REL).write_bytes(CRLF)
    with pytest.raises(PermissionError):
        await ceo_scope.checkout_input(wt, root, REL, scope)
    # Legacy snapshots never gain new conversion rights retrospectively.
    legacy = {"head": scope["head"], "inputs": scope["inputs"]}
    with pytest.raises(PermissionError):
        await ceo_scope.checkout_input(wt, root, REL, legacy)


@pytest.mark.asyncio
async def test_worktree_hardlinks_still_rejected(tmp_path):
    root, wt, scope = await create_checkout(tmp_path)
    try:
        os.link(wt/REL, wt/"src/alias.py")
    except OSError:
        pytest.skip("hard links unavailable in this test filesystem")
    with pytest.raises(PermissionError):
        await ceo_scope.checkout_input(wt, root, REL, scope)
