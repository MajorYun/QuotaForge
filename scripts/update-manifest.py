"""Run after package-windows and tauri signer sign on the final named installer."""
import hashlib
import json
import os
from pathlib import Path
import sys

frontend = Path(__file__).resolve().parents[1] / "frontend"
output = Path(os.environ.get("QF_RELEASE_DIR", frontend / "release"))
version = json.loads((frontend / "src-tauri/tauri.conf.json").read_text("utf8"))["version"]
setup = output / f"QuotaForge_{version}_x64-setup.exe"
sig = setup.with_suffix(".exe.sig").read_text("ascii").strip()
notes = Path(sys.argv[1]).read_text("utf8").strip()
if not sig or not notes:
    raise ValueError("Signature and release notes required")
digest = hashlib.sha256(setup.read_bytes()).hexdigest()
manifest = {
    "version": version,
    "notes": digest + "\n" + notes,
    "platforms": {"windows-x86_64": {
        "url": f"https://github.com/MajorYun/QuotaForge/releases/download/v{version}/{setup.name}",
        "signature": sig,
    }},
}
with (output / "latest.json").open("x", encoding="utf8") as file:
    json.dump(manifest, file, ensure_ascii=False, indent=2)
