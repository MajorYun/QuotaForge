"""Security policy enforcement, approvals, source binding, audit export and skill files.

Covers the backend half of the capability/security handoff:
* the expert tool vocabulary covers every real ``ROLE_TEMPLATES`` value;
* expert create/patch/duplicate write real ``RoleVersion`` snapshots;
* source enable gating is enforced by the backend (not just displayed);
* operation approvals have a full lifecycle and are written to the audit log;
* audit log filtering/paging happens in SQL and exports are redacted;
* skill files are read-only and path-jailed, and "installed" is live-verified.
"""
from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine

from app.config import get_settings
from app.models import Role, TrustedSource
from app.services import capability as cap
from app.services import mcp_service, policy, security_audit
from app.services.prompts import ROLE_TEMPLATES
from app.secrets_store import redact
from app.utils import utcnow
from tests.helpers import create_team

FAKE = str(Path(__file__).resolve().parent / "fake_mcp_server.py")


# ---------------------------------------------------------------------------
# vocabulary + expert versions
# ---------------------------------------------------------------------------
def test_expert_tool_vocabulary_covers_role_templates():
    template_tools: set[str] = set()
    for tpl in ROLE_TEMPLATES:
        template_tools.update(t for t in tpl["allowed_tools"] if not t.startswith("mcp:"))
    missing = template_tools - set(cap.EXPERT_TOOL_KEY_SET)
    assert missing == set(), f"模板使用但词表缺失的工具：{sorted(missing)}"
    keys = [t["key"] for t in cap.EXPERT_TOOL_KEYS]
    assert len(keys) == len(set(keys))
    for expected in ("write_tests", "inspect_diff", "report_findings", "changelog"):
        assert expected in cap.EXPERT_TOOL_KEY_SET


async def test_expert_versions_snapshot_on_create_patch_duplicate(client):
    team = await create_team(client, "版本快照测试团")
    r = await client.post("/api/experts", json={
        "name": "快照专家", "category": "backend", "team_id": team["id"],
        "system_prompt": "你是后端专家。",
    })
    assert r.status_code == 201, r.text
    rid = r.json()["role_id"]

    r = await client.get(f"/api/experts/role-{rid}/versions")
    assert r.status_code == 200, r.text
    versions = r.json()["versions"]
    assert [v["version"] for v in versions] == [1]
    assert versions[0]["snapshot"]["name"] == "快照专家"
    assert versions[0]["created_at"].endswith("Z")

    r = await client.patch(f"/api/experts/role-{rid}", json={"description": "新职责", "note": "补充职责说明"})
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2

    versions = (await client.get(f"/api/experts/role-{rid}/versions")).json()["versions"]
    assert [v["version"] for v in versions] == [2, 1]
    assert versions[0]["snapshot"]["description"] == "新职责"
    assert versions[0]["note"] == "补充职责说明"
    assert versions[1]["snapshot"]["description"] != "新职责"

    dup = (await client.post(f"/api/experts/role-{rid}/duplicate")).json()
    dup_versions = (await client.get(f"/api/experts/role-{dup['role_id']}/versions")).json()["versions"]
    assert len(dup_versions) == 1 and dup_versions[0]["version"] == 1
    assert "复制自" in dup_versions[0]["note"]


# ---------------------------------------------------------------------------
# pure policy functions
# ---------------------------------------------------------------------------
def test_source_enable_decisions_are_pure_and_fail_closed():
    allowed = ("trusted_builtin", "reviewed")
    for state in allowed:
        d = policy.source_enable_decision(SimpleNamespace(review_state=state))
        assert d["allowed"] is True and d["requires_approval"] is False
    for state in ("pending", "unknown"):
        d = policy.source_enable_decision(SimpleNamespace(review_state=state))
        assert d["allowed"] is False and d["requires_approval"] is True
        assert d["code"] == "approval_required"
    for state in ("disabled", "risk"):
        d = policy.source_enable_decision(SimpleNamespace(review_state=state))
        assert d["allowed"] is False and d["requires_approval"] is False
        assert d["code"] in ("source_disabled", "source_risk")
    # anything unexpected fails closed and needs an explicit approval
    d = policy.source_enable_decision(SimpleNamespace(review_state="weird"))
    assert d["allowed"] is False and d["requires_approval"] is True


