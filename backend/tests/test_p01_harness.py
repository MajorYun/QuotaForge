"""B5 P1-02..P1-05: sessions, context pack, tools/manifest, reviews, supply chain, engine integration."""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.db import SessionLocal
from app.services import (
    budget,
    context_pack,
    effort,
    review,
    sessions,
    supply_chain,
    tools as tools_service,
)
from app.services.tools import ToolDenied
from tests.helpers import (
    create_project,
    create_team,
    get_tasks,
    set_scenario,
    wait_task_status,
    wait_until,
)


def _role(rid=1, **kw):
    base = {"id": rid, "name": "开发者", "template_key": "developer", "reasoning_level": "medium",
            "allowed_tools": ["read_files", "write_files", "run_tests"],
            "permissions": {"edit_files": True, "run_commands": True}}
    base.update(kw)
    return SimpleNamespace(**base)


def _task(**kw):
    base = {"id": 21, "title": "实现配置加载", "description": "为配置模块补充加载函数",
            "goal": "加载配置", "acceptance_criteria": ["函数可加载 JSON"],
            "allowed_paths": ["src/"], "deliverables": ["src/config.py"],
            "verify_commands": ["python -m py_compile src/config.py"]}
    base.update(kw)
    return SimpleNamespace(**base)


# ---------------------------------------------------------------------------
# SessionBinding
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_session_bindings_reuse_isolate_and_sensitive_review(client):
    role = _role(101)
    pid = 91001
    async with SessionLocal() as db:
        first = await sessions.resolve_binding(db, project_id=pid, task_id=1, chain_id="task:1",
                                               purpose="execute", role=role, provider_id=1, account_id=1,
                                               model_key="m-a", base_commit="c1")
        assert first["decision"] == "new" and first["reason"] == "no_previous_session"
        assert first["sessionId"] is None and first["reused"] is False
        await db.commit()
        second = await sessions.resolve_binding(db, project_id=pid, task_id=1, chain_id="task:1",
                                                purpose="execute", role=role, provider_id=1, account_id=1,
                                                model_key="m-a", base_commit="c1", candidate_session_id="sid-1")
        assert second["decision"] == "reuse" and second["reused"] is True
        assert second["sessionId"] == "sid-1"
        third = await sessions.resolve_binding(db, project_id=pid, task_id=1, chain_id="task:1",
                                                purpose="execute", role=role, provider_id=1, account_id=1,
                                                model_key="m-a", base_commit="c1", compress=True)
        assert third["decision"] == "compress" and third["reason"] == "context_compressed"
        # model change isolates and retires the earlier binding (never deleted)
        isolated = await sessions.resolve_binding(db, project_id=pid, task_id=1, chain_id="task:1",
                                                  purpose="execute", role=role, provider_id=1, account_id=1,
                                                  model_key="m-b", base_commit="c1")
        assert isolated["decision"] == "isolate" and isolated["reason"] == "changed:model"
        assert isolated["sessionId"] is None
        old = await db.get(sessions.SessionBinding, first["bindingId"])
        assert old.status == "retired" and "changed:model" in old.reason
        await db.commit()
        # permission shrink also isolates
        strict = _role(101, permissions={"edit_files": False, "run_commands": True})
        shrink = await sessions.resolve_binding(db, project_id=pid, task_id=1, chain_id="task:1",
                                                purpose="execute", role=strict, provider_id=1, account_id=1,
                                                model_key="m-b", base_commit="c1")
        assert shrink["decision"] == "isolate" and "changed:permission" in shrink["reason"]
        await db.commit()
        # sensitive review purpose always isolates, even on the same chain twice
        rv1 = await sessions.resolve_binding(db, project_id=pid, task_id=1, chain_id="task:1",
                                             purpose="security", role=role, provider_id=1, account_id=1,
                                             model_key="m-a", base_commit="c1")
        assert rv1["decision"] == "new"
        await db.commit()
        rv2 = await sessions.resolve_binding(db, project_id=pid, task_id=1, chain_id="task:1",
                                             purpose="review", role=role, provider_id=1, account_id=1,
                                             model_key="m-a", base_commit="c1")
        assert rv2["decision"] == "new"
        rv3 = await sessions.resolve_binding(db, project_id=pid, task_id=1, chain_id="task:1",
                                             purpose="review", role=role, provider_id=1, account_id=1,
                                             model_key="m-a", base_commit="c1")
        assert rv3["decision"] == "isolate" and rv3["reason"] == "sensitive_review_isolated"
        # failed resume keeps the old session mapping as evidence
        failed = await sessions.mark_resume_failed(db, rv3["bindingId"], "session_expired")
        assert failed["providerSessionId"] is None
        assert failed["decision"] == "resume_failed" and "resume_failed_keep_old" in failed["reason"]
        await db.commit()
        bindings = await sessions.list_bindings(db, task_id=1)
        assert len(bindings) >= 6


