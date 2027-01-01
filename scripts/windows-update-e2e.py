"""Disposable hosted runner only. Never upload this workspace or either test installer."""
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from contextlib import ExitStack, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, build_opener, urlopen

import psutil
from playwright.sync_api import sync_playwright

if (os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or os.name != "nt"
        or os.environ.get("GITHUB_REPOSITORY") != "MajorYun/QuotaForge"):
    raise SystemExit("Only disposable hosted Windows CI")

tmp = Path(os.environ["RUNNER_TEMP"]) / "qf-update"
tmp.mkdir()
front = Path("frontend")
rust = front / "src-tauri"
config = rust / "tauri.conf.json"
version = json.loads(config.read_text("utf8"))["version"]
old = "1.0.0-e2e.1"
origin = "http://127.0.0.1:19341"
path = Path(r"D:\Work\QuotaForge")
exe = path / "quotaforge-desktop.exe"
root = tmp / "data"
db = root / "quotaforge.db"
key = tmp / "ephemeral"
cli = ["node", "frontend/node_modules/@tauri-apps/cli/tauri.js"]


def build(v):
    subprocess.run(["node", "scripts/build-sidecar.mjs"], check=True)
    subprocess.run(["npm.cmd", "run", "desktop:build"], cwd=front, check=True)
    return rust / "target/release/bundle/nsis" / f"QuotaForge_{v}_x64-setup.exe"


def replace(file, before, after):
    source = file.read_text("utf8")
    assert before in source
    file.write_text(source.replace(before, after), encoding="utf8")


subprocess.run(cli + ["signer", "generate", "-w", str(key), "-p", ""],
               check=True, stdout=subprocess.DEVNULL)
os.environ["QF_UPDATER_PUBLIC_KEY"] = key.with_suffix(".pub").read_text().strip()
target = build(version)
subprocess.run(cli + ["signer", "sign", "-f", str(key), "-p", "", str(target)],
               check=True, stdout=subprocess.DEVNULL)
key.unlink()
os.environ["QF_RELEASE_DIR"] = str(target.parent)
notes = tmp / "notes"
notes.write_text("Local update fixture")
subprocess.run(["python", "scripts/update-manifest.py", str(notes)], check=True)
manifest = json.loads((target.parent / "latest.json").read_text("utf8"))
assert manifest["version"] == version
preview = "-" in version
release_index = [{"tag_name": f"v{version}", "draft": False, "prerelease": preview,
                  "assets": [{"name": "latest.json"}]}]
asset = manifest["platforms"]["windows-x86_64"]
remote = "https://github.com/MajorYun/QuotaForge/releases"
asset["url"] = asset["url"].replace(remote, origin)
payload = target.read_bytes()
# Only the throwaway older client is modified, after capturing the clean target.
replace(rust / "src/updates.rs", remote, origin)
replace(rust / "src/updates.rs", "https://api.github.com/repos/MajorYun/QuotaForge/releases",
        origin + "/api/releases")
for file in (config, rust / "Cargo.toml", rust / "Cargo.lock", Path("backend/app/config.py")):
    replace(file, version, old)
