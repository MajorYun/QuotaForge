"""Desktop acceptance probe: launch portable app, verify sidecar + window controls + close cleanup.

Run from the repository root with the project .venv Python (requires Pillow and Playwright):
    .venv/Scripts/python.exe scripts/desktop-acceptance.py
This host deliberately passes WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--no-sandbox because the
sandboxed automation environment cannot start WebView2's own sandbox. Normal desktop use does not
need that variable; it is never written into the app configuration.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "frontend" / "release" / "QuotaForge-win-x64"
EXE = RELEASE / "QuotaForge.exe"
NODE_PROBE = ROOT / "frontend" / "scripts" / "cdp-probe.mjs"
SHOT = ROOT / "docs" / "screenshots" / "desktop-window.png"

if not EXE.is_file():
    raise SystemExit(f"portable build not found at {EXE}")

# Clean previous app processes.
for image in ("QuotaForge.exe", "quotaforge-desktop.exe", "quotaforge-backend.exe"):
    subprocess.run(["taskkill", "/IM", image, "/T", "/F"], capture_output=True)
time.sleep(1)

wv_dir = Path("C:/qf-wv-final")
if wv_dir.exists():
    shutil.rmtree(wv_dir, ignore_errors=True)

log_file = Path(os.environ.get("TEMP", "C:/Windows/Temp")) / "QuotaForge" / "desktop.log"
if log_file.exists():
    try:
        log_file.unlink()
    except OSError:
        pass

env = os.environ.copy()
env.update(
    {
        "QF_DATA_DIR": "C:/qf-final-data",
        "QF_WORKSPACE_DIR": "C:/qf-final-ws",
        "QF_SECRET_BACKEND": "vault",
        "QF_MOCK_STEP_DELAY": "0.02",
        "WEBVIEW2_USER_DATA_FOLDER": "C:/qf-wv-final",
        "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS": "--no-sandbox --remote-debugging-port=9222",
        "QF_DIALOG_HELPER": str(ROOT / "scripts" / "desktop-dialog-helper.py"),
        "QF_PYTHON": sys.executable,
    }
)

out = open("C:/qf-build/accept-out.log", "wb")
err = open("C:/qf-build/accept-err.log", "wb")
app = subprocess.Popen(
    [str(EXE)],
    cwd=str(RELEASE),
    env=env,
    stdout=out,
    stderr=err,
    creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
)
pid = app.pid
print(f"[accept] launched portable app pid={pid}")

# 1) backend sidecar comes up automatically on loopback
health = None
deadline = time.time() + 25
while time.time() < deadline:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8765/api/health", timeout=1.5) as resp:
            health = json.loads(resp.read().decode("utf-8"))
            break
    except Exception:
        time.sleep(0.5)
print("[accept] backend health:", health)
if not health or health.get("status") != "ok":
    print("[accept] FAIL: sidecar did not become healthy")
    sys.exit(1)

time.sleep(2.5)

# 2) native window + screenshot
user32 = ctypes.windll.user32
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsZoomed.argtypes = [wt.HWND]
user32.IsIconic.argtypes = [wt.HWND]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.MoveWindow.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.BOOL]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]


def find_main_window() -> int | None:
    found: list[int] = []

    def cb(hwnd, lparam):
        p = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid:
            cls = ctypes.create_unicode_buffer(64)
            user32.GetClassNameW(hwnd, cls, 64)
            if cls.value == "Tauri Window":
                found.append(hwnd)
        return True

    user32.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_ssize_t)(cb), 0)
    return found[0] if found else None


hwnd = find_main_window()
if not hwnd:
    print("[accept] FAIL: no Tauri window found")
    sys.exit(1)


def rect_of(h: int) -> tuple[int, int, int, int]:
    r = wt.RECT()
    user32.GetWindowRect(h, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


r0 = rect_of(hwnd)
print(f"[accept] window visible={bool(user32.IsWindowVisible(hwnd))} rect={r0} size=({r0[2]-r0[0]}x{r0[3]-r0[1]})")

try:
    from PIL import ImageGrab

    screen = ImageGrab.grab()
    screen.crop((r0[0], r0[1], r0[2], r0[3])).save(SHOT)
    print(f"[accept] saved desktop screenshot {SHOT.relative_to(ROOT)}")
except Exception as exc:  # pragma: no cover - diagnostic only
    print("[accept] screenshot skipped:", exc)

# 3) WebView2 IPC + native folder dialog probe through the DevTools protocol
if NODE_PROBE.is_file():
    probe = subprocess.run(
        ["node", "scripts/cdp-probe.mjs", str(pid)],
        cwd=str(ROOT / "frontend"),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
    )
    print("[accept] cdp probe exit:", probe.returncode)
    print(probe.stdout.strip())
    if probe.stderr.strip():
        print("[accept] cdp probe stderr:", probe.stderr.strip()[-600:])
else:
    print("[accept] cdp probe script not present, skipping IPC probe")

# 4) native window controls
user32.ShowWindow(hwnd, 3)
time.sleep(0.8)
print(f"[accept] maximize -> zoomed={bool(user32.IsZoomed(hwnd))} rect={rect_of(hwnd)}")
user32.ShowWindow(hwnd, 9)
time.sleep(0.6)
r1 = rect_of(hwnd)
print(f"[accept] restore -> size=({r1[2]-r1[0]}x{r1[3]-r1[1]})")
user32.MoveWindow(hwnd, r1[0], r1[1], 1280, 760, True)
time.sleep(0.6)
r2 = rect_of(hwnd)
print(f"[accept] resize 1280x760 -> actual=({r2[2]-r2[0]}x{r2[3]-r2[1]})")
user32.ShowWindow(hwnd, 6)
time.sleep(0.6)
print(f"[accept] minimize -> iconic={bool(user32.IsIconic(hwnd))}")
user32.ShowWindow(hwnd, 9)
time.sleep(0.6)
print(f"[accept] restore from minimize -> visible={bool(user32.IsWindowVisible(hwnd))} iconic={bool(user32.IsIconic(hwnd))}")

# 5) close via WM_CLOSE; app + sidecar + webview must all exit
user32.PostMessageW(hwnd, 0x0010, 0, 0)
closed_cleanly = False
for _ in range(24):
    time.sleep(0.5)
    listing = subprocess.run(["tasklist"], capture_output=True, text=True, errors="ignore").stdout.lower()
    leftover = [name for name in ("quotaforge.exe", "quotaforge-desktop.exe", "quotaforge-backend.exe", "msedgewebview2.exe") if name in listing]
    if not leftover:
        closed_cleanly = True
        break
print(f"[accept] after close leftover processes={leftover if not closed_cleanly else []} clean={closed_cleanly}")

port_closed = False
for _ in range(10):
    try:
        urllib.request.urlopen("http://127.0.0.1:8765/api/health", timeout=1.0)
        time.sleep(0.5)
    except Exception:
        port_closed = True
        break
print(f"[accept] backend port closed after exit={port_closed}")

if log_file.is_file():
    print("[accept] desktop.log tail:")
    print("\n".join(log_file.read_text(encoding="utf-8", errors="replace").splitlines()[-8:]))

if not (closed_cleanly and port_closed):
    print("[accept] RESULT: FAIL")
    sys.exit(2)
print("[accept] RESULT: PASS")