# ---------------------------------------------------------------------------
# context pack
# ---------------------------------------------------------------------------
def test_context_pack_cache_and_invalidation():
    context_pack.clear_cache()
    task = _task()
    role = _role(102)
    files = [
        ("src/config.py", "import json\n\n\ndef load_config(path):\n    return json.loads(open(path).read())\n"),
        ("src/other.py", "print('unrelated')\n"),
        ("src/unrelated.py", "\n".join(f"value_{i} = {i}" for i in range(200))),
    ]
    pack = context_pack.build(task=task, role=role, commit="c1", files=files)
    assert pack["cacheHit"] is False
    assert pack["snippets"] and len(pack["snippets"]) <= context_pack.MAX_SNIPPETS
    assert pack["snippets"][0]["path"] == "src/config.py"
    assert pack["usedChars"] <= 4000
    assert pack["cacheKey"] and len(pack["cacheKey"]) == 64
    again = context_pack.build(task=task, role=role, commit="c1", files=files)
    assert again["cacheHit"] is True and again["cacheKey"] == pack["cacheKey"]
    # file change invalidates cache key
    changed_files = [("src/config.py", "def load_config(path):\n    return None\n")] + files[1:]
    changed = context_pack.build(task=task, role=role, commit="c1", files=changed_files)
    assert changed["cacheHit"] is False and changed["cacheKey"] != pack["cacheKey"]
    # commit change invalidates
    other_commit = context_pack.build(task=task, role=role, commit="c2", files=files)
    assert other_commit["cacheKey"] != pack["cacheKey"]
    # permission change invalidates
    other_role = _role(102, permissions={"edit_files": False, "run_commands": True})
    other_perm = context_pack.build(task=task, role=other_role, commit="c1", files=files)
    assert other_perm["cacheKey"] != pack["cacheKey"]
    # budget truncation drops snippets
    tiny = context_pack.build(task=task, role=role, commit="c3", files=files, budget_chars=10)
    assert tiny["snippets"] == [] and tiny["dropped"] >= 1 and tiny["usedChars"] == 0
    rendered = context_pack.render(pack)
    assert "src/config.py:" in rendered and "```" in rendered
    assert "上下文包 cacheKey=" in rendered


# ---------------------------------------------------------------------------
# unified tool surface
# ---------------------------------------------------------------------------
def test_tool_catalog_trimming_and_call_authorization():
    role = _role(103)
    task = _task()
    codex_catalog = {e["name"]: e for e in tools_service.catalog(
        platform_kind="codex", role=role, task=task, project_policy=None, grant=None)}
    assert codex_catalog["read_file"]["allowed"] and codex_catalog["read_file"]["channel"] == "native"
    assert codex_catalog["write_file"]["allowed"] and codex_catalog["write_file"]["scope"] == "write"
    assert codex_catalog["run_test"]["allowed"]
    assert not codex_catalog["run_command"]["allowed"]
    assert codex_catalog["run_command"]["reason"] == "role_denied"
    assert not codex_catalog["mcp_tool"]["allowed"]
    assert codex_catalog["browser_preview"]["reason"] == "platform_unsupported"

    compat = {e["name"]: e for e in tools_service.catalog(
        platform_kind="openai_compatible", role=role, task=task)}
    assert compat["read_file"]["channel"] == "bridge" and compat["read_file"]["allowed"]
    assert compat["apply_patch"]["reason"] == "platform_unsupported"
    assert compat["browser_preview"]["allowed"] is False

    # project policy, grant and provider enablement trim further
    denied_write = {e["name"]: e for e in tools_service.catalog(
        platform_kind="codex", role=role, task=task, project_policy={"allowWrite": False})}
    assert denied_write["write_file"]["reason"] == "project_policy"
    granted = {e["name"]: e for e in tools_service.catalog(
        platform_kind="codex", role=role, task=task, grant={"tools": ["read_file"], "ops": ["execute"]})}
    assert granted["read_file"]["allowed"] is True
    assert granted["write_file"]["reason"] == "grant_denied"
    disabled = {e["name"]: e for e in tools_service.catalog(
        platform_kind="codex", role=role, task=task, provider_enabled=False)}
    assert disabled["read_file"]["reason"] == "provider_disabled"
    # read-only task without verify commands cannot use command tools
    no_verify = _task(verify_commands=[])
    entries = {e["name"]: e for e in tools_service.catalog(platform_kind="codex", role=role, task=no_verify)}
    assert entries["run_test"]["reason"] == "scope_denied"

    # call-time recheck
    ok = tools_service.authorize_call(platform_kind="codex", role=role, task=task,
                                      tool="read_file", args={"path": "src/config.py"})
    assert ok["allowed"] and ok["channel"] == "native"
    with pytest.raises(ToolDenied) as exc:
        tools_service.authorize_call(platform_kind="codex", role=role, task=task,
                                     tool="read_file", args={"path": "../outside.py"})
    assert exc.value.code == "path_outside"
    with pytest.raises(ToolDenied) as exc:
        tools_service.authorize_call(platform_kind="codex", role=role, task=task,
                                     tool="write_file", args={"path": ".env"})
    assert exc.value.code == "sensitive_path"
    with pytest.raises(ToolDenied) as exc:
        tools_service.authorize_call(platform_kind="codex", role=role, task=task,
                                     tool="write_file", args={"path": "docs/x.py"})
    assert exc.value.code == "path_outside"
    with pytest.raises(ToolDenied) as exc:
        tools_service.authorize_call(platform_kind="codex", role=role, task=task,
                                     tool="run_test", args={"command": "rm -rf /"})
    assert exc.value.code == "command_denied"
    with pytest.raises(ToolDenied) as exc:
        tools_service.authorize_call(platform_kind="codex", role=role, task=task,
                                     tool="run_test", args={"command": "python -m pytest -q"})
    assert exc.value.code == "command_denied"
    res = tools_service.authorize_call(platform_kind="codex", role=role, task=task,
                                       tool="run_test", args={"command": "python -m py_compile src/config.py"})
    assert res["allowed"]
    with pytest.raises(ToolDenied) as exc:
        tools_service.authorize_call(platform_kind="codex", role=role, task=task, tool="rm_rf", args={})
    assert exc.value.code == "unknown_tool"
    with pytest.raises(ToolDenied) as exc:
        tools_service.authorize_call(platform_kind="codex", role=role, task=task, tool="read_file", args={})
    assert exc.value.code == "invalid_args"
    with pytest.raises(ToolDenied) as exc:
        tools_service.authorize_call(platform_kind="openai_compatible", role=role, task=task,
                                     tool="browser_preview", args={})
    assert exc.value.code == "platform_unsupported"


