"""Tiny local OpenAI-compatible stub server for real HTTP integration tests."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PLAN = {
    "summary": "由 Stub 模型生成的计划：先产出架构方案，再实现核心模块。",
    "tasks": [
        {
            "title": "架构方案",
            "role_key": "architect",
            "description": "为需求编写架构说明与接口契约。",
            "goal": "产出架构方案文档",
            "acceptance_criteria": ["架构文档存在且包含接口说明"],
            "depends_on": [],
            "allowed_paths": ["docs/"],
            "deliverables": ["docs/stub-arch.md"],
            "verify_commands": [],
            "budget_limit": 10,
            "max_retries": 0,
            "priority": 5,
        },
        {
            "title": "核心实现",
            "role_key": "developer",
            "description": "实现核心模块并通过编译检查。",
            "goal": "交付可编译的核心模块",
            "acceptance_criteria": ["模块可编译"],
            "depends_on": [0],
            "allowed_paths": ["src/"],
            "deliverables": ["src/stub_mod.py"],
            "verify_commands": ["python -m py_compile src/stub_mod.py"],
            "budget_limit": 20,
            "max_retries": 1,
            "priority": 4,
        },
    ],
}


class StubState:
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.requests: list[dict] = []
        self.plan_text = json.dumps(PLAN, ensure_ascii=False)
        self.verdict_text = json.dumps(
            {"verdict": "pass", "summary": "独立审计通过（Stub 模型）", "issues": []}, ensure_ascii=False)
        self.prompt_tokens = 120
        self.completion_tokens = 30


class _Handler(BaseHTTPRequestHandler):
    server_version = "StubOpenAI/1.0"

    def log_message(self, fmt, *args):  # silence test output
        pass

    def _json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _state(self) -> StubState:
        return self.server.state  # type: ignore[attr-defined]

    def _authorized(self) -> bool:
        return self.headers.get("Authorization") == f"Bearer {self._state().api_key}"

    def do_GET(self):
        if self.path.rstrip("/") != "/v1/models":
            self._json(404, {"error": {"message": "not found"}})
            return
        if not self._authorized():
            self._json(401, {"error": {"message": "invalid api key"}})
            return
        self._json(200, {"object": "list", "data": [
            {"id": "stub-auditor", "name": "Stub 审计模型", "context_window": 64000},
        ]})

    def do_POST(self):
        state = self._state()
        if self.path.rstrip("/") != "/v1/chat/completions":
            self._json(404, {"error": {"message": "not found"}})
            return
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            self._json(400, {"error": {"message": "bad json"}})
            return
        state.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        if not self._authorized():
            self._json(401, {"error": {"message": "invalid api key"}})
            return
        messages = body.get("messages") or []
        system_text = messages[0].get("content", "") if messages else ""
        user_text = messages[-1].get("content", "") if messages else ""
        if "生成开发任务计划" in user_text:
            text = state.plan_text
        elif "审计" in system_text:
            text = state.verdict_text
        else:
            text = "这是 Stub 模型的普通回复。"

        if body.get("stream"):
            events: list[str] = []
            step = 6
            for i in range(0, len(text), step):
                events.append("data: " + json.dumps(
                    {"choices": [{"index": 0, "delta": {"content": text[i:i + step]}}]}, ensure_ascii=False))
            events.append("data: " + json.dumps({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}))
            if body.get("tools"):
                previous = [m for m in messages if m["role"] == "tool"]
                if not previous and hasattr(state, "control_gate"):
                    entered, release = state.control_gate
                    entered.set()
                    release.wait(15)
                files = [("write_file", {"path": "src/stub_mod.py", "content": "def ready(): return True\n"}),
                         ("read_file", {"path": "src/stub_mod.py"}),
                         ("verify", {"path": "src/stub_mod.py"}),
                         ("diff", {"path": "src/stub_mod.py"})]
                if len(previous) < len(files):
                    name, args = files[len(previous)]
                    parts = json.dumps(args)
                    events = []
                    for i, arg in enumerate([parts[:6], parts[6:]]):
                        item = {"index": 0, "function": {"arguments": arg}}
                        if i == 0:
                            item.update(id=f"call-{len(previous)}", type="function")
                            item["function"]["name"] = name
                        delta = {"tool_calls":[item], "reasoning_content":"stub-thought" if not i else ""}
                        events.append("data: " + json.dumps({"choices":[{"delta":delta,
                            "finish_reason":"tool_calls" if i else None}]}))
            if (body.get("stream_options") or {}).get("include_usage"):
                events.append("data: " + json.dumps({"choices": [], "usage": {
                    "prompt_tokens": state.prompt_tokens, "completion_tokens": state.completion_tokens,
                    "total_tokens": state.prompt_tokens + state.completion_tokens}}))
            events.append("data: [DONE]")
            raw = ("\n\n".join(events) + "\n\n").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        else:
            self._json(200, {
                "id": "stub-completion", "object": "chat.completion", "model": body.get("model"),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": state.prompt_tokens, "completion_tokens": state.completion_tokens},
            })


class StubOpenAIServer:
    def __init__(self, api_key: str = "sk-stub-key-1234567890abcdef") -> None:
        self.state = StubState(api_key)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.httpd.state = self.state  # type: ignore[attr-defined]
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self) -> "StubOpenAIServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def api_key(self) -> str:
        return self.state.api_key
