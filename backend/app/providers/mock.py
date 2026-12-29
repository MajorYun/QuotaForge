"""Mock provider: deterministic offline simulation for development, tests and demos.

Every model, usage number and event produced here is simulated and clearly
labelled as such (``source="simulated"`` / ``is_estimated=True``). It never
touches real platform limits. Scenarios let users and tests exercise failure
paths (test failure, audit rejection, quota exhaustion, auth expiry, crash).
"""
from __future__ import annotations

import asyncio
import json
import math
from html import escape
from pathlib import Path
from typing import Any, AsyncIterator

from ..config import get_settings
from ..utils import new_id
from .base import (
    CAP_AVAILABLE,
    Capability,
    ConnectionResult,
    ModelInfo,
    ProviderAdapter,
    ProviderError,
    ProviderEvent,
    TaskRequest,
)

MOCK_MODELS: list[ModelInfo] = [
    ModelInfo("mock-architect-pro", "Mock 架构师 Pro（模拟）", 200000, ["medium", "high"], True,
              ["planning", "architecture", "review", "chat"], source="builtin"),
    ModelInfo("mock-dev-fast", "Mock 开发 Fast（模拟）", 128000, ["low", "medium"], True,
              ["code", "tools", "chat"], source="builtin"),
    ModelInfo("mock-art-director", "Mock 美术总监（模拟）", 64000, ["low", "medium"], False,
              ["design", "image", "chat"], source="builtin"),
    ModelInfo("mock-qa", "Mock 测试工程师（模拟）", 128000, ["low", "medium"], True,
              ["code", "testing", "chat"], source="builtin"),
    ModelInfo("mock-reviewer-pro", "Mock 审计员 Pro（模拟）", 200000, ["medium", "high"], True,
              ["review", "audit", "chat"], source="builtin"),
    ModelInfo("mock-release", "Mock 文档与发布（模拟）", 64000, ["low"], False,
              ["docs", "chat"], source="builtin"),
]

TEMPLATE_DEFAULT_MODEL = {
    "architect": ["architecture", "planning"],
    "art_director": ["design", "image"],
    "developer": ["code"],
    "qa": ["testing"],
    "reviewer": ["review", "audit"],
    "release_engineer": ["docs"],
    "custom": ["chat"],
}

_CREDITS_BY_TEMPLATE = {
    "architect": 1.5,
    "art_director": 2.0,
    "developer": 3.0,
    "qa": 1.2,
    "reviewer": 0.8,
    "release_engineer": 0.6,
    "custom": 1.0,
}

_CANCELLED_SESSIONS: set[str] = set()

_SCENARIOS = {
    "normal",
    "slow",
    "test_fail_once",
    "audit_fail_once",
    "quota_exhausted",
    "auth_expired",
    "crash_once",
}


