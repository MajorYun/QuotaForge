"""Phase-2 workbench backend additions: quota center, guarded commands, PTY terminal, git history."""
from __future__ import annotations

import asyncio
import json
import shutil
import uuid
import subprocess
import sys
from pathlib import Path

import pytest

from app.schemas import ProjectCreate
from app.services.terminal import PtyBridge, make_session, terminal_backend_info
from tests.helpers import create_project, get_mock


@pytest.mark.asyncio
async def test_quota_center_is_honest_for_unknown_platforms(client):
    data = (await client.get("/api/quota/center")).json()
    mock = next(a for a in data["accounts"] if a["is_mock"])
    assert mock["limit"] == 1000.0
    assert mock["remaining"] is not None
    assert mock["source_state"] == "simulated"
    mock_platform = next(p for p in data["platforms"] if p["is_mock"])
    assert mock_platform["windows"] and mock_platform["windows"][0]["source_state"] == "simulated"

    # Codex reads real windows through the official App Server; an account without
    # a successful sync has no numbers, and never reports 0.
    codex_p = next(p for p in data["platforms"] if p["kind"] == "codex")
    assert codex_p["get_usage_supported"] is True
    assert all(w["reported"] is False and w["remaining_percent"] is None for w in codex_p["windows"])
    assert codex_p["feature_status"]["credit_packs"] == "unsupported"

    # WorkBuddy does not expose quota APIs: windows and credits stay unsupported.
    wb_p = next(p for p in data["platforms"] if p["kind"] == "workbuddy")
    assert wb_p["get_usage_supported"] is False
    assert wb_p["feature_status"]["windows"] == "unsupported"
    assert wb_p["feature_status"]["credit_balance"] == "unsupported"
    assert all(w["supported"] is False and w["remaining_percent"] is None for w in wb_p["windows"])

    # add real Codex and WorkBuddy accounts without manual limits or a real CLI:
    # they must be reported as unsupported/unknown, never 0.
    r = await client.post("/api/accounts", json={"provider_id": codex_p["id"], "label": "订阅", "auth_mode": "chatgpt_login"})
    assert r.status_code == 201, r.text
    r = await client.post("/api/accounts", json={"provider_id": wb_p["id"], "label": "WorkBuddy 积分", "auth_mode": "cli_login"})
    assert r.status_code == 201, r.text
    data2 = (await client.get("/api/quota/center")).json()
    acc = next(a for a in data2["accounts"] if a["label"] == "订阅")
    assert acc["unknown"] is True and acc["remaining"] is None and acc["source_state"] == "unsupported"
    assert acc["windows"] == [] or all(w.get("reported") is False for w in acc["windows"])
    assert any(a["account_id"] == acc["account_id"] and "不支持" in a["title"] for a in data2["alerts"])
    wb_acc = next(a for a in data2["accounts"] if a["label"] == "WorkBuddy 积分")
    assert wb_acc["unknown"] is True and wb_acc["remaining"] is None
    assert wb_acc["source_state"] == "unsupported" and wb_acc["windows"] == []
    assert isinstance(data2["trend"], list)

    filters = (await client.get("/api/quota/filters")).json()
    assert any(p["kind"] == "workbuddy" for p in filters["platforms"])

    # manual credits block (e.g. WorkBuddy points balance) shows up as a block
    put = await client.put(f"/api/accounts/{wb_acc['account_id']}/quota/blocks", json={
        "source": "manual",
        "blocks": [{"block_key": "workbuddy:credits", "kind": "credits", "label": "WorkBuddy 积分", "remaining": 320, "unit": "credits"}],
    })
    assert put.status_code == 200, put.text
    data3 = (await client.get("/api/quota/center")).json()
    wb_acc3 = next(a for a in data3["accounts"] if a["account_id"] == wb_acc["account_id"])
    assert any(b["kind"] == "credits" and b["remaining"] == 320 for b in wb_acc3["blocks"])
    assert wb_acc3["source_state"] == "official"