# ---------------------------------------------------------------------------
# manifest and staged delivery validation
# ---------------------------------------------------------------------------
def test_manifest_schema_and_delivery_rules():
    task = _task(base_commit="a" * 40)
    manifest = tools_service.build_manifest(task)
    assert manifest["version"] == 1
    assert manifest["baseSha"] == "a" * 40
    assert manifest["writeSet"] == ["src/"] and manifest["requiredOutputs"] == ["src/config.py"]
    assert manifest["verifyProfiles"] == ["commands"]
    clean = tools_service.validate_manifest_schema({**manifest, "readSet": ["src/"],
                                                    "expectedHashes": {"src/config.py": "b" * 64}})
    assert clean["expectedHashes"] == {"src/config.py": "b" * 64}
    for broken in (
        {**manifest, "version": 2},
        {**manifest, "unknown": 1},
        {**manifest, "writeSet": "src/"},
        {**manifest, "expectedHashes": {"src/config.py": "xyz"}},
        {**manifest, "verifyProfiles": ["shell"]},
        {**manifest, "limits": {"maxFiles": -1}},
        "not-a-dict",
    ):
        with pytest.raises(ValueError):
            tools_service.validate_manifest_schema(broken)

    good = tools_service.validate_delivery(clean, [
        {"path": "src/config.py", "status": "added", "size": 10, "sha256": "b" * 64}])
    assert good["ok"] is True and good["counts"]["added"] == 1

    out = tools_service.validate_delivery(clean, [{"path": "docs/x.md", "status": "added", "size": 1}])
    assert out["ok"] is False and any(e["code"] == "out_of_scope" for e in out["errors"])

    readonly_manifest = {**clean, "writeSet": ["src/a.py"], "readSet": ["src/"],
                         "requiredOutputs": [], "expectedHashes": {}}
    ro = tools_service.validate_delivery(readonly_manifest, [{"path": "src/b.py", "status": "modified", "size": 1}])
    assert any(e["code"] == "readonly_modified" for e in ro["errors"])

    deleted = tools_service.validate_delivery(clean, [{"path": "src/config.py", "status": "deleted", "size": 0}])
    assert any(e["code"] == "too_many_deletions" for e in deleted["errors"])

    mismatch = tools_service.validate_delivery(clean, [
        {"path": "src/config.py", "status": "modified", "size": 5, "sha256": "c" * 64}])
    assert any(e["code"] == "hash_mismatch" for e in mismatch["errors"])

    missing = tools_service.validate_delivery(clean, [{"path": "src/other.py", "status": "added", "size": 1}])
    assert any(e["code"] == "missing_output" for e in missing["errors"])

    limited = tools_service.validate_delivery({**clean, "limits": {"maxFiles": 1, "maxBytes": 5, "maxDeleted": 0}}, [
        {"path": "src/a.py", "status": "added", "size": 4},
        {"path": "src/config.py", "status": "added", "size": 4}])
    codes = {e["code"] for e in limited["errors"]}
    assert {"too_many_files", "too_large"} <= codes
    assert limited["counts"]["total"] == 2

    parsed = tools_service._parse_status_z("M\tsrc/a.py\0A\tsrc/b.py\0D\tsrc/c.py\0")
    assert [(p["path"], p["status"]) for p in parsed] == [
        ("src/a.py", "modified"), ("src/b.py", "added"), ("src/c.py", "deleted")]
    assert tools_service._split_status_path("M\tsrc/a.py") == ("M", "src/a.py")
    assert tools_service._split_status_path("A") == ("A", "")


