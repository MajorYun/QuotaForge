"""Verify the package, authenticated signer filename and GitHub manifest before publishing."""
import base64
import hashlib
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

folder = Path(os.environ["QF_RELEASE_DIR"])
tag = os.environ["GITHUB_REF_NAME"]
manifest = json.loads((folder / "latest.json").read_text("utf8"))
assert tag == "v" + manifest["version"]
name = f"QuotaForge_{tag[1:]}_x64-setup.exe"
data = (folder / name).read_bytes()
digest = hashlib.sha256(data).hexdigest()
assert manifest["notes"].startswith(digest + "\n")
assert (folder / "SHA256SUMS.txt").read_text().splitlines() == [f"{digest}  {name}"]
asset = manifest["platforms"]["windows-x86_64"]
assert asset["url"] == f"https://github.com/MajorYun/QuotaForge/releases/download/{tag}/{name}"
assert asset["signature"] == (folder / (name + ".sig")).read_text().strip()
decode = base64.b64decode
public = decode(decode(os.environ["QF_UPDATER_PUBLIC_KEY"]).splitlines()[1])
_, encoded, comment, global_sig = decode(asset["signature"]).splitlines()
sig = decode(encoded)
assert len(sig) == 74 and sig[2:10] == public[2:10] and sig[:2] in (b"Ed", b"ED")
assert comment.startswith(b"trusted comment: ") and comment.endswith(b"\tfile:" + name.encode())
key = Ed25519PublicKey.from_public_bytes(public[10:])
key.verify(sig[10:], hashlib.blake2b(data).digest() if sig[:2] == b"ED" else data)
key.verify(decode(global_sig), sig[10:] + comment.removeprefix(b"trusted comment: "))
print("Verified installer signature, version, manifest and SHA256", digest)