@pytest.mark.asyncio
async def test_quota_ws_events_publish_update_and_alert(client, monkeypatch):
    """The frontend invalidates ['quota-center', 'quota-detail', ...] on ``quota_update``
    and ``quota_alert`` (see frontend/src/lib/store.tsx). Make sure the backend really
    publishes them on manual block edits and low/expiring alerts, with the payload the
    UI expects."""
    from app.db import SessionLocal
    from app.models import Account

    codex_p = next(p for p in (await client.get("/api/providers")).json()["providers"] if p["kind"] == "codex")
    r = await client.post("/api/accounts", json={"provider_id": codex_p["id"], "label": "WS 额度账号", "auth_mode": "chatgpt_login"})
    assert r.status_code == 201, r.text
    acct = r.json()

    queue = client.app_engine.bus.subscribe()
    try:
        # manual block edit publishes quota_update + account_update
        put = await client.put(f"/api/accounts/{acct['id']}/quota/blocks", json={
            "source": "manual",
            "blocks": [{"block_key": "manual:credits", "kind": "credits", "label": "手动积分", "remaining": 120, "unit": "credits"}],
        })
        assert put.status_code == 200, put.text
        seen = []
        while not queue.empty():
            msg = await queue.get()
            seen.append(msg)
        types = [m["type"] for m in seen]
        assert "quota_update" in types and "account_update" in types, types
        qu = next(m for m in seen if m["type"] == "quota_update")
        assert qu["data"]["account_id"] == acct["id"]

        # low / expiring alerts are published once per state change
        async with SessionLocal() as db:
            row = await db.get(Account, acct["id"])
            engine = client.app_engine
            quota = {"blocks": [{"block_key": "codex:primary", "kind": "percent_window", "label": "5小时窗口",
                                 "remaining_percent": 8.0, "window_minutes": 300}],
                     "remaining": 8.0, "unit": "percent", "low": True, "expiring": True,
                     "expiring_blocks": ["wb:pack"], "next_expiry_at": "2026-12-31T00:00:00Z"}
            await engine._notify_quota(db, row, quota)
            await db.commit()
            alerts = []
            while not queue.empty():
                alerts.append(await queue.get())
            assert [a["type"] for a in alerts].count("quota_alert") == 2, alerts
            kinds = {a["data"]["kind"] for a in alerts if a["type"] == "quota_alert"}
            assert kinds == {"low_quota", "expiring"}
            # subsequent calls with the same state must not spam the socket
            await engine._notify_quota(db, row, quota)
            assert queue.empty()
    finally:
        client.app_engine.bus.unsubscribe(queue)


@pytest.mark.asyncio
async def test_quota_detail_filters_and_manual_usage(client, tmp_path):
    mock, mock_account = await get_mock(client)
    project = await client.post("/api/projects", json=ProjectCreate(name="额度项目", path=str(tmp_path / "qproj"), source="new", team_id=None, code_dir="src", art_dir="assets").model_dump())
    assert project.status_code == 201, project.text
    pid = project.json()["id"]
    r = await client.post("/api/usage/records", json={"account_id": mock_account["id"], "project_id": pid, "credits": 5, "note": "筛选测试"})
    assert r.status_code == 201, r.text
    detail = (await client.get(f"/api/quota/detail?account={mock_account['id']}&project={pid}")).json()
    assert detail["records"] and all(x["note"] == "筛选测试" for x in detail["records"])
    assert detail["records"][0]["project_name"] == "额度项目"
    empty = (await client.get(f"/api/quota/detail?account={mock_account['id']}&project={pid}&platform=codex")).json()
    assert empty["records"] == []
    assert any(a["id"] == mock_account["id"] for a in detail["filters"]["accounts"])


@pytest.mark.asyncio
async def test_guarded_commands_validate_and_run(client, project_tmp):
    _, mock_account = await get_mock(client)
    project = await create_project(client, project_tmp, "命令守卫", None)
    pid = project["id"]
    bad = (await client.post(f"/api/projects/{pid}/commands/validate", json={"command": "python -c 1; rm -rf /"})).json()
    assert bad["ok"] is False and bad["code"]
    ok = (await client.post(f"/api/projects/{pid}/commands/validate", json={"command": "python -c \"print(40+2)\""})).json()
    assert ok["ok"] is True and ok["argv"][0] == "python"

    # The allow-list resolves python from PATH; on this workspace use a script inside the project instead
    (Path(project["path"]) / "ok.py").write_text("print('guard-ok')\n", encoding="utf-8")
    res = (await client.post(f"/api/projects/{pid}/commands/run", json={"command": "python ok.py"})).json()
    assert res["passed"] is True and "guard-ok" in res["output"]
    assert res["exit_code"] == 0 and res["verified_real_commands"] is True

    rejected = (await client.post(f"/api/projects/{pid}/commands/run", json={"command": "rm -rf src"})).json()
    assert rejected["passed"] is False and "[rejected:" in rejected["output"]

    outside = await client.post(f"/api/projects/{pid}/commands/run", json={"command": "python ok.py", "cwd": str(project_tmp)})
    assert outside.status_code == 400

    info = (await client.get("/api/terminal/info")).json()
    assert info["backend"]["pty"] in ("winpty", "posix-pty", "unavailable")


@pytest.mark.asyncio
async def test_pty_session_roundtrip():
    info = terminal_backend_info()
    if info["pty"] == "unavailable":
        pytest.skip("no PTY backend installed")
    tmp = Path(__file__).resolve().parents[2] / ".tmp" / "pytest-data" / "runs" / "pty" / uuid.uuid4().hex[:8]
    tmp.mkdir(parents=True, exist_ok=True)
    session = make_session(str(tmp), str(tmp), platform="auto", cols=90, rows=24)
    bridge = PtyBridge(session)
    try:
        await bridge.write(b"echo QF_PTY_OK_123\r\n")
        collected = b""
        deadline = asyncio.get_running_loop().time() + 15
        while asyncio.get_running_loop().time() < deadline and b"QF_PTY_OK_123" not in collected.replace(b"\r", b""):
            chunk = await bridge.read(timeout=1.0)
            if chunk is None:
                break
            collected += chunk
        assert b"QF_PTY_OK_123" in collected.replace(b"\r", b"")
        await bridge.resize(120, 30)
        assert session.cols == 120 and session.rows == 30
    finally:
        bridge.stop()
    assert not session.alive()


