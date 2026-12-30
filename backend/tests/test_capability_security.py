"""Capability centre (experts / skills / devtools) and security centre tests.

These assert honest capability reporting: categories without a template are
flagged, unimplemented skill operations stay ``unavailable``, a source is never
automatically ``trusted`` and scans are not advertised as "safe".
"""
from __future__ import annotations

import pytest

from tests.helpers import get_tasks, wait_until  # noqa: F401


async def test_expert_categories_report_template_honesty(client):
    r = await client.get("/api/experts/categories")
    assert r.status_code == 200, r.text
    data = r.json()
    cats = {c["key"]: c for c in data["categories"]}
    # 12 product domains are always present
    assert len(cats) == 12
    # categories with real templates
    assert cats["architecture"]["has_template"] is True
    assert cats["frontend"]["has_template"] is True
    assert cats["security"]["has_template"] is True
    # categories without a dedicated template say so instead of inventing one
    assert cats["database"]["has_template"] is False
    assert "暂无数据库专用角色模板" in cats["database"]["note"]
    assert cats["research"]["has_template"] is False
    # tools are the real allowed_tools vocabulary
    tool_keys = [t["key"] for t in data["tools"]]
    assert "read_files" in tool_keys and "run_tests" in tool_keys


async def test_experts_list_covers_templates_and_custom_roles(client):
    r = await client.get("/api/experts")
    assert r.status_code == 200, r.text
    data = r.json()
    templates = [e for e in data["experts"] if e["source"] == "builtin_template"]
    assert len(templates) == 6
    assert data["templates"] == 6
    # filter by category keeps only experts mapped to that domain
    r = await client.get("/api/experts", params={"category": "qa"})
    names = [e["name"] for e in r.json()["experts"]]
    assert any("测试" in n or "QA" in n for n in names)
    # roles belong to teams; with none created there are no custom experts yet
    assert data["custom"] == 0


async def test_expert_create_duplicate_favorite_and_delete_requires_team(client):
    # no team yet: creating a custom expert must explain the prerequisite
    r = await client.post("/api/experts", json={"name": "独立专家", "category": "product"})
    assert r.status_code == 400
    assert "团队" in r.json()["detail"]

    # create a team through the real API (mock account is seeded)
    from tests.helpers import create_team

    team = await create_team(client, "能力中心测试团")
    team_id = team["id"]

    r = await client.post("/api/experts", json={
        "name": "数据库专家", "title": "Database Expert", "category": "database",
        "description": "数据建模与迁移", "system_prompt": "你是数据库专家。", "team_id": team_id,
        "allowed_tools": ["read_files"], "reasoning_level": "high",
    })
    assert r.status_code == 201, r.text
    expert = r.json()
    assert expert["name"] == "数据库专家"
    assert expert["categories"] == ["database"] or "database" in expert["categories"]
    assert expert["source"] == "role"

    rid = expert["role_id"]
    # favorite toggle is persisted
    r = await client.post(f"/api/roles/{rid}/favorite", json={"favorite": True})
    assert r.status_code == 200 and r.json()["favorite"] is True
    fav = (await client.get("/api/experts", params={"favorite": True})).json()["experts"]
    assert any(e.get("role_id") == rid for e in fav)

    # edit bumps the version
    r = await client.patch(f"/api/experts/role-{rid}", json={"description": "更新后的职责说明"})
    assert r.status_code == 200, r.text
    assert r.json()["description"] == "更新后的职责说明"
    assert r.json()["version"] >= 2

    # duplicate creates a new custom role
    r = await client.post(f"/api/experts/role-{rid}/duplicate")
    assert r.status_code == 201, r.text
    dup = r.json()
    assert dup["role_id"] != rid and "副本" in dup["name"]

    # built-in template cannot be edited or deleted directly
    r = await client.patch("/api/experts/architect", json={"name": "x"})
    assert r.status_code == 400
    r = await client.delete("/api/experts/architect")
    assert r.status_code == 400

    # custom expert can be deleted
    r = await client.delete(f"/api/experts/role-{dup['role_id']}")
    assert r.status_code == 200 and r.json()["deleted"] is True