@pytest.mark.asyncio
async def test_collect_changes_and_verify_delivery_on_real_git(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src").mkdir()
    (repo / "src" / "base.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "README.md").write_text("readme\n", encoding="utf-8")

    def git(*args):
        out = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, encoding="utf-8",
                             errors="replace", timeout=30)
        assert out.returncode == 0, f"git {args}: {out.stderr}"
        return out.stdout

    git("init", "-q")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.local")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    base = git("rev-parse", "HEAD").strip()
    (repo / "src" / "base.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "src" / "new.py").write_text("def ready():\n    return True\n", encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "note.md").write_text("note\n", encoding="utf-8")

    changes = await tools_service.collect_changes(str(repo), base)
    by_path = {c["path"]: c for c in changes}
    assert by_path["src/base.py"]["status"] == "modified"
    assert by_path["src/new.py"]["status"] == "added" and by_path["src/new.py"]["untracked"] is True
    assert by_path["src/new.py"]["sha256"] and by_path["src/new.py"]["size"] > 0
    assert "docs/note.md" in by_path

    task = _task(base_commit=base, deliverables=["src/new.py"])
    manifest = tools_service.build_manifest(task)
    result = await tools_service.verify_delivery(str(repo), base, manifest)
    assert result["ok"] is False
    assert any(e["code"] == "out_of_scope" and e["path"] == "docs/note.md" for e in result["errors"])

    (repo / "docs" / "note.md").unlink()
    result = await tools_service.verify_delivery(str(repo), base, manifest)
    assert result["ok"] is True, result["errors"]
    assert result["counts"]["total"] == 2


# ---------------------------------------------------------------------------
# structured independent review
# ---------------------------------------------------------------------------
def _report(*, role="code_review", decision="pass", findings=None, checks=None,
            base="a" * 40, head="b" * 40, diff="", reviewer="代码审计员"):
    return {
        "reviewer": reviewer, "role": role, "baseSha": base, "headSha": head,
        "diffDigest": review.diff_digest(diff),
        "checks": checks if checks is not None else [
            {"name": "pytest", "command": "python -m pytest -q", "exitCode": 0, "passed": True}],
        "findings": findings or [], "decision": decision,
    }


def test_review_validation_rules():
    diff = "diff --git a/src/a.py b/src/a.py\n+def ready():\n+    return True\n"
    base, head = "a" * 40, "b" * 40
    kwargs = dict(expected_role="code_review", base_sha=base, head_sha=head, diff=diff,
                  executor_name="开发者", executor_role_id=5, reviewer_role_id=6)
    report = _report(diff=diff, base=base, head=head)
    valid = review.validate_report(report, **kwargs)
    assert valid["valid"] is True and valid["decision"] == "pass"
    assert valid["errors"] == []

    assert review.is_new_format(report) is True
    assert review.is_new_format({"verdict": "pass", "summary": "x", "issues": []}) is False
    legacy = review.validate_report({"verdict": "pass", "summary": "x", "issues": []}, **kwargs)
    assert legacy["valid"] is False and "legacy_format" in legacy["errors"]
    unparsable = review.validate_report("not json at all", **kwargs)
    assert unparsable["decision"] == "invalid" and "unparsable" in unparsable["errors"]

    missing = dict(report)
    missing.pop("diffDigest")
    missing.pop("checks")
    res = review.validate_report(missing, **kwargs)
    assert res["decision"] == "invalid"
    assert "missing:diffDigest" in res["errors"] and "missing:checks" in res["errors"]

    # stale base / head / diff mismatch
    res = review.validate_report(_report(diff=diff, base="c" * 40, head="d" * 40), **kwargs)
    assert {"stale_base", "stale_head"} <= set(res["errors"])
    res = review.validate_report(report, **{**kwargs, "diff": diff + "+extra\n"})
    assert "diff_mismatch" in res["errors"]

    # role mismatch and missing reviewer
    res = review.validate_report(_report(diff=diff, role="security_review", base=base, head=head), **kwargs)
    assert "role_mismatch" in res["errors"]
    res = review.validate_report(_report(diff=diff, base=base, head=head, reviewer=""), **kwargs)
    assert "reviewer_missing" in res["errors"]

    # failed checks cannot pass
    checks = [{"name": "pytest", "command": "pytest -q", "exitCode": 1, "passed": False}]
    res = review.validate_report(_report(diff=diff, base=base, head=head, checks=checks), **kwargs)
    assert "checks_failed_requires_non_pass" in res["errors"]
    assert res["decision"] == "invalid"
    # empty checks impossible
    res = review.validate_report(_report(diff=diff, base=base, head=head, checks=[]), **kwargs)
    assert "checks_missing" in res["errors"]

    # severity rules
    critical = [{"severity": "critical", "path": "src/a.py", "line": 1, "message": "后门",
                 "impact": "任意命令", "fix": "移除"}]
    res = review.validate_report(_report(diff=diff, base=base, head=head, decision="changes_requested",
                                         findings=critical), **kwargs)
    assert "critical_requires_blocked" in res["errors"]
    blocked = review.validate_report(_report(diff=diff, base=base, head=head, decision="blocked",
                                             findings=critical), **kwargs)
    assert blocked["valid"] is True and blocked["decision"] == "blocked"
    major = [{"severity": "major", "path": "src/a.py", "line": 2, "message": "缺边界",
              "impact": "空输入崩溃", "fix": "补检查"}]
    res = review.validate_report(_report(diff=diff, base=base, head=head, decision="pass",
                                         findings=major), **kwargs)
    assert "major_requires_changes_requested" in res["errors"]
    major_no_fix = [{"severity": "major", "path": "src/a.py", "message": "缺边界"}]
    res = review.validate_report(_report(diff=diff, base=base, head=head, decision="changes_requested",
                                         findings=major_no_fix), **kwargs)
    assert "finding_needs_impact_and_fix" in res["errors"]
    bad_sev = [{"severity": "fatal", "path": "src/a.py", "message": "x"}]
    res = review.validate_report(_report(diff=diff, base=base, head=head, findings=bad_sev), **kwargs)
    assert "finding_severity_invalid" in res["errors"]
    bad_path = [{"severity": "minor", "path": "../etc/passwd", "message": "x"}]
    res = review.validate_report(_report(diff=diff, base=base, head=head, findings=bad_path), **kwargs)
    assert "finding_path_invalid" in res["errors"]

    # independence: same author, same role, same session, same reviewer as security pre-review
    res = review.validate_report(_report(diff=diff, base=base, head=head, reviewer="开发者"), **kwargs)
    assert "reviewer_is_author" in res["errors"]
    res = review.validate_report(report, **{**kwargs, "reviewer_role_id": 5})
    assert "not_independent" in res["errors"]
    res = review.validate_report(report, **{**kwargs, "lead_reviewer_role_id": 6})
    assert "reviewers_not_separate" in res["errors"]
    res = review.validate_report(report, **{**kwargs, "session_id": "sess-x", "executor_session_id": "sess-x"})
    assert "session_not_separate" in res["errors"]

    assert review.next_action(valid) == "pass"
    assert review.next_action(blocked) == "blocked"
    assert review.next_action(unparsable) == "invalid"
    rework = review.validate_report(_report(diff=diff, base=base, head=head, decision="changes_requested",
                                            findings=major), **kwargs)
    assert rework["valid"] is True and review.next_action(rework) == "rework"
    assert review.dual_review_required("development", "medium") is True
    assert review.dual_review_required("writing", "low") is False
    assert review.dual_review_required("writing", "high") is True
    assert review.dual_review_required("", "", governance=True) is True


@pytest.mark.asyncio
async def test_review_decisions_recorded_and_exposed(client, tmp_path):
    team = await create_team(client, "审查记录团队", "normal")
    project = await create_project(client, tmp_path, "review-proj", team["id"])
    dev = next(r for r in team["roles"] if r["template_key"] == "developer")
    r = await client.post(f"/api/projects/{project['id']}/tasks", json={
        "title": "审查记录任务", "role_id": dev["id"], "allowed_paths": ["src/"],
        "deliverables": ["src/r.py"]})
    assert r.status_code == 201, r.text
    task = r.json()
    diff = "diff --git a/src/r.py b/src/r.py\n+def ready():\n+    return True\n"
    base, head = "a" * 40, "b" * 40

    async with SessionLocal() as db:
        first = await review.record_decision(
            db, task_id=task["id"], run_id=None, reviewer_name="代码审计员", reviewer_role="code_review",
            reviewer_role_id=dev["id"] + 50, executor_role_id=dev["id"], base_sha=base, head_sha=head,
            diff=diff, report=_report(diff=diff, base=base, head=head), legacy=False,
            executor_name="开发者", session_id="s-review", executor_session_id="s-exec")
        assert first["validation"]["valid"] is True
        await db.commit()
        forged = await review.record_decision(
            db, task_id=task["id"], run_id=None, reviewer_name="开发者", reviewer_role="code_review",
            reviewer_role_id=dev["id"], executor_role_id=dev["id"], base_sha=base, head_sha=head,
            diff=diff, report=_report(diff=diff, base=base, head=head, reviewer="开发者"), legacy=False,
            executor_name="开发者", session_id="s-exec", executor_session_id="s-exec")
        assert forged["validation"]["valid"] is False
        assert "reviewer_is_author" in forged["validation"]["errors"]
        assert forged["review"]["decision"] == "invalid"
        await db.commit()
        legacy = await review.record_decision(
            db, task_id=task["id"], run_id=None, reviewer_name="审计员", reviewer_role="code_review",
            reviewer_role_id=dev["id"] + 51, executor_role_id=dev["id"], base_sha=base, head_sha=head,
            diff=diff, report={"verdict": "pass", "summary": "旧格式通过",
                               "issues": [{"severity": "major", "file": "src/r.py", "message": "缺测试"}]},
            legacy=True)
        assert legacy["validation"]["legacy"] is True
        assert legacy["review"]["legacyFormat"] is True and legacy["review"]["decision"] == "changes_requested"
        assert legacy["review"]["findings"][0]["severity"] == "major"
        await db.commit()

    r = await client.get(f"/api/tasks/{task['id']}/reviews")
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["reviews"]) == 3
    decisions = [x["decision"] for x in body["reviews"]]
    assert decisions == ["pass", "invalid", "changes_requested"]
    assert body["reviews"][1]["invalidReason"]
    assert body["reviews"][2]["legacyFormat"] is True
    assert body["codeReview"]["legacyFormat"] is True
    assert body["dualReviewRequired"] is True
    r = await client.get(f"/api/tasks/{task['id']}/evidence")
    ev = r.json()["evidence"]
    assert sum(1 for e in ev if e["kind"] == "review") == 3
    assert any(e["kind"] == "review" and e["payload"]["legacyFormat"] is True for e in ev)


# ---------------------------------------------------------------------------
# third-party supply chain review
# ---------------------------------------------------------------------------
def _payload(**kw):
    base = {"kind": "skill", "name": "demo-skill", "source": "https://github.com/acme/demo",
            "version": "1.0.0", "commit": "a" * 40, "checksum": "b" * 64, "license": "MIT",
            "dependencies": ["dep@1.2.3"], "hooks": [], "processes": False,
            "permissions": ["files.read"], "dataScope": "", "signatureState": "unknown",
            "signature": False}
    base.update(kw)
    return base


@pytest.mark.asyncio
async def test_supply_chain_lifecycle_cache_and_invalidation(client):
    async with SessionLocal() as db:
        payload = _payload()
        analysis = supply_chain.analyze(payload)
        assert analysis["allowedToApprove"] is True
        assert not next(c["passed"] for c in analysis["checks"] if c["id"] == "signature")
        assert not next(c["passed"] for c in analysis["checks"] if c["id"] == "artifact.digest_match")

        res = await supply_chain.review(db, payload)
        assert res["reused"] is False and res["review"]["state"] == "reviewed"
        review_id = res["review"]["id"]
        await db.commit()
        # reviewing again before approval does not count as an approved cache hit
        res = await supply_chain.review(db, payload)
        assert res["review"]["state"] == "reviewed"
        approved = await supply_chain.approve(db, review_id, "security_lead")
        assert approved["state"] == "approved" and approved["approvedBy"] == "security_lead"
        await db.commit()
        # identical content now reuses the approved conclusion
        reused = await supply_chain.review(db, payload)
        assert reused["reused"] is True and reused["cacheHit"] is True
        assert reused["review"]["id"] == review_id
        # grant check before enabling
        with pytest.raises(supply_chain.SupplyError) as exc:
            await supply_chain.enable(db, review_id, grant={"tools": ["plugin"], "ops": ["install"]})
        assert exc.value.code == "grant_denied"
        enabled = await supply_chain.enable(db, review_id, grant={"tools": ["skill"], "ops": ["install"]},
                                            actual_digest="b" * 64)
        assert enabled["state"] == "enabled"
        await db.commit()
        gate = await supply_chain.check_enable(db, "skill:demo-skill",
                                               grant={"ops": ["install"]}, actual_digest="b" * 64)
        assert gate["allowed"] is True
        # digest mismatch at the install gate invalidates immediately and revokes
        gate = await supply_chain.check_enable(db, "skill:demo-skill", actual_digest="c" * 64)
        assert gate["allowed"] is False and gate["code"] == "digest_mismatch"
        await db.commit()
        gate = await supply_chain.check_enable(db, "skill:demo-skill")
        assert gate["allowed"] is False and gate["code"] == "revoked"
        # any content change invalidates a previous approval
        res = await supply_chain.review(db, _payload(version="1.0.1", checksum="d" * 64))
        assert res["reused"] is False and res["review"]["state"] == "reviewed"
        assert res["changed"] is True
        review_id2 = res["review"]["id"]
        await supply_chain.approve(db, review_id2, "security_lead")
        # permission expansion invalidates too
        expanded = await supply_chain.review(db, _payload(version="1.0.1", checksum="d" * 64,
                                                          permissions=["files.read", "network.read"],
                                                          dataScope="用户选择的仓库文本"))
        assert expanded["reused"] is False and expanded["changed"] is True
        await db.commit()

        # grant scope mismatch on check_enable
        ok = await supply_chain.review(db, _payload(name="other-skill"))
        await supply_chain.approve(db, ok["review"]["id"], "lead")
        denied = await supply_chain.check_enable(db, "skill:other-skill",
                                                 grant={"tools": ["other"], "ops": ["install"]})
        assert denied["allowed"] is False and denied["code"] == "grant_denied"
        assert (await supply_chain.check_enable(db, "skill:missing"))["code"] == "not_reviewed"
        await db.commit()


@pytest.mark.asyncio
async def test_supply_chain_blocks_risky_items(client):
    cases = [
        (_payload(name="bad-url", source="http://github.com/acme/demo"), "url_scheme"),
        (_payload(name="bad-host", source="https://evil.example.com/acme/demo"), "source_not_official"),
        (_payload(name="bad-commit", commit="abc123"), "commit_not_pinned"),
        (_payload(name="bad-checksum", checksum="xyz"), "checksum_missing"),
        (_payload(name="bad-digest", artifactDigest="c" * 64), "digest_mismatch"),
        (_payload(name="bad-sig", signature=True, signatureState="unverified"), "signature_unverified"),
        (_payload(name="fake-verified", signature=True, signatureState="verified"), "signature_unverified"),
        (_payload(name="bad-license", license="GPL-3.0"), "license_unverified"),
        (_payload(name="bad-deps", dependencies=["dep-without-pin"]), "dependencies_unpinned"),
        (_payload(name="bad-hooks", hooks=["postinstall=evil.js"]), "install_hook_present"),
        (_payload(name="bad-process", processes=True, permissions=["files.read"]), "process_undeclared"),
        (_payload(name="bad-perms", permissions=["secrets.read"]), "permissions_blocked"),
        (_payload(name="bad-network", permissions=["network.read"], dataScope=""), "data_scope_missing"),
    ]
    async with SessionLocal() as db:
        for payload, code in cases:
            analysis = supply_chain.analyze(payload)
            codes = {f["code"] for f in analysis["findings"] if f["severity"] == "blocking"}
            assert code in codes, f"{payload['name']}: {codes}"
            assert analysis["allowedToApprove"] is False
            res = await supply_chain.review(db, payload)
            assert res["review"]["state"] == "blocked"
            with pytest.raises(supply_chain.SupplyError) as exc:
                await supply_chain.approve(db, res["review"]["id"], "lead")
            assert exc.value.code == "not_reviewed"
            await db.commit()
        # badges / stars never count as trust
        analysis = supply_chain.analyze(_payload(stars=99999, badges=["official"]))
        assert any(c["id"] == "trust.badges_ignored" for c in analysis["checks"])
        # network permission with declared data scope passes
        scoped = supply_chain.analyze(_payload(permissions=["network.read"], dataScope="仅发送所选文件文本给已配置端点"))
        assert scoped["allowedToApprove"] is True


def test_supply_chain_url_and_redirect_guards():
    assert supply_chain.check_url("https://github.com/acme/demo")["passed"] is True
    for url, code in [
        ("", "url_missing"), ("http://github.com/a/b", "url_scheme"), ("file:///etc/passwd", "url_scheme"),
        ("javascript:alert(1)", "url_scheme"), ("https://user:pw@github.com/a/b", "url_credentials"),
        ("https://localhost/a", "url_host_local"), ("https://127.0.0.1/a", "url_host_local"),
        ("https://intranet/a", "url_host_invalid"), ("https://github.com/a\nb", "url_control_chars"),
    ]:
        res = supply_chain.check_url(url)
        assert res["passed"] is False and res["code"] == code, (url, res)
    same = supply_chain.redirect_allowed("https://github.com/a/b", "https://github.com/c/d")
    assert same["passed"] is True
    cross = supply_chain.redirect_allowed("https://github.com/a/b", "https://evil.example.com/c")
    assert cross["passed"] is False and cross["code"] in ("redirect_blocked", "redirect_cross_host")
    downgrade = supply_chain.redirect_allowed("https://github.com/a/b", "http://github.com/c")
    assert downgrade["passed"] is False
    assert supply_chain.redirect_allowed("https://github.com/a/b", "https://registry.npmjs.org/x",
                                         ("github.com", "registry.npmjs.org"))["passed"] is True


@pytest.mark.asyncio
async def test_supply_chain_http_endpoints(client):
    blocked = await client.post("/api/supply/reviews", json=_payload(name="http-blocked", license="GPL-3.0"))
    assert blocked.status_code == 201, blocked.text
    body = blocked.json()
    assert body["allowedToApprove"] is False and body["review"]["state"] == "blocked"
    rid = body["review"]["id"]
    r = await client.post(f"/api/supply/reviews/{rid}/approve", json={})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "not_reviewed"

    r = await client.post("/api/supply/reviews", json=_payload(name="http-good"))
    assert r.status_code == 201, r.text
    good = r.json()
    assert good["review"]["state"] == "reviewed"
    rid2 = good["review"]["id"]
    r = await client.post(f"/api/supply/reviews/{rid2}/approve", json={"approvedBy": "security_engineer"})
    assert r.status_code == 200 and r.json()["review"]["state"] == "approved"
    r = await client.post(f"/api/supply/reviews/{rid2}/enable",
                          json={"grant": {"tools": ["skill"], "ops": ["install"]}, "actualDigest": "b" * 64})
    assert r.status_code == 200 and r.json()["review"]["state"] == "enabled"
    r = await client.post("/api/supply/check-enable", json={"itemKey": "skill:http-good"})
    assert r.status_code == 200 and r.json()["allowed"] is False and r.json()["code"] == "digest_unknown"
    r = await client.post("/api/supply/check-enable", json={"itemKey": "skill:http-good", "actualDigest": "b" * 64})
    assert r.status_code == 200 and r.json()["allowed"] is True and r.json()["metadataOnly"] is True
    r = await client.get("/api/supply/reviews")
    assert r.status_code == 200 and any(x["itemKey"] == "skill:http-good" for x in r.json()["reviews"])
    r = await client.post(f"/api/supply/reviews/{rid2}/revoke", json={"reason": "漏洞通报"})
    assert r.status_code == 200 and r.json()["review"]["state"] == "revoked"
    r = await client.post("/api/supply/check-enable", json={"itemKey": "skill:http-good"})
    assert r.json()["allowed"] is False and r.json()["code"] == "revoked"
    r = await client.post("/api/supply/check-enable", json={"itemKey": "skill:none"})
    assert r.json()["code"] == "not_reviewed"
    r = await client.post("/api/supply/reviews", json={**_payload(name="x"), "unexpected": 1})
    assert r.status_code == 400
    r = await client.post("/api/supply/check-url", json={"url": "http://github.com/a"})
    assert r.status_code == 200 and r.json()["passed"] is False and r.json()["code"] == "url_scheme"
    assert (await client.post("/api/supply/reviews/999999/approve", json={})).status_code == 404
    assert (await client.get("/api/supply/reviews/999999")).status_code == 404


# ---------------------------------------------------------------------------
# engine integration: snapshots, evidence, params, guard, budget
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_engine_snapshot_evidence_review_and_sessions(client, tmp_path):
    team = await create_team(client, "证据团队", "normal")
    mock = next(p for p in (await client.get("/api/providers")).json()["providers"] if p["kind"] == "mock")
    account = next(a for a in (await client.get("/api/accounts")).json()["accounts"] if a["provider_id"] == mock["id"])
    await set_scenario(client, account["id"], "normal", mock["id"], step_delay=0.0)
    project = await create_project(client, tmp_path, "evidence-proj", team["id"])
    dev = next(r for r in team["roles"] if r["template_key"] == "developer")
    r = await client.post(f"/api/projects/{project['id']}/tasks", json={
        "title": "实现配置读取", "description": "读取 JSON 配置", "role_id": dev["id"],
        "allowed_paths": ["src/"], "deliverables": ["src/config.py"],
        "verify_commands": ["python -m py_compile src/config.py"],
        "execution_plan": {"tier": "S", "effort": "low", "timeoutSeconds": 30,
                           "callUpperBound": {"credits": 2}}})
    assert r.status_code == 201, r.text
    task = r.json()
    assert task["execution_plan"]["tier"] == "S"
    async def finished():
        data = (await client.get(f"/api/tasks/{task['id']}")).json()
        return data if data["status"] in ("awaiting_approval", "failed", "quota_exceeded", "blocked") else None

    done = await wait_until(finished, timeout=40, interval=0.1, desc="任务结束")
    assert done["status"] == "awaiting_approval", {
        k: done.get(k) for k in ("status", "status_detail", "error_code", "test_report", "audit_report")}
    assert done["audit_report"]["verdict"] == "pass"
    assert done["test_report"]["passed"] is True

    r = await client.get(f"/api/tasks/{task['id']}/snapshot", params={"phase": "execute"})
    assert r.status_code == 200, r.text
    snap = r.json()["snapshot"]
    assert snap["phase"] == "execute" and snap["providerKind"] == "mock"
    r = await client.get(f"/api/tasks/{task['id']}/snapshot")
    assert r.status_code == 200 and r.json()["snapshot"]["phase"] == "review"
    assert snap["tier"] == "S"
    eff = snap["params"]["effort"]
    assert eff["requested"] == "low" and eff["requestedSource"] == "task_override"
    assert eff["sent"] == "low" and eff["status"] == "sent"
    assert snap["params"]["timeoutSeconds"] == 30
    assert snap["params"]["timeout"]["source"] == "taskOverride"
    assert snap["guard"]["limits"]["deadlineSeconds"] == 30
    assert snap["manifest"]["writeSet"] == ["src/"]
    assert snap["sessionBindingId"] is not None and snap["planDigest"]

    r = await client.get(f"/api/tasks/{task['id']}/evidence")
    assert r.status_code == 200, r.text
    evidence = r.json()["evidence"]
    kinds = {e["kind"] for e in evidence}
    assert {"manifest", "test", "file", "review"} <= kinds
    manifest_ev = next(e for e in evidence if e["kind"] == "manifest")
    assert manifest_ev["payload"]["manifest"]["version"] == 1
    test_ev = next(e for e in evidence if e["kind"] == "test")
    assert test_ev["exitCode"] == 0 and "py_compile" in test_ev["command"]
    file_ev = next(e for e in evidence if e["kind"] == "file")
    assert file_ev["path"] == "src/config.py" and len(file_ev["sha256"]) == 64 and file_ev["size"] > 0
    review_ev = next(e for e in evidence if e["kind"] == "review")
    assert review_ev["payload"]["legacyFormat"] is True and review_ev["reviewId"]
    assert (await client.get(f"/api/tasks/{task['id']}/evidence", params={"kind": "file"})).json()[
        "evidence"][0]["kind"] == "file"

    r = await client.get(f"/api/tasks/{task['id']}/reviews")
    body = r.json()
    assert body["reviews"] and body["codeReview"]["legacyFormat"] is True
    assert body["codeReview"]["decision"] == "pass"
    assert len(body["codeReview"]["diffDigest"]) == 64 and body["codeReview"]["baseSha"]
    assert body["securityReview"] is None
    assert body["dualReviewRequired"] is True  # development task with risk classification

    r = await client.get(f"/api/tasks/{task['id']}/sessions")
    bindings = r.json()["bindings"]
    assert any(b["purpose"] == "execute" for b in bindings)
    assert any(b["purpose"] == "review" for b in bindings)

    # tools catalog / authorize endpoints over real records
    r = await client.get("/api/tools/catalog", params={"task_id": task["id"], "provider_id": mock["id"]})
    assert r.status_code == 200, r.text
    catalog = {e["name"]: e for e in r.json()["tools"]}
    assert catalog["read_file"]["allowed"] and catalog["read_file"]["channel"] == "native"
    assert catalog["browser_preview"]["allowed"] is False
    r = await client.post("/api/tools/authorize", json={
        "task_id": task["id"], "provider_id": mock["id"], "tool": "read_file",
        "args": {"path": "src/config.py"}})
    assert r.status_code == 200, r.text
    assert r.json()["authorized"] is True
    r = await client.post("/api/tools/authorize", json={
        "task_id": task["id"], "provider_id": mock["id"], "tool": "read_file",
        "args": {"path": "../secret.txt"}})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "path_outside"
    r = await client.get(f"/api/tasks/{task['id']}/evidence", params={"kind": "review"})
    assert len(r.json()["evidence"]) == 1
    r = await client.get(f"/api/tasks/{task['id']}/snapshot", params={"run_id": 999999})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_engine_guard_deadline_stops_and_reports(client, tmp_path):
    team = await create_team(client, "守卫团队", "normal")
    mock = next(p for p in (await client.get("/api/providers")).json()["providers"] if p["kind"] == "mock")
    account = next(a for a in (await client.get("/api/accounts")).json()["accounts"] if a["provider_id"] == mock["id"])
    await set_scenario(client, account["id"], "normal", mock["id"], step_delay=0.45)
    project = await create_project(client, tmp_path, "guard-proj", team["id"])
    dev = next(r for r in team["roles"] if r["template_key"] == "developer")
    r = await client.post(f"/api/projects/{project['id']}/tasks", json={
        "title": "慢任务", "role_id": dev["id"], "allowed_paths": ["src/"],
        "deliverables": ["src/slow_guard.py"], "execution_plan": {"tier": "S", "timeoutSeconds": 1}})
    assert r.status_code == 201, r.text
    task = r.json()

    async def failed():
        r = await client.get(f"/api/tasks/{task['id']}")
        data = r.json()
        return data if data["status"] == "failed" else None

    done = await wait_until(failed, timeout=25, interval=0.1, desc="守卫触发后任务 failed")
    assert done["error_code"] == "deadline", done
    guard_report = done["test_report"]["guard"]
    assert guard_report["trigger"]["code"] == "DEADLINE"
    assert guard_report["lastStep"] and "suggestion" in guard_report
    assert "reportedUsage" in guard_report and isinstance(guard_report["pendingReservations"], list)
    assert "执行守卫触发" in done["status_detail"]
    events = done["events"]
    guard_events = [e for e in events if e["type"] == "guard"]
    assert guard_events and guard_events[0]["payload"]["trigger"]["code"] == "DEADLINE"
    runs = [x for x in done["runs"] if x["phase"] == "execute"]
    assert runs and runs[0]["status"] == "failed" and runs[0]["error_code"] == "deadline"
    r = await client.get(f"/api/tasks/{task['id']}/evidence", params={"kind": "guard"})
    ev = r.json()["evidence"]
    assert len(ev) == 1 and ev[0]["payload"]["trigger"]["code"] == "DEADLINE"
    assert ev[0]["source"] == "watchdog"


@pytest.mark.asyncio
async def test_engine_budget_zero_cap_blocks_before_dispatch(client, tmp_path):
    team = await create_team(client, "预算硬停团队", "normal")
    mock = next(p for p in (await client.get("/api/providers")).json()["providers"] if p["kind"] == "mock")
    account = next(a for a in (await client.get("/api/accounts")).json()["accounts"] if a["provider_id"] == mock["id"])
    await set_scenario(client, account["id"], "normal", mock["id"], step_delay=0.0)
    project = await create_project(client, tmp_path, "budget-block-proj", team["id"])
    dev = next(r for r in team["roles"] if r["template_key"] == "developer")
    # project-scoped zero cap is installed before the task exists so dispatch is blocked preflight
    async with SessionLocal() as db:
        await budget.set_policy(db, scope="project", scope_id=project["id"], unit="credits", window="total", cap=0)
        await db.commit()
    r = await client.post(f"/api/projects/{project['id']}/tasks", json={
        "title": "预算为零", "role_id": dev["id"], "allowed_paths": ["src/"],
        "deliverables": ["src/blocked.py"], "execution_plan": {"callUpperBound": {"credits": 1}}})
    assert r.status_code == 201, r.text
    task = r.json()

    async def blocked():
        data = (await client.get(f"/api/tasks/{task['id']}")).json()
        return data if data["status"] in ("quota_exceeded", "failed", "blocked", "awaiting_approval") else None

    data = await wait_until(blocked, timeout=25, interval=0.1, desc="预算零上限硬停")
    assert data["status"] == "quota_exceeded", {k: data.get(k) for k in ("status", "status_detail", "error_code")}
    assert data["error_code"] == "budget_zero_cap"
    assert "预算" in data["status_detail"]
    types = [e["type"] for e in data["events"]]
    assert "session" not in types and "result" not in types
    runs = data["runs"]
    assert runs and runs[-1]["status"] == "failed" and runs[-1]["error_code"] == "budget_zero_cap"
