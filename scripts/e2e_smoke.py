#!/usr/bin/env python
"""Real end-to-end smoke test: launches the actual uvicorn server on a local port,
connects a real WebSocket client, drives the full Mock flow over HTTP and verifies
the merged deliverables on disk.

Usage:
    python scripts/e2e_smoke.py [--port 8799] [--keep]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import websockets

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"


def free_port(preferred: int) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", preferred))
            return preferred
        except OSError:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]


def log(msg: str) -> None:
    print(f"[e2e] {msg}", flush=True)


async def wait_http(client: httpx.AsyncClient, base: str, timeout: float = 45.0) -> dict:
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            r = await client.get(f"{base}/api/health")
            if r.status_code == 200:
                return r.json()
        except Exception as exc:  # noqa: BLE001
            last_err = exc
        await asyncio.sleep(0.25)
    raise RuntimeError(f"服务未在 {timeout}s 内就绪: {last_err}")


async def wait_all(client: httpx.AsyncClient, base: str, project_id: int, status: str, timeout: float = 90.0) -> list[dict]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        tasks = (await client.get(f"{base}/api/projects/{project_id}/tasks")).json()["tasks"]
        if tasks and all(t["status"] == status for t in tasks):
            return tasks
        await asyncio.sleep(0.1)
    tasks = (await client.get(f"{base}/api/projects/{project_id}/tasks")).json()["tasks"]
    raise AssertionError(f"任务未在 {timeout}s 内全部进入 {status}: {[(t['id'], t['status']) for t in tasks]}")


async def run(port: int, keep: bool) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="quotaforge-e2e-"))
    data_dir = tmp / "data"
    workspace = tmp / "projects"
    data_dir.mkdir(parents=True)
    workspace.mkdir(parents=True)
    env = dict(os.environ)
    env.update({
        "QF_DATA_DIR": str(data_dir),
        "QF_WORKSPACE_DIR": str(workspace),
        "QF_SECRET_BACKEND": "vault",
        "QF_MOCK_STEP_DELAY": "0.02",
        "QF_MAX_PARALLEL": "2",
        # Test-only: isolated temp data dir needs the simulated provider; live tools stay off.
        "QF_ALLOW_MOCK": "1",
        "QF_LIVE_TOOLS": "0",
        "PYTHONPATH": str(BACKEND),
    })
    base = f"http://127.0.0.1:{port}"
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(BACKEND), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    ws_messages: list[dict] = []
    ws_task: asyncio.Task | None = None
    ws_conn = None
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            health = await wait_http(client, base)
            log(f"服务已启动 {base} (version {health['version']}, providers {health['providers']})")

            # real WebSocket connection
            ws_conn = await websockets.connect(f"ws://127.0.0.1:{port}/api/ws")

            async def reader() -> None:
                try:
                    async for raw in ws_conn:
                        ws_messages.append(json.loads(raw))
                except Exception:  # noqa: BLE001
                    pass

            ws_task = asyncio.create_task(reader())
            deadline = time.monotonic() + 5
            while not any(m.get("type") == "hello" for m in ws_messages) and time.monotonic() < deadline:
                await asyncio.sleep(0.05)
            assert any(m.get("type") == "hello" for m in ws_messages), "WebSocket 未收到 hello"
            log("WebSocket 已连接并收到 hello")

            providers = (await client.get(f"{base}/api/providers")).json()["providers"]
            mock = next(p for p in providers if p["kind"] == "mock" and p["name"] == "mock")
            assert mock["is_mock"] is True
            accounts = (await client.get(f"{base}/api/accounts")).json()["accounts"]
            mock_account = next(a for a in accounts if a["provider_id"] == mock["id"])
            r = await client.patch(f"{base}/api/providers/{mock['id']}", json={"config": {"step_delay": 0.04}})
            assert r.status_code == 200

            # P0-05: team creation requires explicit role bindings (provider + account); the
            # team API still chooses the model per template.
            role_keys = ["architect", "art_director", "developer", "qa", "reviewer", "release_engineer"]
            bindings = [{"template_key": key, "provider_id": mock["id"], "account_id": mock_account["id"]}
                        for key in role_keys]
            r = await client.post(f"{base}/api/teams", json={
                "name": "E2E 验收团队", "description": "真实服务验收", "bindings": bindings})
            assert r.status_code == 201, r.text
            team = r.json()
            assert len(team["roles"]) == 6 and all(x["bound"] for x in team["roles"])
            log(f"团队 #{team['id']} 创建完成，6 个内置角色全部绑定（Mock）")

            r = await client.post(f"{base}/api/projects", json={
                "name": "e2e-smoke", "path": str(workspace / "e2e-smoke"), "source": "new",
                "team_id": team["id"], "description": "端到端验收项目"})
            assert r.status_code == 201, r.text
            project = r.json()
            log(f"项目 #{project['id']} 创建完成: {project['path']} (基准分支 {project['base_branch']})")

            r = await client.post(f"{base}/api/projects/{project['id']}/plans", json={
                "requirement": "实现一个待办事项模块 Todo，支持新增、完成与列表查询"})
            assert r.status_code == 201, r.text
            plan = r.json()
            assert plan["status"] == "draft" and len(plan["tasks"]) == 5
            log(f"计划 #{plan['id']} 已生成: {len(plan['tasks'])} 个任务（{plan['planner']}）")
            r = await client.post(f"{base}/api/plans/{plan['id']}/confirm")
            assert r.status_code == 200, r.text

            tasks = await wait_all(client, base, project["id"], "awaiting_approval", timeout=90)
            log(f"全部 {len(tasks)} 个任务经自动测试与审计进入待审批")
            for t in tasks:
                assert t["test_report"]["passed"] is True, t["title"]
                assert t["audit_report"]["verdict"] == "pass", t["title"]

            # verify realtime WS delivered task events during the run
            types = {m.get("type") for m in ws_messages}
            event_types = {m["data"]["event"]["type"] for m in ws_messages if m.get("type") == "task_event"}
            assert "task_event" in types and "task_status" in types, f"WebSocket 未收到任务事件: {types}"
            assert {"session", "tool", "file_changed", "test_result", "usage", "audit"}.issubset(event_types), event_types
            log(f"WebSocket 实时收到 {len(ws_messages)} 条消息，事件类型: {sorted(types)}")

            for t in tasks:
                r = await client.post(f"{base}/api/tasks/{t['id']}/approve", json={"note": "E2E 验收通过"})
                assert r.status_code == 200, r.text
                assert r.json()["status"] == "done"
            log("全部任务审批并合并到基准分支")

            project_path = Path(project["path"])
            for t in tasks:
                for rel in t["deliverables"]:
                    f = project_path / rel
                    assert f.is_file() and f.stat().st_size > 0, f"交付物缺失: {rel}"
            log("交付物已真实写入本地项目: " + ", ".join(sum((t["deliverables"] for t in tasks), [])))
            git_status = subprocess.run(["git", "status", "--porcelain"], cwd=str(project_path),
                                        capture_output=True, text=True, timeout=30).stdout.strip()
            assert git_status == "", f"主工作区不干净: {git_status}"
            git_log = subprocess.run(["git", "log", "--oneline"], cwd=str(project_path),
                                     capture_output=True, text=True, timeout=30).stdout
            assert git_log.count("qf: merge") == 5, git_log
            log(f"Git 历史包含 5 个合并提交，主工作区干净，未配置远程（无推送）")

            usage = (await client.get(f"{base}/api/usage/summary", params={"project_id": project["id"]})).json()
            assert usage["totals"]["credits"] > 0 and usage["totals"]["records"] >= 10
            log(f"用量统计: {usage['totals']['records']} 条记录, 模拟积分 {usage['totals']['credits']}, tokens {usage['totals']['tokens_total']}")

            dash = (await client.get(f"{base}/api/dashboard")).json()
            assert dash["counts"]["tasks_by_status"].get("done", 0) >= 5
            assert dash["usage"]["totals"]["records"] >= 10
            log("Dashboard 汇总与真实状态一致")
    finally:
        if ws_conn is not None:
            try:
                await ws_conn.close()
            except Exception:  # noqa: BLE001
                pass
        if ws_task is not None:
            ws_task.cancel()
        server.terminate()
        try:
            out, _ = server.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
            out, _ = server.communicate()
        if server.returncode not in (0, None) and out:
            print(out[-2000:])
        if keep:
            log(f"保留临时数据目录: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8799)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()
    port = free_port(args.port)
    asyncio.run(run(port, args.keep))
    print("[e2e] PASS ✅ 真实服务端到端冒烟通过")


if __name__ == "__main__":
    main()