async def test_skills_registry_is_read_only_and_honest(client):
    r = await client.get("/api/skills")
    assert r.status_code == 200, r.text
    data = r.json()
    assert len(data["categories"]) == 7
    caps = data["capabilities"]
    for key in ("read", "read_file", "attachments", "enable_scope"):
        assert caps[key]["state"] == "available", key
    # 托管技能能力由并行实现提供（见 test_platform_ext.py）；内置技能本身保持只读
    assert caps["install"]["state"] == "available"
    # registered skills state their real source state
    for skill in data["skills"]:
        assert skill["status"] in ("installed", "external", "managed")
        assert skill["source_ref"]

    r = await client.get("/api/skills/does-not-exist")
    assert r.status_code == 404


async def test_devtools_matrix_is_explicit_about_readonly_and_unavailable(client):
    r = await client.get("/api/devtools")
    assert r.status_code == 200, r.text
    tools = {t["key"]: t for t in r.json()["tools"]}
    # Git 写操作（stage/commit/push/PR）已由受守卫接口提供 → guarded
    assert tools["git"]["state"] == "guarded"
    # Python pdb 调试桥已实现 → available
    assert tools["debug"]["state"] == "available"
    assert tools["terminal"]["state"] == "available"
    assert tools["tests"]["state"] == "available"
    assert tools["file_tree"]["state"] == "available"


async def test_security_overview_and_source_lifecycle(client):
    r = await client.get("/api/security/overview")
    assert r.status_code == 200, r.text
    ov = r.json()
    assert set(ov["state_counts"]) == {"trusted_builtin", "reviewed", "pending", "disabled", "risk", "unknown"}
    assert "不以下载量" in ov["honesty"]["trust_basis"]
    assert "签名" in ov["honesty"]["signature"]

    # new source starts as pending and is NOT trusted yet
    r = await client.post("/api/security/sources", json={
        "name": "demo-extension", "kind": "skill", "url": "https://example.invalid/repo",
        "publisher": "someone", "version": "0.1.0", "permissions": ["files.read", "network"],
        "dependencies": ["requests"],
    })
    assert r.status_code == 201, r.text
    src = r.json()
    assert src["review_state"] == "pending"
    assert src["signature_state"] == "unknown"
    assert src["scan_state"] == "not_run"

    # duplicate name rejected
    r = await client.post("/api/security/sources", json={"name": "demo-extension"})
    assert r.status_code == 409

    # approve -> reviewed, audit event recorded
    r = await client.post(f"/api/security/sources/{src['id']}/approve")
    assert r.status_code == 200 and r.json()["review_state"] == "reviewed"

    # lock / pin version
    r = await client.patch(f"/api/security/sources/{src['id']}", json={"locked": True, "pinned_version": "0.1.0"})
    assert r.status_code == 200 and r.json()["locked"] is True and r.json()["pinned_version"] == "0.1.0"

    # emergency disable
    r = await client.post(f"/api/security/sources/{src['id']}/disable")
    assert r.status_code == 200 and r.json()["review_state"] == "disabled"

    # revoke trust back to unknown
    r = await client.post(f"/api/security/sources/{src['id']}/revoke")
    assert r.status_code == 200 and r.json()["review_state"] == "unknown"

    # invalid review state is rejected, not silently coerced
    r = await client.patch(f"/api/security/sources/{src['id']}", json={"review_state": "totally-safe"})
    assert r.status_code == 400


async def test_security_audit_log_redacts_secrets_and_filters(client):
    # secrets must never be echoed into the audit log
    r = await client.post("/api/security/events", json={
        "kind": "permission", "severity": "info", "actor": "user", "subject": "github-mcp",
        "action": "permission.request", "detail": "使用令牌 sk-test-ABCDEF1234567890 连接 GitHub",
        "scope": "project:1", "outcome": "ok",
    })
    assert r.status_code == 201, r.text
    ev = r.json()
    assert "sk-test-ABCDEF1234567890" not in ev["detail"]
    assert "REDACTED" in ev["detail"]

    # filtering works
    r = await client.get("/api/security/events", params={"kind": "permission", "query": "github-mcp"})
    assert r.status_code == 200
    events = r.json()["events"]
    assert any(e["subject"] == "github-mcp" for e in events)
    assert all(e["kind"] == "permission" for e in events)
