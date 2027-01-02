"""Offline POSIX signer. Run with python -I, in the client's trust domain only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def identity(path, create):
    if (os.name != 'posix' or not path.is_absolute() or path.resolve() != path
            or any((p/'.git').is_file() or (p/'.git/HEAD').exists() for p in path.parents)):
        raise ValueError
    folder = path.parent.stat()
    if folder.st_uid != os.getuid() or folder.st_mode & 0o077:
        raise PermissionError
    if create:
        key = Ed25519PrivateKey.generate()
        with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600), 'wb') as f:
            f.write(key.private_bytes_raw())
        return key
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or info.st_mode & 0o077 or info.st_size != 32):
            raise PermissionError
        return Ed25519PrivateKey.from_private_bytes(f.read(33))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['init','proof','sign','pair-request','pair-status','routine'])
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    key = identity(args.path, args.action == 'init')
    public = key.public_key().public_bytes_raw()
    result = dict(public=public.hex(), fingerprint=hashlib.sha256(public).hexdigest())
    if args.action == 'init':
        return result
    raw = sys.stdin.buffer.read(32769)
    if len(raw) > 32768:
        raise ValueError
    d = json.loads(raw)
    if not re.fullmatch(r'127\.0\.0\.1:[1-9][0-9]{0,4}', d['target']):
        raise ValueError
    if args.action == 'proof':
        if set(d) != {'challenge','target'} or not re.fullmatch('[a-f0-9]{48}',d['challenge']):
            raise ValueError
        payload = b'QuotaForge.CEO.pair.v2\n' + (d['target']+'\n'+d['challenge']).encode()
        return dict(result, proof=key.sign(payload).hex())
    if args.action in ("pair-request", "pair-status"):
        required={"target","proposal"} if args.action=="pair-request" else {"target"}
        if set(d)!=required or (args.action=="pair-request" and type(d["proposal"]) is not dict):
            raise ValueError
        d.update(public=public.hex(), action="request" if args.action == "pair-request" else "status")
        route = "pair-v3"
        domain = b"QuotaForge.CEO.v3\nPOST\n/api/ceo/v3/pair\n"
        limit = 32768
    elif args.action == "routine":
        if set(d) != {"target","grant","op","args"} or type(d["args"]) is not dict:
            raise ValueError
        route = "routine-v3"
        domain = b"QuotaForge.CEO.v3\nPOST\n/api/ceo/v3\n"
        limit = 32768
    else:
        if set(d) != {'target','grant','project','team','op','args'}:
            raise ValueError
        route = None
        domain = b'QuotaForge.CEO.v2\nPOST\n/api/ceo/v2\n'
        limit = 8192
    d.update(nonce=secrets.token_hex(16), time=int(time.time()))
    body = json.dumps(d, ensure_ascii=False, separators=(',',':'), sort_keys=True, allow_nan=False).encode()
    if len(body) > limit:
        raise ValueError
    response = dict(body=body.hex(), signature=key.sign(domain+body).hex())
    if route:
        response["route"] = route
    return response



if __name__ == '__main__':
    try:
        print(json.dumps(main(), separators=(',',':')))
    except Exception:
        raise SystemExit('Identity or input rejected. Use a private 0700 directory outside Git.') from None
