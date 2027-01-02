"""Two external CLI processes and a real loopback ASGI desktop, isolated vault."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import sys
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from app.desktop_session import protect
from app.main import create_app
from app.config import get_settings
from tests.helpers import create_project, create_team

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.asyncio
@pytest.mark.skipif(os.name != "posix", reason="cloud signer requires POSIX private storage")
async def test_transfer_restart_and_revoke(client, project_tmp, tmp_path):
    team = await create_team(client, "cli-pair")
    project = await create_project(client, project_tmp, "cli-pair", team["id"])
    pins = {}
    vault = SimpleNamespace(get_password=lambda s,k: pins.get((s,k)),
                            set_password=lambda s,k,v: pins.update({(s,k):v}))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    target = f"127.0.0.1:{port}"
    folder = tmp_path / "signer"
    folder.mkdir(mode=0o700)
    key = folder / "ceo"
    other = folder / "other"

    async def cli(op, data=None, path=key, deny=False):
        if op == "relay":
            argv = [str(ROOT/"frontend/desktop/backend_entry.py"), "--ceo-forward"]
        else:
            argv = ["-I", str(ROOT/"scripts/ceo-sign.py"), op, str(path)]
        proc = await asyncio.create_subprocess_exec(sys.executable, *argv, stdin=-1, stdout=-1, stderr=-1,
            cwd=tmp_path, env={"PATH":os.environ["PATH"], "QF_PORT":str(port), "PYTHONPATH":str(ROOT/"backend")})
        out, err = await asyncio.wait_for(proc.communicate(json.dumps(data).encode()), 15)
        if deny:
            assert proc.returncode and not out
        else:
            assert proc.returncode == 0, err
            return json.loads(out)

    @asynccontextmanager
    async def desktop():
        app = create_app()
        app.state.engine = client.app_engine
        token = secrets.token_hex(32)
        protect(app, token, port, vault)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                lifespan="off", access_log=False, proxy_headers=False, log_config=None))
        runner = asyncio.create_task(server.serve())
        try:
            async with asyncio.timeout(5):
                while not server.started:
                    await asyncio.sleep(.02)
            async with httpx.AsyncClient(base_url="http://"+target, trust_env=False) as http:
                async def owner(action, expected=200, **kwargs):
                    res = await http.post("/api/desktop/ceo", headers={"x-qf-desktop":token},
                                          json=dict(action=action, **kwargs))
                    assert res.status_code == expected, res.text
                    return res.json()
                yield owner
        finally:
            server.should_exit = True
            await runner

    identity = await cli("init")
    assert set(identity) == {"public","fingerprint"} and key.stat().st_mode & 0o077 == 0
    await cli("init", path=other)
    key.chmod(0o644)
    await cli("proof", dict(challenge="0"*48,target=target), deny=True)
    key.chmod(0o600)
    settings = dict(project=project["id"], team=team["id"], persistent=True, minutes=0,
                    ops=["roles"], pairs=[], profiles=[], edits=[])
    async with desktop() as owner:
        answer = await cli("proof", await owner("challenge"))
        assert answer["fingerprint"] == identity["fingerprint"]
        await owner("pair", 400, **settings, **dict(answer, fingerprint="0"*64))
        await owner("pair", 400, **settings, **answer)
        answer = await cli("proof", await owner("challenge"))
        grant = await owner("pair", **settings, **answer)
        request = dict(grant=grant["id"], project=project["id"], team=team["id"], target=target, op="roles", args=[])
        signed = await cli("sign", request)
        await cli("relay", await cli("sign", request, path=other), deny=True)
        await cli("relay", dict(signed, body=signed["body"]+"20"), deny=True)
        await cli("relay", await cli("sign", dict(request, project=0)), deny=True)
        await cli("relay", await cli("sign", dict(request, target="127.0.0.1:1")), deny=True)
        assert len(await cli("relay", signed)) == 6
    async with desktop() as owner:
        await cli("relay", signed, deny=True)
        assert (await owner("status"))["id"] == grant["id"]
        assert len(await cli("relay", await cli("sign", request))) == 6
        fresh = await cli("sign", request)
        store = get_settings().data_dir / "ceo-v2.json"
        old = store.read_bytes()
        store.unlink()
        await owner("revoke")
        await cli("relay", fresh, deny=True)
        store.write_bytes(old)
    async with desktop() as owner:
        await cli("relay", fresh, deny=True)
        await owner("pair", **dict(settings,minutes=1), **await cli("proof",await owner("challenge")))
        store = get_settings().data_dir / "ceo-v2.json"
        store.write_bytes(store.read_bytes()+b" ")
    async with desktop() as owner:
        await owner("status",400)
        await owner("revoke")


@pytest.mark.asyncio
async def test_input_and_runner_integrity(tmp_path):
    from app.services import ceo_scope
    for rel in ("backend/../x.py", "backend/app/config.py", "frontend/src/secret.ts",
                "backend/app/settings.py", "tests/qf_verify.py", "/backend/x.py", "C:/frontend/a.ts"):
        assert not ceo_scope.allowed(rel)
    (tmp_path / "tests").mkdir()
    test = tmp_path / "tests/qf_verify.py"
    test.write_text("raise SystemExit(0)")
    digest, _ = ceo_scope.inspect(tmp_path, ceo_scope.TEST, True)
    test.write_text("raise SystemExit(1)")
    with pytest.raises(PermissionError):
        await ceo_scope.verify(tmp_path, {"inputs":{ceo_scope.TEST:digest}}, [])
    sample = tmp_path / "tests/a.py"
    sample.write_text("secret = 'example'")
    with pytest.raises(PermissionError):
        ceo_scope.inspect(tmp_path, "tests/a.py", True)
    sample.write_text("ＴＯＫＥＮ＝example",encoding="utf8")
    with pytest.raises(PermissionError):
        ceo_scope.inspect(tmp_path, "tests/a.py", True)
    if os.name == "posix":
        (tmp_path / "backend").symlink_to(tmp_path / "tests", target_is_directory=True)
        with pytest.raises(PermissionError):
            ceo_scope.inspect(tmp_path, "backend/new.py", False)


@pytest.mark.asyncio
@pytest.mark.skipif(os.name != "posix", reason="cloud signer requires POSIX private storage")
async def test_v3_device_signed_loopback_relay(client, project_tmp, tmp_path):
    """The actual signer and packaged entrypoint relay, not a mocked HTTP client."""
    team=await create_team(client,"v3-relay")
    project=await create_project(client,project_tmp,"v3-relay",team["id"])
    pins={}
    vault=SimpleNamespace(get_password=lambda s,k:pins.get((s,k)),
                          set_password=lambda s,k,v:pins.update({(s,k):v}))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1",0))
        port=probe.getsockname()[1]
    target=f"127.0.0.1:{port}"
    folder=tmp_path/"routine-signer"
    folder.mkdir(mode=0o700)
    key=folder/"ceo"

    async def cli(op,data=None,deny=False):
        args=[str(ROOT/"frontend/desktop/backend_entry.py"),"--ceo-forward"] if op=="relay" else [
            "-I",str(ROOT/"scripts/ceo-sign.py"),op,str(key)]
        proc=await asyncio.create_subprocess_exec(sys.executable,*args,stdin=-1,stdout=-1,stderr=-1,cwd=tmp_path,
            env={"PATH":os.environ["PATH"],"QF_PORT":str(port),"PYTHONPATH":str(ROOT/"backend")})
        out,err=await asyncio.wait_for(proc.communicate(json.dumps(data).encode()),15)
        assert (proc.returncode!=0)==deny,(op,err)
        return json.loads(out) if out else None

    @asynccontextmanager
    async def desktop():
        app=create_app()
        app.state.engine=client.app_engine
        token=secrets.token_hex(32)
        protect(app,token,port,vault)
        server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,lifespan="off",
            access_log=False,proxy_headers=False,log_config=None))
        running=asyncio.create_task(server.serve())
        try:
            async with asyncio.timeout(5):
                while not server.started:
                    await asyncio.sleep(.02)
            async with httpx.AsyncClient(base_url="http://"+target,trust_env=False) as h:
                async def owner(action,**kwargs):
                    r=await h.post("/api/desktop/ceo-v3",headers={"x-qf-desktop":token},json=dict(action=action,**kwargs))
                    assert r.status_code==200,r.text
                    return r.json()
                yield owner
        finally:
            server.should_exit=True
            await running

    identity=await cli("init")
    async with desktop() as owner:
        from tests.test_ceo_routine import make_proposal
        signed=await cli("pair-request",{"target":target,"proposal":make_proposal([project["id"]],[],taskLimit=2)})
        request=await cli("relay",signed)
        assert request["fingerprint"]==identity["fingerprint"] and request["grant"] is None
        assert (await cli("relay",signed,deny=True))["code"]=="pair_denied"
        status=await owner("status")
        p=status["pending"]
        grant=await owner("allow",pending=p["id"],fingerprint=p["fingerprint"],preview=p["preview"])
        gid=grant["grant"]["id"]
        query=dict(target=target,grant=gid,op="project.list",args={})
        signed=await cli("routine",query)
        assert (await cli("relay",signed))[0]["id"]==project["id"]
        assert (await cli("relay",signed,deny=True))["code"]=="operation_denied"
        # Relay cannot proxy another endpoint even with a valid envelope.
        assert await cli("relay",dict(signed,route="/api/accounts"),deny=True) is None
    async with desktop() as owner:
        assert (await cli("relay",await cli("pair-status",{"target":target})))["grant"]["id"]==gid
        assert (await cli("relay",signed,deny=True))["code"]=="operation_denied"
        assert await cli("relay",await cli("routine",query))
        await owner("forget")
        assert (await cli("relay",await cli("routine",query),deny=True))["code"]=="operation_denied"