def test_approval_matching_requires_exact_action_target_scope_and_not_expired():
    now = utcnow()
    base = dict(state="approved", action="source.enable", target="demo", scope="global", expires_at=None)
    assert policy.approval_matches(SimpleNamespace(**base), "source.enable", "demo", "global", now)
    assert not policy.approval_matches(None, "source.enable", "demo")
    assert not policy.approval_matches(SimpleNamespace(**{**base, "state": "pending"}), "source.enable", "demo")
    assert not policy.approval_matches(SimpleNamespace(**{**base, "action": "tool.run"}), "source.enable", "demo")
    assert not policy.approval_matches(SimpleNamespace(**{**base, "target": "other"}), "source.enable", "demo")
    assert not policy.approval_matches(SimpleNamespace(**{**base, "scope": "project:1"}), "source.enable", "demo", "global")
    assert policy.approval_matches(SimpleNamespace(**{**base, "scope": "project:1"}), "source.enable", "demo", "project:1")
    assert not policy.approval_matches(
        SimpleNamespace(**{**base, "expires_at": now - timedelta(seconds=1)}), "source.enable", "demo", "global", now
    )
    assert policy.approval_matches(
        SimpleNamespace(**{**base, "expires_at": now + timedelta(minutes=5)}), "source.enable", "demo", "global", now
    )


def test_permission_intersection_reports_gaps():
    granted = ["files.read", "files.write", "network"]
    required = ["files.read", "files.delete", "network", "shell"]
    assert policy.permission_gaps(granted, required) == ["files.delete", "shell"]
    assert policy.intersect_permissions(granted, required) == ["files.read", "network"]
    assert policy.permission_gaps(["files.*"], ["files.read", "files.write", "shell"]) == ["shell"]
    assert policy.permission_gaps(["*"], ["anything", "at.all"]) == []
    assert policy.permission_gaps(None, ["x"]) == ["x"]
    assert policy.intersect_permissions(None, ["x"]) == []


# ---------------------------------------------------------------------------
# approvals API + audit log
# ---------------------------------------------------------------------------
async def test_approval_lifecycle_records_audit_events(client):
    # validation is explicit, never silently coerced
    r = await client.post("/api/security/approvals", json={"action": "unknown.action", "target": "x"})
    assert r.status_code == 400
    r = await client.post("/api/security/approvals", json={"action": "source.enable", "target": ""})
    assert r.status_code == 400
    r = await client.post("/api/security/approvals", json={"action": "source.enable", "target": "x", "risk": "extreme"})
    assert r.status_code == 400
    r = await client.post("/api/security/approvals", json={
        "action": "source.enable", "target": "x",
        "expires_at": (utcnow() - timedelta(minutes=1)).isoformat(),
    })
    assert r.status_code == 400

    r = await client.post("/api/security/approvals", json={
        "action": "source.enable", "target": "demo-src", "scope": "global", "risk": "high",
        "requested_permission": "files.read", "reason": "临时启用，使用令牌 sk-approval-secret-123456",
    })
    assert r.status_code == 201, r.text
    ap = r.json()
    assert ap["state"] == "pending"
    assert "sk-approval-secret-123456" not in ap["reason"] and "REDACTED" in ap["reason"]

    # pending grants are listed and never valid yet
    listed = (await client.get("/api/security/approvals", params={"state": "pending"})).json()
    assert any(a["id"] == ap["id"] for a in listed["approvals"])

    r = await client.post(f"/api/security/approvals/{ap['id']}/decide", json={"approved": True, "note": "人工批准"})
    assert r.status_code == 200, r.text
    decided = r.json()
    assert decided["state"] == "approved" and decided["decided_at"] and decided["decided_by"] == "user"

    # a decided approval cannot be decided again
    r = await client.post(f"/api/security/approvals/{ap['id']}/decide", json={"approved": False})
    assert r.status_code == 409

    # rejecting works and stays rejected
    r = await client.post("/api/security/approvals", json={"action": "tool.run", "target": "danger"})
    rej_id = r.json()["id"]
    r = await client.post(f"/api/security/approvals/{rej_id}/decide", json={"approved": False, "note": "不允许"})
    assert r.json()["state"] == "rejected"

    # overview exposes approval counts
    ov = (await client.get("/api/security/overview")).json()
    assert ov["approval_counts"]["approved"] >= 1
    assert ov["approval_counts"]["rejected"] >= 1

    # audit log captured request + decisions
    events = (await client.get("/api/security/events", params={"kind": "approval", "limit": 50})).json()["events"]
    actions = {e["action"] for e in events}
    assert {"approval.request", "approval.approve", "approval.reject"} <= actions
    assert all(e["kind"] == "approval" for e in events)


