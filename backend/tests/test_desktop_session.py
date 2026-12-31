"""Desktop authority is distinct from the scoped Dot signature."""
import pytest
from app.desktop_session import SessionGuard


@pytest.mark.asyncio
async def test_desktop_boundary():
    seen = []
    async def app(scope, receive, send):
        seen.append("accepted")

    async def send(message):
        if message["type"] != "http.response.body":
            seen.append(message.get("status", message.get("code")))

    token = "a" * 64
    guard = SessionGuard(app, token, 8765)
    async def check(path, method="GET", headers=(), ws=False, protocols=()):
        scope = {"type": "websocket" if ws else "http", "path": path, "method": method,
                 "client": ("127.0.0.1", 1337), "headers": [(b"host", b"127.0.0.1:8765"), *headers],
                 "subprotocols": list(protocols)}
        await guard(scope, None, send)
        return seen.pop()
    for path in ("/api/projects", "/api/accounts", "/api/terminal", "/api/desktop/dot"):
        assert await check(path, "POST") == 403
        assert await check(path, "POST", [(b"x-qf-dot", token.encode())]) == 403
    auth = [(b"x-qf-desktop", token.encode())]
    assert await check("/api/projects", headers=auth) == "accepted"
    assert await check("/api/projects", headers=auth+[(b"origin", b"https://example.com")]) == 403
    assert await check("/api/ws", ws=True) == 1008
    assert await check("/api/ws", ws=True, protocols=["qf.v1", "qf."+token]) == "accepted"