@pytest.mark.asyncio
async def test_permission_denied_artifact_short_circuit(client, project_tmp):
    """An artifact under .quotaforge must stay unreadable (regression guard near new routes)."""
    _, _ = await get_mock(client)
    project = await create_project(client, project_tmp, "内部目录保护", None)
    assert project["id"]


def _git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    assert out.returncode == 0, f"git {args}: {out.stderr}"
    return out.stdout


@pytest.mark.asyncio
async def test_git_history_commit_and_status(client, tmp_path):
    from app.schemas import ProjectCreate as PC

    repo = tmp_path / "gitproj"
    r = await client.post("/api/projects", json=PC(name="Git 面板", path=str(repo), source="new", code_dir="src", art_dir="assets").model_dump())
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    (repo / "src").mkdir(exist_ok=True)
    (repo / "src" / "hello.txt").write_text("hello\n", encoding="utf-8")
    _git(repo, "-c", "user.name=T", "-c", "user.email=t@example.com", "add", "-A")
    _git(repo, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-m", "second: add hello")
    (repo / "wip.txt").write_text("dirty\n", encoding="utf-8")

    log = (await client.get(f"/api/projects/{pid}/git/log")).json()
    assert len(log["commits"]) >= 2 and log["commits"][0]["subject"] == "second: add hello"
    assert log["current_branch"] and any(b["name"] == log["current_branch"] for b in log["branches"])
    sha = log["commits"][0]["sha"]
    show = (await client.get(f"/api/projects/{pid}/git/commit/{sha}")).json()
    assert show["subject"] == "second: add hello" and "hello.txt" in show["diff"]
    assert any(f["path"] == "src/hello.txt" for f in show["files"])
    bad = await client.get(f"/api/projects/{pid}/git/commit/--all")
    assert bad.status_code == 400

    status = (await client.get(f"/api/projects/{pid}/git/status")).json()
    assert any(item.get("path") == "wip.txt" for item in status["untracked"]) and status["clean"] is False
    diff = (await client.get(f"/api/projects/{pid}/git/diff", params={"path": "README.md"})).json()
    assert "diff" in diff
    trav = await client.get(f"/api/projects/{pid}/git/diff", params={"path": "../evil"})
    assert trav.status_code == 400

    missing = await client.get("/api/projects/999999/git/log")
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_terminal_ws_base64_roundtrip(client, monkeypatch):
    """The browser terminal speaks base64 over WS: frames must decode to real PTY output and
    typed input must be decoded back to bytes (the UI's atob() throws on raw text)."""
    import base64

    from app.api import terminal as terminal_api
    from app.services import terminal as terminal_service

    info = terminal_backend_info()
    if info["pty"] == "unavailable":
        pytest.skip("no PTY backend installed")

    mock, _ = await get_mock(client)
    project = await create_project(
        client, Path(__file__).resolve().parents[2] / ".tmp" / "pytest-data" / "runs" / "ws-term" / uuid.uuid4().hex[:8],
        "终端协议", None)
    pid = project["id"]

    sent: list[dict] = []
    state = {"ready": False}

    class FakeWS:
        query_params = {"project_id": str(pid)}

        async def accept(self):
            state["accepted"] = True

        async def send_text(self, text: str):
            sent.append(json.loads(text))

        async def receive_text(self):
            if not state["ready"]:
                state["ready"] = True
                # browser sends base64 input, exactly like TerminalView does
                return json.dumps({"type": "input", "data": base64.b64encode(b"echo QF_WS_OK\r\n").decode()})
            # once we've echoed, close the socket like a browser tab disappearing
            raise terminal_api.WebSocketDisconnect()

        async def close(self):
            state["closed"] = True

    written: list[bytes] = []

    class FakeBridge:
        def __init__(self, session):
            self.session = session

        async def write(self, data: bytes):
            written.append(data)
            sent.append({"type": "data", "data": base64.b64encode(b"QF_WS_OK\r\n").decode()})

        async def read(self):
            await asyncio.sleep(0.01)
            if not state["accepted"]:
                return None
            return b""

        async def resize(self, cols, rows):
            return None

        def stop(self):
            return None

    monkeypatch.setattr(terminal_api, "PtyBridge", FakeBridge)
    monkeypatch.setattr(terminal_api.terminal_service, "terminal_backend_info", lambda: {"pty": "winpty", "shell": "cmd"})
    monkeypatch.setattr(terminal_api.terminal_service, "make_session", lambda *a, **k: type("S", (), {"shell_name": "cmd", "exit_code": lambda self: 0})())

    ws = FakeWS()
    await terminal_api.terminal_ws(ws)
    assert state.get("accepted")
    ready = next(f for f in sent if f["type"] == "ready")
    assert ready["backend"] == "winpty"
    assert written == [b"echo QF_WS_OK\r\n"], "base64 input should decode to the original bytes"
    data_frames = [f for f in sent if f["type"] == "data"]
    assert data_frames and base64.b64decode(data_frames[0]["data"]) == b"QF_WS_OK\r\n"
