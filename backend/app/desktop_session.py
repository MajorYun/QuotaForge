"""Packaged loopback boundary. The parent supplies a fresh secret over stdin."""
import hmac
import re

from starlette.datastructures import Headers
from starlette.responses import JSONResponse


class SessionGuard:
    def __init__(self, app, token, port):
        self.app = app
        self.token = token
        self.host = f"127.0.0.1:{port}"

    async def __call__(self, scope, receive, send):
        kind = scope["type"]
        if kind not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        path = scope["path"]
        local = (scope.get("client", ("",))[0] == "127.0.0.1" and headers.get("host") == self.host
                 and headers.get("origin") in (None, "http://" + self.host))
        if kind == "websocket":
            if not local or scope.get("subprotocols", []) != ["qf.v1", "qf." + self.token]:
                return await send({"type":"websocket.close", "code":1008})
            scope["headers"] = [(k,v) for k,v in scope["headers"] if k != b"sec-websocket-protocol"]
            scope["subprotocols"] = ["qf.v1"]
            original_send = send

            async def negotiated(message):
                if message["type"] == "websocket.accept":
                    message = dict(message, subprotocol="qf.v1")
                await original_send(message)

            send = negotiated
        else:
            public = (scope["method"] in ("GET","HEAD") and
                      (path == "/api/health" or not path.startswith(("/api", "/docs", "/openapi", "/redoc"))))
            signed = path in ("/api/dot", "/api/ceo/v2", "/api/ceo/v3/pair", "/api/ceo/v3") and scope["method"] == "POST"
            auth = headers.get("x-qf-desktop", "").encode("latin1")
            if not local or not (public or signed or hmac.compare_digest(auth, self.token.encode())):
                return await JSONResponse({"detail":"Desktop session required"}, status_code=403)(scope,receive,send)
        return await self.app(scope, receive, send)


def protect(app, token, port, vault=None):
    from .dot import install
    if not re.fullmatch("[0-9a-f]{64}", token):
        raise RuntimeError("Missing parent session")
    if vault is None:
        from keyring.backends.Windows import WinVaultKeyring
        vault = WinVaultKeyring()
    app.add_middleware(SessionGuard, token=token, port=port)
    install(app, {}, False, 0, "", vault, port, desktop=True)
