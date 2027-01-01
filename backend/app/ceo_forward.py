"""Unprivileged stdin-only relay. No vault, desktop token, environment proxy or redirects."""
import http.client
import json
import os
import re
import sys


def forward():
    try:
        raw = sys.stdin.buffer.read(17001)
        envelope = json.loads(raw)
        if (len(raw) > 17000 or set(envelope) != {"body","signature"}
                or not re.fullmatch("[0-9a-f]{128}", envelope["signature"])
                or not re.fullmatch("[0-9a-f]{2,16384}", envelope["body"])):
            raise ValueError
        body = bytes.fromhex(envelope["body"])
        port = int(os.environ.get("QF_PORT", "8765"))
        if json.loads(body)["target"] != f"127.0.0.1:{port}":
            raise ValueError
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        try:
            conn.request("POST", "/api/ceo/v2", body, {"X-QF-CEO": envelope["signature"]})
            res = conn.getresponse()
            if res.status != 200:
                raise ValueError
            print(json.dumps(json.loads(res.read(524288)), allow_nan=False))
        finally:
            conn.close()
    except Exception:
        raise SystemExit("CEO envelope rejected or local desktop unavailable") from None
