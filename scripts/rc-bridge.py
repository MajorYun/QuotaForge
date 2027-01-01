"""Smoke test an isolated packaged backend, never the installed desktop port."""
import os, sys, json, secrets, socket, subprocess, tempfile, time, hashlib
from pathlib import Path
import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

exe = Path(sys.argv[1]).resolve(strict=True)
with tempfile.TemporaryDirectory() as work:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port = sock.getsockname()[1]
    assert port > 1024 and port != 8765
    env = dict(os.environ, QF_DATA_DIR=str(Path(work)/"data"), QF_WORKSPACE_DIR=str(Path(work)/"projects"), QF_PORT=str(port),
               QF_SECRET_BACKEND="vault", QF_DATABASE_URL="", GIT_AUTHOR_NAME="Fixture",
               GIT_AUTHOR_EMAIL="fixture@example.invalid", GIT_COMMITTER_NAME="Fixture",
               GIT_COMMITTER_EMAIL="fixture@example.invalid")
    token = secrets.token_hex(32)
    proc = subprocess.Popen([exe,"--desktop"],env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    def cli(*args, deny=False):
        r=subprocess.run([exe,"--dot",*map(str,args)],env=env,capture_output=True,timeout=45)
        assert (r.returncode!=0)==deny, args[0]
        if not deny:
            return json.loads(r.stdout)
    try:
        proc.stdin.write((token+"\n").encode())
        proc.stdin.flush()
        with httpx.Client(base_url=f"http://127.0.0.1:{port}/api/",trust_env=False,timeout=15) as c:
            for _ in range(120):
                assert proc.poll() is None
                try:
                    if c.get("health").is_success: break
                except httpx.HTTPError: pass
                time.sleep(.5)
            else: raise TimeoutError()
            assert c.get("accounts").status_code==403
            c.headers["X-QF-Desktop"]=token
            def post(route,**data):
                res=c.post(route,json=data)
                assert res.is_success, (route,res.status_code,res.text[:180])
                return res.json()
            a=next(x for x in c.get("accounts").json()["accounts"] if x["is_mock"])
            t=post("teams",name="Fixture",account_id=a["id"])["id"]
            p=post("projects",name="Fixture",path=str(Path(work)/"projects"/"fixture"),source="new",team_id=t)["id"]
            url="desktop/dot"
            assert not post(url,action="status")["active"]
            grant=post(url,action="enable",bindings=[[p,t]],accounts=[],mode="write",minutes=1440)
            assert grant["active"] and not grant["execute"]
            try:
                assert cli("projects")[0]["project"]==p
                draft=cli("draft",p,"src/hello.py","Synthetic")
                task=draft["task"]
                v=cli("schedule",p,task)["version"]
                cli("execute",p,task,draft["plan"],v,deny=True)
                assert cli("status",p,task)["status"]=="draft"
            finally:
                post(url,action="revoke")
            cli("projects",deny=True)
            # Exercise the real packaged forwarding entry and Windows vault.
            # The test identity exists only in this disposable process.
            key = Ed25519PrivateKey.generate()
            pub = key.public_key().public_bytes_raw()
            target = f"127.0.0.1:{port}"
            ceo = "desktop/ceo"
            challenge = post(ceo, action="challenge")
            assert challenge["target"] == target
            proof = key.sign(b"QuotaForge.CEO.pair.v2\n" + (target + "\n" + challenge["challenge"]).encode()).hex()
            paired = post(ceo, action="pair", public=pub.hex(), fingerprint=hashlib.sha256(pub).hexdigest(),
                          proof=proof, project=p, team=t, persistent=True, minutes=0,
                          ops=["roles"], pairs=[], edits=[], profiles=[])
            assert paired["active"] and paired["persistent"]
            def envelope():
                body = json.dumps(dict(grant=paired["id"], target=target, project=p, team=t,
                                      nonce=secrets.token_hex(16), time=int(time.time()), op="roles", args=[]),
                                  ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
                return dict(body=body.hex(), signature=key.sign(b"QuotaForge.CEO.v2\nPOST\n/api/ceo/v2\n"+body).hex())
            def relay(value, deny=False):
                r = subprocess.run([exe, "--ceo-forward"], env=env, input=json.dumps(value).encode(),
                                   capture_output=True, timeout=45)
                assert (r.returncode != 0) == deny, "packaged CEO forwarding"
                if not deny:
                    result = json.loads(r.stdout)
                    assert isinstance(result, list) and result, "roles missing"
            signed = envelope()
            relay(signed)
            relay(signed, deny=True)
            proc.stdin.write(b"shutdown\n")
            proc.stdin.flush()
            assert proc.wait(timeout=30) == 0
            token = secrets.token_hex(32)
            proc = subprocess.Popen([exe,"--desktop"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            proc.stdin.write((token+"\n").encode())
            proc.stdin.flush()
            c.headers["X-QF-Desktop"] = token
            for _ in range(120):
                assert proc.poll() is None
                try:
                    if c.get("health").is_success: break
                except httpx.HTTPError: pass
                time.sleep(.5)
            else: raise TimeoutError("persistent CEO restart")
            restored = post(ceo, action="status")
            assert restored["active"] and restored["id"] == paired["id"]
            relay(signed, deny=True)
            relay(envelope())
            post(ceo, action="revoke")
            relay(envelope(), deny=True)
            print("PASS packaged CEO pair, forward, replay rejection, restart and revoke")
    finally:
        if proc.poll() is None:
            proc.stdin.write(b"shutdown\n")
            proc.stdin.flush()
        assert proc.wait(timeout=30)==0
print("PASS packaged desktop guard, signed draft, execute denied, revoked, shutdown")
