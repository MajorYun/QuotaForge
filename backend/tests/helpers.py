"""Shared helpers for API-level tests."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Iterable

import pytest

TERMINAL_OR_WAITING = ("awaiting_approval", "done", "failed", "cancelled")


async def get_mock(client):
    providers = (await client.get("/api/providers")).json()["providers"]
    mock = next(p for p in providers if p["kind"] == "mock" and p["name"] == "mock")
    accounts = (await client.get("/api/accounts")).json()["accounts"]
    account = next(a for a in accounts if a["provider_id"] == mock["id"])
    return mock, account


async def set_scenario(client, account_id: int, scenario: str, provider_id: int | None = None,
                       step_delay: float | None = None) -> None:
    r = await client.patch(f"/api/accounts/{account_id}", json={"config": {"scenario": scenario}})
    assert r.status_code == 200, r.text
    if provider_id is not None:
        payload: dict = {"config": {"scenario": scenario}}
        if step_delay is not None:
            payload["config"]["step_delay"] = step_delay
        r = await client.patch(f"/api/providers/{provider_id}", json=payload)
        assert r.status_code == 200, r.text


async def create_team(client, name: str = "测试团队", scenario: str = "normal",
                      with_security: bool = False, empty_roles: bool = False) -> dict:
    mock, account = await get_mock(client)
    await set_scenario(client, account["id"], scenario, mock["id"])
    provider = (await client.get(f"/api/providers/{mock['id']}")).json()
    keys = ["architect", "art_director", "developer", "qa", "reviewer", "release_engineer"]
    if with_security:
        keys.append("security_engineer")
    # Provider/account are explicit; the model is still picked per template by the team API.
    bindings = [{"template_key": key, "provider_id": mock["id"], "account_id": account["id"]}
                for key in keys] if not empty_roles else []
    r = await client.post("/api/teams", json={
        "name": name, "description": "自动化测试团队", "bindings": bindings,
        "empty_roles": empty_roles,
    })
    assert r.status_code == 201, r.text
    return r.json()


async def create_project(client, tmp_path: Path, name: str, team_id: int, source: str = "new") -> dict:
    path = tmp_path / name
    r = await client.post("/api/projects", json={
        "name": name, "path": str(path), "source": source, "team_id": team_id,
        "description": "自动化测试项目",
    })
    assert r.status_code == 201, r.text
    return r.json()


async def generate_plan(client, project_id: int, requirement: str = "实现一个待办事项模块") -> dict:
    r = await client.post(f"/api/projects/{project_id}/plans", json={"requirement": requirement})
    assert r.status_code == 201, r.text
    return r.json()


async def confirm_plan(client, plan_id: int) -> dict:
    r = await client.post(f"/api/plans/{plan_id}/confirm")
    assert r.status_code == 200, r.text
    return r.json()


async def get_tasks(client, project_id: int) -> list[dict]:
    r = await client.get(f"/api/projects/{project_id}/tasks")
    assert r.status_code == 200, r.text
    return r.json()["tasks"]


async def wait_until(predicate, timeout: float = 45.0, interval: float = 0.04, desc: str = "condition"):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = await predicate()
        if last:
            return last
        await asyncio.sleep(interval)
    raise AssertionError(f"等待超时：{desc}")


async def wait_task_status(client, task_id: int, statuses: Iterable[str], timeout: float = 45.0) -> dict:
    wanted = set(statuses)

    async def check():
        r = await client.get(f"/api/tasks/{task_id}")
        assert r.status_code == 200, r.text
        data = r.json()
        return data if data["status"] in wanted else None

    return await wait_until(check, timeout=timeout, desc=f"任务 #{task_id} 进入 {sorted(wanted)}")


async def wait_all_tasks(client, project_id: int, statuses: Iterable[str] = ("awaiting_approval",),
                         timeout: float = 60.0) -> list[dict]:
    wanted = set(statuses)

    async def check():
        tasks = await get_tasks(client, project_id)
        if tasks and all(t["status"] in wanted for t in tasks):
            return tasks
        return None

    return await wait_until(check, timeout=timeout, desc=f"项目 #{project_id} 全部任务进入 {sorted(wanted)}")