async def test_mcp_source_binding_enforces_review_policy(client):
    # pending source: enabling a bound server is rejected by the backend
    r = await client.post("/api/security/sources", json={"name": "pending-src", "kind": "mcp"})
    assert r.status_code == 201
    src = r.json()

    r = await client.post("/api/extensions/mcp", json={
        "name": "bound-srv", "label": "Bound", "command": [sys.executable, FAKE, "ok"],
        "source_id": src["id"],
    })
    assert r.status_code == 400, r.text
    assert "尚未完成审核" in r.json()["detail"]

    # binding a non-existent source is rejected
    r = await client.post("/api/extensions/mcp", json={
        "name": "bad-src-srv", "label": "Bad", "command": [sys.executable, FAKE, "ok"], "source_id": 99999,
    })
    assert r.status_code == 400

    # disabled at creation is allowed (registered but not enabled); enabling later is still gated
    r = await client.post("/api/extensions/mcp", json={
        "name": "bound-srv", "label": "Bound", "command": [sys.executable, FAKE, "ok"],
        "source_id": src["id"], "enabled": False,
    })
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    assert r.json()["source_id"] == src["id"]
    r = await client.patch(f"/api/extensions/mcp/{sid}", json={"enabled": True})
    assert r.status_code == 400 and "尚未完成审核" in r.json()["detail"]

    # an approved operation approval unlocks enabling, and the exception is audited
    r = await client.post("/api/security/approvals", json={
        "action": "source.enable", "target": "pending-src", "reason": "人工复核后临时启用",
    })
    ap_id = r.json()["id"]
    await client.post(f"/api/security/approvals/{ap_id}/decide", json={"approved": True})
    r = await client.patch(f"/api/extensions/mcp/{sid}", json={"enabled": True})
    assert r.status_code == 200, r.text
    assert r.json()["enabled"] is True
    events = (await client.get("/api/security/events", params={"query": "pending-src", "limit": 50})).json()["events"]
    assert any(e["action"] == "source.enable" and e["outcome"] == "ok" for e in events)

    # the source state is exposed on the server object
    got = (await client.get(f"/api/extensions/mcp/{sid}")).json()
    assert got["source_state"] == "pending" and got["source_name"] == "pending-src"

    # once checked, the bound server is injected for a role...
    r = await client.post(f"/api/extensions/mcp/{sid}/check")
    assert r.json()["status"] == "connected", r.text
    role = Role(name="绑定角色", title="t", template_key="developer",
                allowed_tools=["read_files", "mcp:bound-srv"])
    role.id = 1
    eng = create_engine(get_settings().sync_database_url())
    try:
        with eng.begin() as conn:
            assert [c["name"] for c in mcp_service.codex_mcp_config(conn, role)] == ["bound-srv"]
        # ...but a risk source is hard-blocked even with an approval
        await client.post(f"/api/security/sources/{src['id']}/approve")
        await client.patch(f"/api/security/sources/{src['id']}", json={"review_state": "risk"})
        with eng.begin() as conn:
            assert mcp_service.codex_mcp_config(conn, role) == []
            assert "来源未审核或已停用" in " ".join(mcp_service.context_for(conn, role)["mcp_servers"])
        # disabling the source also removes it from injection immediately
        await client.post(f"/api/security/sources/{src['id']}/revoke")
        await client.post(f"/api/security/sources/{src['id']}/approve")
        with eng.begin() as conn:
            assert [c["name"] for c in mcp_service.codex_mcp_config(conn, role)] == ["bound-srv"]
        await client.post(f"/api/security/sources/{src['id']}/disable")
        with eng.begin() as conn:
            assert mcp_service.codex_mcp_config(conn, role) == []
    finally:
        eng.dispose()

    # re-enabling the server bound to a disabled source is rejected
    await client.patch(f"/api/extensions/mcp/{sid}", json={"enabled": False})
    r = await client.patch(f"/api/extensions/mcp/{sid}", json={"enabled": True})
    assert r.status_code == 400 and "禁用" in r.json()["detail"]