cfg = json.loads(config.read_text("utf8"))
cfg["plugins"]["updater"]["dangerousInsecureTransportProtocol"] = True
# Pass CDP through Wry only in the disposable old binary. No debug switch
# in the installer's environment or in the restarted, signed target.
cfg["app"]["windows"][0]["additionalBrowserArgs"] = (
    "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection "
    "--autoplay-policy=no-user-gesture-required --remote-debugging-port=0"
)
config.write_text(json.dumps(cfg), encoding="utf8")
installer = build(old)
os.environ.update(QF_DATA_DIR=str(root), QF_WORKSPACE_DIR=str(tmp / "work"),
                  WEBVIEW2_USER_DATA_FOLDER=str(tmp / "webview"),
                  WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--disable-gpu")
subprocess.run([str(installer), "/S", f"/D={path}"], check=True, timeout=150)
assert exe.exists()


class Feed(BaseHTTPRequestHandler):
    corrupt = True
    downloads = 0

    def do_GET(self):
        if self.path == "/api/releases":
            data = json.dumps(release_index).encode()
        elif self.path in ("/latest/download/latest.json", f"/download/v{version}/latest.json"):
            data = json.dumps(manifest).encode()
        elif origin + self.path == asset["url"]:
            type(self).downloads += 1
            data = payload[:-1] + bytes([payload[-1] ^ 1]) if self.corrupt else payload
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def wait(predicate, seconds=120):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            if predicate():
                return
        except OSError:
            pass
        time.sleep(1)
    raise TimeoutError(predicate)


def healthy(v):
    with urlopen("http://127.0.0.1:8765/api/health", timeout=3) as response:
        return json.load(response)["version"] == v


def connect_webview(pw, app, profile, seconds=120):
    # WebView2 can nest Chromium's profile under EBWebView. Some runtimes
    # expose only the discovery endpoint. Never attach to another desktop.
    local = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + seconds
    previous = None
    last_error = "no CDP listener"
    while time.monotonic() < deadline:
        if app.poll() is not None:
            raise RuntimeError(f"Desktop exited before CDP attachment: {app.returncode}")
        children = psutil.Process(app.pid).children(recursive=True)
        webviews = set()
        flags = set()
        for proc in children:
            try:
                if proc.name().lower() != "msedgewebview2.exe":
                    continue
                webviews.add(proc.pid)
                flags.update(arg for arg in proc.cmdline() if arg.startswith("--remote-debugging-port="))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        listeners = [(c.pid, c.laddr.ip, c.laddr.port) for c in psutil.net_connections("tcp")
                     if c.pid in webviews and c.status == "LISTEN" and c.laddr.ip in ("127.0.0.1", "::1")]
        state = (len(webviews), sorted(flags), sorted(listeners))
        if state != previous:
            print(f"Desktop pid={app.pid}, WebView2 count/port flags/listeners={state}", flush=True)
            previous = state
        for pid, ip, port in listeners:
            host = f"[::1]:{port}" if ip == "::1" else f"127.0.0.1:{port}"
            try:
                for folder in (profile / "EBWebView", profile):
                    marker = folder / "DevToolsActivePort"
                    lines = marker.read_text("utf8").splitlines() if marker.is_file() else []
                    if len(lines) >= 2 and lines[0] == str(port):
                        route = lines[1]
                        break
                else:
                    with local.open(f"http://{host}/json/version", timeout=2) as response:
                        route = urlsplit(json.load(response)["webSocketDebuggerUrl"]).path
                if not route.startswith("/devtools/browser/"):
                    raise ValueError("Unexpected browser endpoint")
            except (OSError, KeyError, ValueError) as error:
                last_error = f"{type(error).__name__}: {error}"
                continue
            print(f"Attaching to WebView2 pid={pid} on {host}", flush=True)
            return pw.chromium.connect_over_cdp(f"ws://{host}{route}", timeout=30000)
        time.sleep(1)
    raise TimeoutError(f"WebView2 discovery failed: {previous}, {last_error}")


def exercise(page):
    page.set_default_timeout(60000)
    page.set_default_navigation_timeout(60000)
    page.locator('a[href="/settings"]:visible').first.click()
    page.get_by_text("关于与更新", exact=True).first.click()
    page.on("dialog", lambda d: d.accept() if d.type == "confirm" else d.dismiss())

    panel = page.locator("section").filter(has=page.get_by_role("heading", name="更新", exact=True))
    channel = panel.get_by_label("包含预发布版本")
    check = panel.get_by_role("button", name="检查更新", exact=True)
    channel.uncheck()
    if preview:
        # A release candidate must NOT be offered on the stable channel,
        # even when the stable endpoint serves the very same signed manifest.
        check.click()
        panel.get_by_text("已是最新版本", exact=True).wait_for()
        assert Feed.downloads == 0
        channel.check()

    def install():
        assert channel.is_checked() == preview
        check.click()
        panel.get_by_text("Local update fixture", exact=True).wait_for()
        panel.get_by_text("下载并安装 v" + version, exact=True).click()

    install()
    page.wait_for_function("""() => [...document.querySelectorAll('[role=status]')]
        .some(e => /signature|verification|invalid encoding/i.test(e.textContent))""")
    assert Feed.downloads == 1 and healthy(old)
    Feed.corrupt = False

    def api(route, body=None, method=None):
        return page.evaluate("""async ([route,body,method]) => {
          const r=await fetch('/api/'+route,{method,headers:{'Content-Type':'application/json'},
            body:body?JSON.stringify(body):undefined})
          if(!r.ok) throw Error(route+' '+r.status)
          return r.json()
        }""", [route, body, method or ("POST" if body else "GET")])

    mock = next(p for p in api("providers")["providers"] if p["kind"] == "mock" and p["is_mock"])
    account = next(a for a in api("accounts")["accounts"] if a["provider_id"] == mock["id"])
    api(f"providers/{mock['id']}", {"config": {"step_delay": 3}}, "PATCH")
    team = api("teams", {"name": "Fixture", "account_id": account["id"]})
    project = api("projects", {"name": "fixture", "source": "new",
                               "path": str(tmp / "work/fixture"), "team_id": team["id"]})
    route = f"projects/{project['id']}"
    plan = api(route + "/plans", {"requirement": "实现待办事项模块 Todo，支持新增、完成与列表查询"})
    api(f"plans/{plan['id']}/confirm", method="POST")

    def states():
        return [t["status"] for t in api(route + "/tasks")["tasks"]]

    wait(lambda: "running" in states())
    install()
    page.get_by_text("仍有任务运行", exact=False).first.wait_for()
    assert Feed.downloads == 2 and healthy(old)
    wait(lambda: set(states()) == {"awaiting_approval"}, 360)
    with sqlite3.connect(db) as conn:
        conn.execute("create table update_marker as select 42 as n")
    conn.close()
    install()


with ExitStack() as stack:
    server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 19341), Feed))
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    stack.callback(worker.join)
    stack.callback(server.shutdown)  # stop select() before server_close on Windows
    pw = stack.enter_context(sync_playwright())
    app = subprocess.Popen([str(exe)], cwd=path, env=os.environ.copy())
    wait(lambda: healthy(old))
    browser = connect_webview(pw, app, tmp / "webview")
    ctx = browser.contexts[0]
    page = ctx.pages[0] if ctx.pages else ctx.wait_for_event("page", timeout=60000)
    page.wait_for_url("http://127.0.0.1:8765/**", timeout=60000)
    page.wait_for_function("typeof window.__TAURI_INTERNALS__?.invoke === 'function'")
    try:
        exercise(page)
    except Exception:
        # Only log the update card, never the session URL or whole settings page.
        print(f"Update failure: target={version}, preview={preview}, downloads={Feed.downloads}", flush=True)
        with suppress(Exception):
            card = page.get_by_role("heading", name="更新", exact=True).locator("xpath=ancestor::section[1]")
            text = card.inner_text(timeout=2000)
            print("Update card:", re.sub(r"https?://\S+|[A-Za-z0-9_+/=-]{24,}", "[redacted]", text)[:500], flush=True)
        raise
    print("Confirmed update from Settings; waiting for NSIS restart")
    assert app.wait(timeout=150) == 0 and Feed.downloads == 3
    wait(lambda: healthy(version), 180)
    wait(lambda: len([p for p in psutil.process_iter(["name"]) if p.info["name"] == exe.name]) == 1)
    instances = [p for p in psutil.process_iter(["name"]) if p.info["name"] == exe.name]
    assert len(instances) == 1 and Path(instances[0].exe()) == exe
    assert instances[0].pid != app.pid
    assert len([c for c in psutil.net_connections("tcp") if c.laddr.port == 8765 and c.status == "LISTEN"]) == 1
    backup, = root.glob("pre-update-*.db")
    for item in (db, backup):
        with sqlite3.connect(item) as conn:
            assert conn.execute("select n from update_marker").fetchone() == (42,)
    print("PASS signed update, tamper and busy rejection, restart, path, listener and SQLite")