class MockAdapter(ProviderAdapter):
    kind = "mock"
    display_name = "Mock（模拟平台）"

    async def get_capabilities(self) -> dict[str, str]:
        return {c: CAP_AVAILABLE for c in (
            "discover_models", "check_connection", "start_task", "stream_events",
            "resume_task", "cancel_task", "get_usage", "get_capabilities",
        )}

    def _scenario(self) -> str:
        scenario = self.account_config.get("scenario") or self.config.get("scenario") or "normal"
        return scenario if scenario in _SCENARIOS else "normal"

    async def discover_models(self) -> list[ModelInfo]:
        return list(MOCK_MODELS)

    async def check_connection(self) -> ConnectionResult:
        scenario = self._scenario()
        if scenario == "auth_expired" or self.account_config.get("force_auth_expired"):
            return ConnectionResult(False, "auth_expired", "模拟：账号授权已过期，请重新登录或重新配置凭据")
        return ConnectionResult(True, "available", "模拟平台连接正常（不访问任何真实服务）")

    async def cancel_task(self, session_id: str) -> bool:
        _CANCELLED_SESSIONS.add(session_id)
        return True

    async def get_usage(self, since: Any = None) -> dict[str, Any]:
        return {
            "available": True,
            "limit": None,
            "used": None,
            "remaining": None,
            "unit": "credits",
            "source": "simulated",
            "note": "模拟平台没有真实余额；额度以本地累计的模拟用量为准",
        }

    # -- execution ------------------------------------------------------
    def _delay(self) -> float:
        base = float(self.config.get("step_delay", get_settings().mock_step_delay))
        if self._scenario() == "slow":
            return max(base * 4, 0.35)
        return max(base, 0.0)

    def _checkpoint_path(self, session_id: str) -> Path:
        folder = get_settings().data_dir / "mock_sessions"
        folder.mkdir(parents=True, exist_ok=True)
        safe = "".join(c for c in session_id if c.isalnum() or c in "-_")[:120]
        return folder / f"{safe}.json"

    def _load_checkpoint(self, session_id: str | None) -> dict:
        if not session_id:
            return {}
        p = self._checkpoint_path(session_id)
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                return {}
        return {}

    def _save_checkpoint(self, session_id: str, data: dict) -> None:
        self._checkpoint_path(session_id).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def _clear_checkpoint(self, session_id: str) -> None:
        try:
            self._checkpoint_path(session_id).unlink(missing_ok=True)
        except OSError:
            pass

    def start_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._simulate(request, resumed=False)

    def resume_task(self, request: TaskRequest) -> AsyncIterator[ProviderEvent]:
        return self._simulate(request, resumed=True)

    async def _simulate(self, req: TaskRequest, resumed: bool) -> AsyncIterator[ProviderEvent]:
        scenario = self._scenario()
        delay = self._delay()
        sid = req.session_id or f"mock-{req.run_id}-{new_id()}"
        _CANCELLED_SESSIONS.discard(sid)  # a (re)started session is active again
        checkpoint = self._load_checkpoint(sid) if resumed else {}
        again = bool(resumed and checkpoint)

        yield ProviderEvent("session", message="模拟会话已建立" if not again else "从检查点恢复模拟会话",
                            data={"session_id": sid, "resumed": again})
        await asyncio.sleep(delay)
        if sid in _CANCELLED_SESSIONS:
            yield ProviderEvent("error", "任务已取消", data={"code": "cancelled"})
            return

        if req.mode == "plan":
            fallback = req.extra.get("fallback_plan") or {"summary": "", "tasks": []}
            text = json.dumps(fallback, ensure_ascii=False)
            yield ProviderEvent("result", message="模拟架构师已生成计划", data={"text": text, "is_mock": True})
            return

        if req.mode == "audit":
            async for ev in self._simulate_audit(req, scenario, delay, sid):
                yield ev
            return

        # ---- execute mode ------------------------------------------------
        yield ProviderEvent(
            "thinking",
            message=f"[模拟] {req.role_name} 正在阅读任务卡片与上下文（模型：{req.model_key}）",
            data={"is_mock": True},
        )
        await asyncio.sleep(delay)

        if scenario == "auth_expired":
            yield ProviderEvent("error", "模拟：账号授权已过期", data={"code": "auth_expired"})
            return
        if scenario == "quota_exhausted":
            yield ProviderEvent("error", "模拟：账号额度已用尽，任务暂停等待恢复",
                                data={"code": "quota_exceeded"})
            return

        if scenario == "crash_once" and req.attempt == 1 and not again:
            self._save_checkpoint(sid, {"written": [], "task_id": req.task_id, "stage": "before_write"})
            yield ProviderEvent("log", "[模拟] 写入前进程异常退出（用于验证重启恢复）",
                                data={"simulated_crash": True})
            raise ProviderError("模拟：执行进程异常退出", code="provider_crashed", retryable=True)

        files = self._deliverable_files(req)
        worktree = Path(req.worktree_path)
        if not worktree.is_dir():
            yield ProviderEvent("error", f"工作目录不存在: {worktree}", data={"code": "worktree_missing"})
            return

        written = list(checkpoint.get("written") or [])
        yield ProviderEvent("tool", message=f"[模拟] 读取 worktree：{worktree.name}",
                            data={"tool": "read_files", "path": str(worktree), "is_mock": True})
        await asyncio.sleep(delay)

        broken = scenario == "test_fail_once" and req.attempt == 1
        for rel in files:
            if sid in _CANCELLED_SESSIONS:
                yield ProviderEvent("error", "任务已取消", data={"code": "cancelled"})
                return
            target = (worktree / rel).resolve()
            if worktree.resolve() not in target.parents and target != worktree.resolve():
                yield ProviderEvent("error", f"交付物路径越界: {rel}", data={"code": "path_violation"})
                return
            content = self._make_content(req, rel, broken)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
            if rel not in written:
                written.append(rel)
            self._save_checkpoint(sid, {"written": written, "task_id": req.task_id, "stage": "written"})
            yield ProviderEvent(
                "file_changed",
                message=f"[模拟] 写入 {rel}（{len(content.encode('utf-8'))} 字节）",
                data={"path": rel, "bytes": len(content.encode("utf-8")), "is_mock": True},
            )
            yield ProviderEvent(
                "tool",
                message=f"[模拟] write_file {rel}",
                data={"tool": "write_file", "path": rel, "is_mock": True},
            )
            await asyncio.sleep(delay)

        yield ProviderEvent(
            "thinking",
            message="[模拟] 正在对照验收标准自检",
            data={"is_mock": True},
        )
        await asyncio.sleep(delay)

        passed = not broken
        yield ProviderEvent(
            "test_result",
            message="[模拟] 自检通过" if passed else "[模拟] 自检失败：交付物未通过检查（模拟首次失败）",
            data={"passed": passed, "simulated": True, "failures": [] if passed else ["模拟：首次尝试未通过验证"]},
            level="info" if passed else "warning",
        )

        usage = self._usage(req)
        yield ProviderEvent("usage", message="[模拟] 记录模拟额度消耗", data=usage)

        summary = (
            f"[模拟] {req.role_name} 已交付 {len(files)} 个文件：{', '.join(files)}。"
            if passed
            else f"[模拟] {req.role_name} 第 {req.attempt} 次尝试未通过验证，需要返工。"
        )
        self._clear_checkpoint(sid)
        _CANCELLED_SESSIONS.discard(sid)
        yield ProviderEvent("result", message=summary,
                            data={"text": summary, "deliverables": files, "passed": passed, "is_mock": True})

    async def _simulate_audit(self, req: TaskRequest, scenario: str, delay: float,
                              sid: str) -> AsyncIterator[ProviderEvent]:
        yield ProviderEvent("thinking", message="[模拟] 审计员正在检查 diff、测试结果与验收标准",
                            data={"is_mock": True})
        await asyncio.sleep(delay)
        if scenario == "auth_expired":
            yield ProviderEvent("error", "模拟：账号授权已过期", data={"code": "auth_expired"})
            return
        round_no = int(req.context.get("audit_round", 1) or 1)
        reject = scenario == "audit_fail_once" and round_no == 1
        if reject:
            verdict = {
                "verdict": "rework",
                "summary": "模拟审计：首次审计发现主要问题，需要返工后重新审计。",
                "issues": [
                    {"severity": "major", "file": (req.deliverables or ["src/"])[0],
                     "message": "模拟问题：缺少边界条件处理与对应测试"},
                    {"severity": "minor", "file": (req.deliverables or ["src/"])[0],
                     "message": "模拟问题：补充函数级说明"},
                ],
            }
        else:
            verdict = {
                "verdict": "pass",
                "summary": "模拟审计：未发现阻断性问题，可以通过并等待用户验收。",
                "issues": [{"severity": "minor", "file": (req.deliverables or ["src/"])[0],
                            "message": "模拟提示：可继续补充更多边界测试"}],
            }
        yield ProviderEvent("log", "[模拟] 审计完成", data={"is_mock": True})
        usage = self._usage(req, multiplier=0.25)
        yield ProviderEvent("usage", message="[模拟] 记录模拟审计消耗", data=usage)
        yield ProviderEvent("result", message=verdict["summary"],
                            data={"text": json.dumps(verdict, ensure_ascii=False), "verdict": verdict["verdict"],
                                  "is_mock": True})

    # -- content helpers -------------------------------------------------
    def _deliverable_files(self, req: TaskRequest) -> list[str]:
        defaults = {
            "architect": f"docs/architecture-task-{req.task_id}.md",
            "art_director": f"assets/art-task-{req.task_id}.svg",
            "developer": f"src/module_{req.task_id}.py",
            "qa": f"tests/test_task_{req.task_id}.py",
            "reviewer": f"docs/review-task-{req.task_id}.md",
            "release_engineer": f"docs/release-task-{req.task_id}.md",
            "custom": f"docs/task-{req.task_id}.md",
        }
        files: list[str] = []
        for d in (req.deliverables or []):
            d = d.strip().replace("\\", "/")
            if not d or d.startswith("/") or ".." in d.split("/"):
                continue
            if d.endswith("/") or "." not in Path(d).name:
                d = d.rstrip("/") + "/" + Path(defaults.get(req.template_key, defaults["custom"])).name
            files.append(d)
        if not files:
            files.append(defaults.get(req.template_key, defaults["custom"]))
        return files

    def _make_content(self, req: TaskRequest, rel: str, broken: bool) -> str:
        suffix = Path(rel).suffix.lower()
        title = escape(req.title)
        if suffix == ".py":
            if broken:
                return (
                    '"""[模拟] 首次尝试：故意写入的语法错误，用于验证自动测试失败与返工流程。"""\n\n'
                    "def unfinished(:\n    pass\n"
                )
            if req.template_key == "qa":
                return (
                    f'"""[模拟] 自动测试：{req.title}"""\n\n\n'
                    "def test_acceptance_criteria() -> None:\n"
                    f"    # 验收标准：{escape((req.acceptance_criteria or ['交付物存在且可编译'])[0])}\n"
                    "    result = {'delivered': True, 'simulated': True}\n"
                    "    assert result['delivered'] is True\n"
                )
            return (
                f'"""[模拟] {req.title}\n\n'
                f"执行角色：{req.role_name}；由 Mock Provider 生成，用于离线演示与自动化测试。\n"
                '"""\n\n'
                "from __future__ import annotations\n\n\n"
                "def describe() -> dict:\n"
                f"    return {{'task_id': {req.task_id}, 'title': {json.dumps(req.title, ensure_ascii=False)}, "
                f"'role': {json.dumps(req.role_name, ensure_ascii=False)}, 'simulated': True}}\n\n\n"
                "def run() -> dict:\n"
                "    info = describe()\n"
                "    info['ok'] = True\n"
                "    return info\n"
            )
        if suffix == ".svg":
            hue = (req.task_id * 47) % 360
            label = escape(req.title[:18])
            return (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">\n'
                "  <defs>\n"
                f'    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">\n'
                f'      <stop offset="0%" stop-color="hsl({hue},70%,42%)"/>\n'
                f'      <stop offset="100%" stop-color="hsl({(hue + 70) % 360},75%,22%)"/>\n'
                "    </linearGradient>\n"
                "  </defs>\n"
                '  <rect width="512" height="512" rx="72" fill="url(#bg)"/>\n'
                f'  <circle cx="368" cy="150" r="96" fill="hsla({(hue + 180) % 360},90%,70%,0.55)"/>\n'
                '  <rect x="72" y="300" width="368" height="120" rx="28" fill="rgba(255,255,255,0.14)"/>\n'
                '  <path d="M120 176 L196 116 L272 176 L272 256 L120 256 Z" fill="rgba(255,255,255,0.85)"/>\n'
                '  <path d="M150 210 L238 150 L238 236 Z" fill="rgba(255,255,255,0.92)"/>\n'
                f'  <text x="256" y="372" text-anchor="middle" font-family="Segoe UI, sans-serif" '
                f'font-size="26" font-weight="700" fill="#ffffff">QF · {label}</text>\n'
                f'  <text x="256" y="560" text-anchor="middle" font-size="18">Mock Art</text>\n'
                '  <text x="256" y="204" text-anchor="middle" font-family="Segoe UI, sans-serif" '
                'font-size="15" fill="#ffffff" opacity="0.85">QuotaForge Mock Artwork</text>\n'
                "</svg>\n"
            )
        if suffix == ".md":
            checks = "\n".join(f"- [x] {escape(c)}" for c in (req.acceptance_criteria or ["满足任务卡片"]))
            feedback = ""
            if req.context.get("feedback"):
                fb = "\n".join(f"- {escape(str(x))}" for x in req.context["feedback"])
                feedback = f"\n## 返工处理记录\n{fb}\n"
            return (
                f"# {title}\n\n"
                "> 本文档由 Mock Provider 模拟生成，用于离线演示与自动化测试。\n\n"
                f"- 任务编号：#{req.task_id}\n"
                f"- 执行角色：{req.role_name}（{req.role_title or req.template_key}）\n"
                f"- 模型：`{req.model_key}`\n"
                f"- 尝试次数：{req.attempt}\n\n"
                "## 目标\n\n"
                f"{escape(req.goal or req.title)}\n\n"
                "## 描述\n\n"
                f"{escape(req.description or '（无）')}\n\n"
                "## 验收标准\n\n"
                f"{checks}\n"
                f"{feedback}\n"
                "## 实现说明\n\n"
                "1. 由执行角色按照其系统提示词完成本任务卡片的交付物。\n"
                "2. 所有产出保存在本地项目仓库的隔离 worktree 中，审批后合并。\n"
                "3. 本文件为模拟交付物，不代表真实平台能力验证。\n"
            )
        return f"[模拟交付物] {req.title}\n任务编号: {req.task_id}\n角色: {req.role_name}\n"

    def _usage(self, req: TaskRequest, multiplier: float = 1.0) -> dict:
        credits = _CREDITS_BY_TEMPLATE.get(req.template_key, 1.0) * multiplier
        tokens_in = 600 + (req.task_id * 37) % 900
        tokens_out = 260 + (req.task_id * 53) % 500
        if req.mode == "audit":
            credits = 0.8 * multiplier if multiplier == 1.0 else 0.2
            tokens_in = 420
            tokens_out = 180
        return {
            "tokens_in": int(tokens_in),
            "tokens_out": int(tokens_out),
            "credits": round(credits, 3),
            "cost_usd": None,
            "unit": "credits",
            "source": "simulated",
            "is_estimated": True,
            "note": "Mock Provider 模拟用量（非真实扣费）",
        }