async def test_quarantine_and_review_state_transitions(client):
    r = await client.post("/api/security/sources", json={"name": "lifecycle-src", "kind": "skill"})
    sid = r.json()["id"]

    # approve pending -> reviewed; duplicate approve is rejected instead of silently repeating
    assert (await client.post(f"/api/security/sources/{sid}/approve")).json()["review_state"] == "reviewed"
    assert (await client.post(f"/api/security/sources/{sid}/approve")).status_code == 400

    # disabled sources cannot be approved until trust is revoked/unlocked
    await client.post(f"/api/security/sources/{sid}/disable")
    r = await client.post(f"/api/security/sources/{sid}/approve")
    assert r.status_code == 400 and "锁定" in r.json()["detail"]

    # quarantine locks the source and records a danger audit event
    await client.post(f"/api/security/sources/{sid}/revoke")
    r = await client.post(f"/api/security/sources/{sid}/quarantine")
    assert r.status_code == 200, r.text
    q = r.json()
    assert q["review_state"] == "disabled" and q["locked"] is True
    events = (await client.get("/api/security/events", params={"query": "lifecycle-src", "limit": 50})).json()["events"]
    assert any(e["action"] == "source.quarantine" and e["severity"] == "danger" for e in events)

    # unknown source state is approvable again after revoke
    await client.post(f"/api/security/sources/{sid}/revoke")
    r = await client.patch(f"/api/security/sources/{sid}", json={"review_state": "unknown"})
    assert r.json()["review_state"] == "unknown"
    assert (await client.post(f"/api/security/sources/{sid}/approve")).json()["review_state"] == "reviewed"


