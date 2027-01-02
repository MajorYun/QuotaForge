"""Unprivileged stdin-only relay. No vault, desktop token, environment proxy or redirects."""
import http.client
import json
import os
import re
import sys


def forward():
    try:
        raw = sys.stdin.buffer.read(67001)
        envelope = json.loads(raw)
        fields = set(envelope)
        if fields == {"body", "signature"}:
            route, limit = "/api/ceo/v2", 8192
        elif fields == {"body", "signature", "route"} and envelope["route"] in ("pair-v3", "routine-v3"):
            route = "/api/ceo/v3/pair" if envelope["route"] == "pair-v3" else "/api/ceo/v3"
            limit = 32768
        else:
            raise ValueError
        if (len(raw) > 67000
                or not re.fullmatch("[0-9a-f]{128}", envelope["signature"])
                or not re.fullmatch("[0-9a-f]{2," + str(2*limit) + "}", envelope["body"])):
            raise ValueError
        body = bytes.fromhex(envelope["body"])
        port = int(os.environ.get("QF_PORT", "8765"))
        if not 0 < port <= 65535 or json.loads(body)["target"] != f"127.0.0.1:{port}":
            raise ValueError
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        try:
            conn.request("POST", route, body, {"X-QF-CEO": envelope["signature"]})
            res = conn.getresponse()
            if res.status != 200 and (route == "/api/ceo/v2" or not 400 <= res.status < 500):
                raise ValueError
            payload = res.read(524289)
            if len(payload) > 524288:
                raise ValueError
            result = json.loads(payload)
            print(json.dumps(result, allow_nan=False))
            if res.status != 200:
                # New routine clients may display the typed rejection. Legacy
                # callers retain the old silent nonzero error convention.
                raise SystemExit(1)
        finally:
            conn.close()
    except Exception:
        raise SystemExit("CEO envelope rejected or local desktop unavailable") from None
