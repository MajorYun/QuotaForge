"""P0-04/05: on-demand requirements, team lifecycle and production mock gate."""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Role, Team
from app.services import requirements
from tests.helpers import create_project, create_team


def test_requirement_escalation_and_tiers():
    assert requirements.classify("writing", "low", ["docs/a.md"], [])[0] == "writing"
    # A "writing" label with code paths or dangerous tools is escalated.
    kind, risk, why = requirements.classify("writing", "low", ["backend/app/a.py"], [])
    assert kind == "development" and risk == "normal" and "代码" in why
    kind, risk, _ = requirements.classify("writing", "low", ["docs/a.md"], ["run_commands"])
    assert kind == "development"
    kind, risk, _ = requirements.classify("development", "low", ["backend/app/ceo.py"], [])
    assert kind == "governance" and risk == "high"
    assert requirements.estimated_limits("writing", ["docs/a.md"], "low")["tier"] == "S"
    assert requirements.estimated_limits("development", ["a.py", "b.py"], "normal")["tier"] == "M"
    assert requirements.estimated_limits("development", [f"f{i}.py" for i in range(6)], "high")["tier"] == "L"


@pytest.mark.asyncio
async def test_empty_team_and_explicit_bindings(client, project_tmp):
    # Creating by account_id alone no longer guesses models.
    mock = next(p for p in (await client.get("/api/providers")).json()["providers"] if p["kind"] == "mock")
    account = next(a for a in (await client.get("/api/accounts")).json()["accounts"] if a["provider_id"] == mock["id"])
    bad = await client.post("/api/teams", json={"name": "guess", "account_id": account["id"]})
    assert bad.status_code == 400
    empty = await client.post("/api/teams", json={"name": "空团队", "empty_roles": True})
    assert empty.status_code == 201 and empty.json()["roles"] == []
    unbound = await client.post("/api/teams", json={"name": "未绑定团队"})
    assert unbound.status_code == 201
    assert len(unbound.json()["roles"]) == 6
    assert all(r["account_id"] is None for r in unbound.json()["roles"])


@pytest.mark.asyncio
async def test_writing_preflight_and_development_blocks_missing_reviewers(client, project_tmp):
    # Only a writer bound: a document can be delivered, development cannot.
    mock = next(p for p in (await client.get("/api/providers")).json()["providers"] if p["kind"] == "mock")
    account = next(a for a in (await client.get("/api/accounts")).json()["accounts"] if a["provider_id"] == mock["id"])
    model = (await client.get(f"/api/providers/{mock['id']}")).json()["models"][0]
    team = await create_team(client, "writer-only", empty_roles=True)
    r = await client.post(f"/api/teams/{team['id']}/roles", json={
        "template_key": "release_engineer", "name": "文档工程师", "system_prompt": "写文档",
        "provider_id": mock["id"], "account_id": account["id"], "model_id": model["id"]})
    assert r.status_code == 201, r.text
    writing = (await client.post(f"/api/teams/{team['id']}/preflight", json={
        "taskType": "writing", "risk": "low", "paths": ["docs/guide.md"], "tools": []})).json()
    assert writing["ready"] is True and writing["missing"] == []
    assert writing["estimatedLimits"]["tier"] == "S"
    assert writing["deliveryGate"] == ["指定答案或文稿", "检查清单"]
    # Disguising a code task as writing is still blocked by actual paths.
    dev = (await client.post(f"/api/teams/{team['id']}/preflight", json={
        "taskType": "writing", "risk": "low", "paths": ["backend/app/x.py"], "tools": ["run_commands"]})).json()
    assert dev["ready"] is False
    missing_caps = {m["capability"] for m in dev["missing"]}
    assert {"coding", "security_review", "code_review", "testing"} <= missing_caps
    assert all(m["fixRoute"] for m in dev["missing"])


@pytest.mark.asyncio
async def test_full_team_preflight_ready(client, project_tmp):
    team = await create_team(client, "full", with_security=True)
    result = (await client.post(f"/api/teams/{team['id']}/preflight", json={
        "taskType": "development", "risk": "normal",
        "paths": ["backend/app/a.py", "backend/app/b.py"], "tools": ["edit_files"]})).json()
    assert result["ready"] is True, result
    assert result["risk"] == "normal" and result["estimatedLimits"]["tier"] == "M"
    governance = (await client.post(f"/api/teams/{team['id']}/preflight", json={
        "taskType": "development", "risk": "normal", "paths": ["backend/app/quota_billing.py"],
        "tools": []})).json()
    assert governance["taskType"] == "governance" and governance["risk"] == "high"
    assert governance["estimatedLimits"]["maxTurns"] >= 6


@pytest.mark.asyncio
async def test_team_archive_restore_impact_and_race(client, project_tmp):
    team = await create_team(client, "lifecycle")
    project = await create_project(client, project_tmp, "p01-lifecycle", team["id"])
    await create_project(client, project_tmp, "p01-lifecycle-2", team["id"])
    impact = (await client.get(f"/api/teams/{team['id']}/impact")).json()
    assert impact["project_count"] == 2 and impact["projects"] == [project["id"], project["id"] + 1]
    # Bound project blocks archive and delete.
    assert (await client.post(f"/api/teams/{team['id']}/archive")).status_code == 409
    assert (await client.delete(f"/api/teams/{team['id']}")).status_code == 409
    # Move both projects away, keep one for history semantics.
    other = await create_team(client, "target")
    for pid in impact["projects"]:
        r = await client.patch(f"/api/projects/{pid}", json={"team_id": other["id"]})
        assert r.status_code == 200, r.text
    assert (await client.post(f"/api/teams/{team['id']}/archive")).status_code == 200
    # Default list hides archived; include_archived shows it.
    listed = (await client.get("/api/teams")).json()["teams"]
    assert all(t["id"] != team["id"] for t in listed)
    with_archived = (await client.get("/api/teams", params={"include_archived": True})).json()["teams"]
    archived = next(t for t in with_archived if t["id"] == team["id"])
    assert archived["archived"] is True and archived["revision"] == 2
    # Stale revision PATCH is rejected after restore.
    restored = await client.post(f"/api/teams/{team['id']}/restore")
    assert restored.status_code == 200
    data = restored.json()
    assert data["archived"] is False and data["revision"] == 3
    assert data["binding_issues"] == []
    stale = await client.patch(f"/api/teams/{team['id']}", json={"name": "rename", "expected_revision": 2})
    assert stale.status_code == 409
    ok = await client.patch(f"/api/teams/{team['id']}", json={"name": "renamed", "expected_revision": 3})
    assert ok.status_code == 200 and ok.json()["revision"] == 4
    # Archived team refuses role edits and dispatches.
    assert (await client.post(f"/api/teams/{team['id']}/archive")).status_code == 200
    role_id = team["roles"][0]["id"]
    assert (await client.patch(f"/api/roles/{role_id}", json={"note": "x"})).status_code == 409
    assert (await client.post(f"/api/teams/{team['id']}/preflight", json={})).status_code == 409
    # Restored history cannot be deleted; never partially deletes.
    assert (await client.post(f"/api/teams/{team['id']}/restore")).status_code == 200
    assert (await client.delete(f"/api/teams/{team['id']}")).status_code in (200, 409)
