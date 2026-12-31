"""Collect Windows release artifacts after npm run desktop:build."""
import hashlib
import os
import json
import shutil
import zipfile
from pathlib import Path

frontend = Path(__file__).resolve().parents[1] / "frontend"
release = frontend / "src-tauri/target/release"
output = Path(os.environ.get("QF_RELEASE_DIR", frontend / "release"))
portable = output / "QuotaForge-win-x64"
version = json.loads((frontend / "src-tauri/tauri.conf.json").read_text("utf8"))["version"]
setup = output / f"QuotaForge_{version}_x64-setup.exe"
archive = output / f"QuotaForge-{version}-win-x64-portable.zip"
if any(file.exists() for file in (setup, archive, output / "SHA256SUMS.txt")):
    raise FileExistsError("Choose an empty QF_RELEASE_DIR")
portable.mkdir(parents=True, exist_ok=False)
product = json.loads((frontend / "src-tauri/tauri.conf.json").read_text("utf8"))["productName"]
shutil.copy2(release / "bundle/nsis" / f"{product}_{version}_x64-setup.exe", setup)
for doc in ("LICENSE", "docs/DOT-LOCAL.md", "docs/DEEPSEEK.md", "docs/V1.md"):
    shutil.copy2(frontend.parent / doc, portable)
shutil.copy2(release / "quotaforge-desktop.exe", portable / "QuotaForge.exe")
# Tauri may remove the staged sidecar after NSIS packaging on a clean MSVC runner.
# Use the target-qualified input produced by build-sidecar.mjs.
binaries = frontend / "src-tauri/binaries"
triple = os.environ.get("QF_TARGET_TRIPLE")
candidates = list(binaries.glob("quotaforge-backend-x86_64-pc-windows-*.exe"))
if triple:
    candidates = [f for f in candidates if f.stem == f"quotaforge-backend-{triple}"]
if len(candidates) != 1:
    raise RuntimeError("Expected one Windows x64 sidecar. Set QF_TARGET_TRIPLE to select the build.")
shutil.copy2(candidates[0], portable / "quotaforge-backend.exe")
loader = release / "WebView2Loader.dll"
if loader.exists():
    shutil.copy2(loader, portable)
shutil.copytree(frontend / "dist", portable / "frontend-dist")
with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
    for file in sorted(portable.rglob("*")):
        if file.is_file():
            z.write(file, file.relative_to(output))
with zipfile.ZipFile(archive) as z:
    if z.testzip() is not None:
        raise ValueError("Portable ZIP integrity check failed")
with (output / "SHA256SUMS.txt").open("w", encoding="ascii", newline="\n") as sums:
    for file in (setup, archive):
        sums.write(f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n")