async def test_security_events_filter_page_in_sql_and_export_redacted(client):
    for i in range(5):
        r = await client.post("/api/security/events", json={
            "kind": "permission", "severity": "info", "subject": f"batch-{i}",
            "action": "permission.request", "detail": f"申请权限 {i}，口令 password=hunter2secret{i}",
        })
        assert r.status_code == 201, r.text
        assert "hunter2secret" not in r.json()["detail"]

    # SQL-side query filter (literal match, LIKE wildcards escaped)
    r = await client.get("/api/security/events", params={"query": "batch-3"})
    data = r.json()
    assert [e["subject"] for e in data["events"]] == ["batch-3"]
    assert data["total"] == 1 and data["has_more"] is False

    r = await client.get("/api/security/events", params={"query": "%"})
    assert r.json()["total"] == 0

    # pagination with before_id never overlaps and reports total of the filtered set
    page1 = (await client.get("/api/security/events", params={"query": "batch-", "limit": 2})).json()
    assert len(page1["events"]) == 2 and page1["has_more"] is True
    assert page1["total"] == 5
    assert page1["next_before_id"] == page1["events"][-1]["id"]
    page2 = (await client.get(
        "/api/security/events", params={"query": "batch-", "limit": 2, "before_id": page1["next_before_id"]}
    )).json()
    assert len(page2["events"]) == 2
    assert not ({e["id"] for e in page1["events"]} & {e["id"] for e in page2["events"]})
    assert page2["total"] == 5

    # JSON export is redacted
    r = await client.get("/api/security/events/export", params={"query": "batch-", "format": "json"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    body = r.json()
    assert body["count"] == 5
    assert all("hunter2secret" not in e["detail"] for e in body["events"])
    assert all("REDACTED" in e["detail"] for e in body["events"])

    # CSV export has header, redaction and formula-injection neutralisation
    r = await client.post("/api/security/events", json={
        "kind": "policy", "subject": "=cmd|' /C calc'!A0", "action": "policy.test", "detail": "x",
    })
    assert r.status_code == 201
    r = await client.get("/api/security/events/export", params={"query": "policy.test", "format": "csv"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    text = r.text.lstrip("\ufeff")
    lines = text.splitlines()
    assert lines[0].startswith("id,at,kind,severity,actor,subject,action,detail,scope,outcome,extra")
    assert len(lines) == 2
    assert "'=cmd|" in lines[1]
    assert "policy.test" in lines[1]

    r = await client.get("/api/security/events/export", params={"format": "xml"})
    assert r.status_code == 400


def test_redact_covers_additional_credential_shapes():
    cases = [
        "xoxb-1234567890-abcdefghij",
        "AIza" + "A" * 35,
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnopqrstuvwx",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----",
        "client_secret=supersecretvalue",
        "access_token: abcdef123456",
    ]
    for raw in cases:
        out = redact(raw)
        assert "REDACTED" in out, raw
    assert redact("普通日志，没有凭据") == "普通日志，没有凭据"


# ---------------------------------------------------------------------------
# skill files (read-only, live-probed, path-jailed)
# ---------------------------------------------------------------------------
def _make_skill(tmp_path: Path, key: str = "demo-skill") -> Path:
    d = tmp_path / key
    (d / "references").mkdir(parents=True)
    (d / "SKILL.md").write_text("# Demo Skill\n\n正文内容\n", encoding="utf-8")
    (d / "references" / "guide.md").write_text("guide\n", encoding="utf-8")
    (d / "run.py").write_text("print('hi')\n", encoding="utf-8")
    (d / ".hidden").write_text("secret\n", encoding="utf-8")
    return d


def test_skill_files_are_read_only_and_path_jailed(tmp_path, monkeypatch):
    root = tmp_path / "skills"
    root.mkdir()
    skill_dir = _make_skill(root)
    monkeypatch.setattr(cap, "skill_roots", lambda: [root.resolve()])
    monkeypatch.setitem(cap.LOCAL_SKILL_DIRS, "demo-skill", "demo-skill")

    entry = {"key": "demo-skill", "name": "Demo", "source_ref": "demo-skill", "status": "external",
             "enabled": False, "note": "x"}
    view = cap.skill_view(entry)
    assert view["status"] == "installed" and view["enabled"] is True
    assert view["source_ref"].endswith("demo-skill/SKILL.md")

    data = cap.read_skill_file("demo-skill")
    assert data is not None and data["content"].startswith("# Demo Skill")
    assert data["size"] == len(data["content"].encode("utf-8")) and len(data["sha256"]) == 64

    files = cap.list_skill_files("demo-skill")
    assert files is not None
    paths = [f["path"] for f in files]
    assert "SKILL.md" in paths and "run.py" in paths and "references/guide.md" in paths
    assert ".hidden" not in paths
    kinds = {f["path"]: f["kind"] for f in files}
    assert kinds["SKILL.md"] == "skill_md" and kinds["run.py"] == "script" and kinds["references/guide.md"] == "doc"

    # path traversal and absolute paths are rejected
    for bad in ("../outside.txt", "..\\outside.txt", "/etc/passwd", "references/../../x"):
        with pytest.raises(ValueError):
            cap.read_skill_file("demo-skill", bad)
    with pytest.raises(FileNotFoundError):
        cap.read_skill_file("demo-skill", "missing.md")

    # binary and oversized files are rejected with a clear error
    (skill_dir / "blob.bin").write_bytes(b"\xff\xfe\x00\x01")
    with pytest.raises(ValueError):
        cap.read_skill_file("demo-skill", "blob.bin")
    (skill_dir / "big.txt").write_text("a" * (cap.MAX_SKILL_FILE_BYTES + 1), encoding="utf-8")
    with pytest.raises(ValueError):
        cap.read_skill_file("demo-skill", "big.txt")

    # removing the real SKILL.md makes the skill honestly report "external" again
    (skill_dir / "SKILL.md").unlink()
    assert cap.skill_view(entry)["status"] == "external"
    assert cap.resolve_skill_dir("demo-skill") is None
    assert cap.list_skill_files("demo-skill") is None
    assert cap.read_skill_file("demo-skill") is None


async def test_skill_file_endpoints_are_honest_about_local_state(client):
    r = await client.get("/api/skills")
    assert r.status_code == 200
    caps = r.json()["capabilities"]
    assert caps["read"]["state"] == "available"
    assert caps["read_file"]["state"] == "available"
    assert caps["attachments"]["state"] == "available"
    # 托管技能（安装/导入/更新/写入）由并行实现提供（见 test_platform_ext.py）；
    # 仓库/用户目录技能保持只读，读取接口仍须真实探测本机文件。
    assert caps["install"]["state"] == "available"

    r = await client.get("/api/skills/no-such-skill/file")
    assert r.status_code == 404
    r = await client.get("/api/skills/no-such-skill/attachments")
    assert r.status_code == 404

    # external runtime skill has no local directory -> honest 404 with explanation
    r = await client.get("/api/skills/openai-docs/file")
    assert r.status_code == 404
    assert "未检测到" in r.json()["detail"]

    # if this machine really has the impeccable skill pack, reading it must work
    if cap.resolve_skill_dir("impeccable") is not None:
        r = await client.get("/api/skills/impeccable/file")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["path"] == "SKILL.md" and len(body["content"]) > 0 and len(body["sha256"]) == 64
        r = await client.get("/api/skills/impeccable/attachments")
        assert r.status_code == 200
        assert any(f["path"] == "SKILL.md" and f["kind"] == "skill_md" for f in r.json()["files"])
        r = await client.get("/api/skills/impeccable/file", params={"path": "../../secret.txt"})
        assert r.status_code == 400
        skill = (await client.get("/api/skills/impeccable")).json()["skill"]
        assert skill["status"] == "installed"
    else:
        r = await client.get("/api/skills/impeccable/file")
        assert r.status_code == 404
        skill = (await client.get("/api/skills/impeccable")).json()["skill"]
        assert skill["status"] == "external" and "未找到" in skill["note"]
