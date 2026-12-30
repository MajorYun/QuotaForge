"""A tiny real MCP stdio server used by tests (newline-delimited JSON-RPC 2.0).

Modes (first CLI argument):
  ok      — answers initialize / tools/list with two tools; echoes env var FAKE_TOKEN presence in a tool name
  broken  — exits immediately with code 3 and an error on stderr
  hang    — never replies (used to assert the client times out instead of hanging the API)
"""
from __future__ import annotations

import json
import os
import sys
import time


def _send(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "ok"
    if mode == "broken":
        sys.stderr.write("fake server: boom\n")
        sys.stderr.flush()
        return 3
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        method = msg.get("method")
        rid = msg.get("id")
        if mode == "hang":
            time.sleep(30)
            return 0
        if method == "initialize":
            _send({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "fake-mcp", "version": "0.1.0"},
            }})
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            tools = [
                {
                    "name": "echo",
                    "description": "Echo text back (env " + ("set" if os.environ.get("FAKE_TOKEN") else "unset") + ")",
                    "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}},
                },
                {
                    "name": "add",
                    "description": "Add two numbers",
                    "inputSchema": {"type": "object", "properties": {"a": {"type": "number"}, "b": {"type": "number"}}},
                },
                {"name": "bad name!", "description": "malformed entry must be dropped"},
            ]
            if os.environ.get("FAKE_EXTRA"):
                tools.append({"name": "extra", "description": "conditional tool"})
            _send({"jsonrpc": "2.0", "id": rid, "result": {"tools": tools}})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == "echo":
                text = str(args.get("text", ""))
                _send({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": text}], "isError": False}})
            elif name == "add":
                a, b = float(args.get("a", 0)), float(args.get("b", 0))
                _send({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": str(a + b)}], "isError": False}})
            else:
                _send({"jsonrpc": "2.0", "id": rid, "result": {"content": [{"type": "text", "text": f"unknown tool {name}"}], "isError": True}})
        elif rid is not None:
            _send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"method not found: {method}"}})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
