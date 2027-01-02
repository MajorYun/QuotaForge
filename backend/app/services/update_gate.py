"""Update channel gate: pinned repo, SemVer selection, ETag cache, offer validation, state machine.

All network access is pinned to the official GitHub host (or explicit loopback stub in tests);
user GitHub tokens are never used. Every failure is classified so the UI can show a truthful
state instead of guessing "latest".
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import socket
import ssl
import sqlite3
import time
from contextlib import AsyncExitStack, closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.request import getproxies, proxy_bypass

import httpx

from ..utils import iso, utcnow

REPO = "MajorYun/QuotaForge"
RELEASES_HTML = f"https://github.com/{REPO}/releases"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases"
STABLE_MANIFEST_URL = f"https://github.com/{REPO}/releases/latest/download/latest.json"
DOWNLOAD_PREFIX = f"https://github.com/{REPO}/releases/download/"
ARCHES = ("x64", "arm64")
CHANNELS = ("stable", "preview")
MAX_PAGES = 5
CACHE_SETTING = "update_cache_v1"
STATE_SETTING = "update_state_v1"
CONFIRM_SETTING = "update_confirmation_v1"
STALE_AFTER_SECONDS = 6 * 3600
NETWORK_MODES = ("direct", "system")
NETWORK_DEADLINE_SECONDS = 36.0
ATTEMPT_SECONDS = 12.0
NETWORK_ATTEMPTS = 2
RETRY_DELAY_SECONDS = 0.2

STATES = (
    "idle", "checking", "available", "current", "error", "confirmed", "downloading",
    "verified", "draining", "backed_up", "installing", "health_check", "ready", "recovery",
)
TRANSITIONS: dict[str, set[str]] = {
    "idle": {"checking"},
    "checking": {"available", "current", "error", "idle"},
    "available": {"checking", "confirmed", "error", "current"},
    "current": {"checking", "error"},
    "error": {"checking"},
    "confirmed": {"downloading", "available", "error"},
    "downloading": {"verified", "error", "recovery"},
    "verified": {"draining", "error"},
    "draining": {"backed_up", "verified", "recovery", "error"},
    "backed_up": {"installing", "recovery"},
    "installing": {"health_check", "recovery"},
    "health_check": {"ready", "recovery"},
    "ready": {"checking", "idle"},
    "recovery": {"checking", "idle"},
}

SEMVER_RE = re.compile(
    r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+([0-9A-Za-z.-]+))?$"
)
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SAFE_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")


class UpdateGateError(RuntimeError):
    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra

    def as_dict(self) -> dict:
        out = {"code": self.code, "message": self.message}
        out.update(self.extra)
        return out


# ---------------------------------------------------------------------------
# SemVer (SemVer 2.0 precedence)
# ---------------------------------------------------------------------------

def parse_semver(text: str) -> tuple[int, int, int, tuple, tuple] | None:
    m = SEMVER_RE.match((text or "").strip())
    if not m:
        return None
    major, minor, patch = int(m.group(1)), int(m.group(2)), int(m.group(3))
    pre: tuple = ()
    if m.group(4):
        parts = m.group(4).split(".")
        converted = []
        for p in parts:
            if not p:
                return None
            if p.isdigit():
                if len(p) > 1 and p.startswith("0"):
                    return None
                converted.append((0, int(p), ""))
            else:
                if not re.fullmatch(r"[0-9A-Za-z-]+", p):
                    return None
                converted.append((1, 0, p))
        pre = tuple(converted)
    return major, minor, patch, pre, ()


def compare_semver(a: str, b: str) -> int:
    pa, pb = parse_semver(a), parse_semver(b)
    if pa is None or pb is None:
        raise ValueError("无效的 SemVer 版本")
    if pa[:3] != pb[:3]:
        return -1 if pa[:3] < pb[:3] else 1
    pre_a, pre_b = pa[3], pb[3]
    if not pre_a and not pre_b:
        return 0
    if not pre_a:
        return 1
    if not pre_b:
        return -1
    for xa, xb in zip(pre_a, pre_b):
        if xa == xb:
            continue
        return -1 if xa < xb else 1
    if len(pre_a) == len(pre_b):
        return 0
    return -1 if len(pre_a) < len(pre_b) else 1


def is_prerelease(version: str) -> bool:
    parsed = parse_semver(version)
    return bool(parsed and parsed[3])


def normalize_version(text: str) -> str | None:
    parsed = parse_semver(text)
    if not parsed:
        return None
    return text.strip().lstrip("v")


# ---------------------------------------------------------------------------
# Offer / manifest validation
# ---------------------------------------------------------------------------

def installer_name(version: str, arch: str = "x64") -> str:
    return f"QuotaForge_{version}_{arch}-setup.exe"


def trusted_download_url(version: str, arch: str = "x64") -> str:
    return f"{DOWNLOAD_PREFIX}v{version}/{installer_name(version, arch)}"


def extract_digest(notes: str | None) -> tuple[str, str]:
    raw = notes or ""
    if "\n" not in raw:
        return "", raw
    digest, rest = raw.split("\n", 1)
    return digest.strip(), rest


def validate_offer(offer: Any, *, channel: str, arch: str = "x64", current_version: str | None = None) -> dict:
    """Validate a concrete offer; returns a normalized copy or raises UpdateGateError."""
    if not isinstance(offer, dict):
        raise UpdateGateError(400, "offer_invalid", "报价格式无效")
    version = str(offer.get("version") or "").strip()
    if not SAFE_VERSION_RE.fullmatch(version) or parse_semver(version) is None:
        raise UpdateGateError(400, "offer_invalid", "报价版本号无效")
    if channel == "stable" and is_prerelease(version):
        raise UpdateGateError(400, "manifest_untrusted", "正式通道清单指向预发布版本，已拒绝")
    if arch not in ARCHES:
        raise UpdateGateError(400, "unsupported_arch", f"不支持的架构：{arch}")
    url = str(offer.get("url") or trusted_download_url(version, arch))
    expected_url = trusted_download_url(version, arch)
    if url != expected_url:
        raise UpdateGateError(400, "manifest_untrusted", "更新来源不是固定仓库的受信资产地址")
    if str(offer.get("repository") or REPO) != REPO:
        raise UpdateGateError(400, "manifest_untrusted", "更新来源跨仓库，已拒绝")
    sha256 = str(offer.get("sha256") or "").strip().lower()
    if not SHA256_RE.fullmatch(sha256):
        raise UpdateGateError(400, "manifest_untrusted", "更新摘要格式无效")
    signature = str(offer.get("signature") or "").strip()
    if signature:
        validate_signature(signature, version, arch)
    elif offer.get("requireSignature"):
        raise UpdateGateError(400, "manifest_untrusted", "更新清单缺少签名")
    if current_version:
        cmp = compare_semver(version, current_version)
        if cmp < 0:
            raise UpdateGateError(409, "downgrade_blocked", f"不允许降级安装（{version} < {current_version}）")
        if cmp == 0:
            raise UpdateGateError(409, "already_current", "当前已是该版本")
    name = installer_name(version, arch)
    return {
        "version": version,
        "notes": str(offer.get("notes") or ""),
        "sha256": sha256,
        "url": url,
        "signature": signature,
        "channel": channel,
        "arch": arch,
        "repository": REPO,
        "assetName": name,
    }


def validate_signature(signature: str, version: str, arch: str = "x64") -> None:
    """Tauri signer stores `file:<name>` in the third line of the base64 payload.

    Mirrors the Rust check: the signed filename must match the expected installer asset so a
    feed cannot replay a validly signed installer for another version/architecture.
    """
    try:
        raw = base64.b64decode(signature, validate=True).decode("utf-8")
    except Exception:
        raise UpdateGateError(400, "signature_invalid", "更新签名格式无效") from None
    lines = raw.splitlines()
    expected = installer_name(version, arch)
    if len(lines) < 3 or not lines[2].startswith(f"trusted comment:") or f"\tfile:{expected}" not in lines[2]:
        raise UpdateGateError(400, "signature_mismatch", "签名文件名与目标安装包不匹配")


def _manifest_to_offer(manifest: Any, *, channel: str, arch: str) -> dict:
    if not isinstance(manifest, dict):
        raise UpdateGateError(502, "manifest_untrusted", "更新清单不是有效的 JSON 对象")
    version = normalize_version(str(manifest.get("version") or ""))
    if not version:
        raise UpdateGateError(502, "manifest_untrusted", "更新清单缺少有效版本号")
    if channel == "stable" and is_prerelease(version):
        raise UpdateGateError(502, "manifest_untrusted", "正式通道清单指向预发布版本，已拒绝")
    platform_key = "windows-x86_64" if arch == "x64" else "windows-aarch64"
    platforms = manifest.get("platforms")
    if not isinstance(platforms, dict) or not isinstance(platforms.get(platform_key), dict):
        raise UpdateGateError(502, "manifest_untrusted", f"更新清单缺少 {platform_key} 资产")
    platform = platforms[platform_key]
    digest, rest = extract_digest(manifest.get("notes"))
    signature = str(platform.get("signature") or "")
    url = str(platform.get("url") or "")
    expected = trusted_download_url(version, arch)
    if url != expected:
        raise UpdateGateError(502, "manifest_untrusted", "更新清单资产地址不在固定仓库受信路径下")
    if not SHA256_RE.fullmatch(digest.lower()):
        raise UpdateGateError(502, "manifest_untrusted", "更新清单缺少有效摘要")
    validate_signature(signature, version, arch)
    return {
        "version": version,
        "notes": rest,
        "sha256": digest.lower(),
        "url": url,
        "signature": signature,
        "channel": channel,
        "arch": arch,
        "repository": REPO,
        "assetName": installer_name(version, arch),
    }


# ---------------------------------------------------------------------------
# Endpoint / capability / cache
# ---------------------------------------------------------------------------

def api_base(settings: Any = None) -> str:
    if settings is not None:
        base = getattr(settings, "github_api_base", "") or ""
        if getattr(settings, "github_allow_local_stub", False) and base.startswith("http://127.0.0.1"):
            return base.rstrip("/")
    return "https://api.github.com"


def releases_api(settings: Any = None) -> str:
    base = api_base(settings)
    if base == "https://api.github.com":
        return f"{base}/repos/{REPO}/releases"
    return f"{base}/repos/{REPO}/releases"


def _trusted_page_link(link_header: str, settings: Any = None) -> str | None:
    """Return the next page URL only when it points at the pinned repository releases API."""
    for part in (link_header or "").split(","):
        if 'rel="next"' not in part and "rel=next" not in part:
            continue
        m = re.search(r"<([^>]+)>", part)
        if not m:
            return None
        url = m.group(1)
        prefix = releases_api(settings) + "?"
        if not url.startswith(prefix):
            return None
        return url
    return None


def _aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return iso(_aware(dt).replace(tzinfo=None))


def _retry_info(headers: httpx.Headers, body_text: str, now: datetime) -> dict:
    out: dict[str, Any] = {}
    raw = headers.get("retry-after")
    if raw:
        try:
            secs = max(0, int(raw.strip()))
            out["retryAfter"] = secs
            out["retryAt"] = iso(now + timedelta(seconds=secs))
        except ValueError:
            pass
    reset = headers.get("x-ratelimit-reset")
    if reset and reset.strip().isdigit():
        ts = int(reset.strip())
        at = datetime.fromtimestamp(ts, tz=timezone.utc)
        out.setdefault("retryAt", at.strftime("%Y-%m-%dT%H:%M:%SZ"))
        out.setdefault("retryAfter", max(0, int(ts - now.timestamp())))
    if not out:
        m = re.search(r"retry after (\d+)", body_text or "", re.I)
        if m:
            secs = int(m.group(1))
            out["retryAfter"] = secs
            out["retryAt"] = iso(now + timedelta(seconds=secs))
    return out


def classify_http_error(status: int, headers: httpx.Headers, body_text: str, channel: str,
                        now: datetime) -> dict:
    remaining = headers.get("x-ratelimit-remaining")
    lowered = (body_text or "").lower()
    if status == 404 and channel == "stable":
        return {"code": "stable_manifest_missing", "message": "当前没有可用的正式版清单"}
    if status == 404:
        return {"code": "not_found", "message": "未找到正式发布记录或清单（404）"}
    if status == 429:
        out = {"code": "rate_limited", "message": "GitHub API 限流（429），请稍后重试"}
        out.update(_retry_info(headers, body_text, now))
        return out
    if status == 403:
        if remaining == "0" or "rate limit" in lowered:
            out = {"code": "rate_limited", "message": "GitHub API 配额已用尽（403 限流）"}
            out.update(_retry_info(headers, body_text, now))
            return out
        return {"code": "forbidden", "message": "GitHub 拒绝访问（403，权限或访问策略限制）"}
    if status == 401:
        return {"code": "unauthorized", "message": "更新源要求认证（401）；本应用不会借用用户 GitHub 登录"}
    if status >= 500:
        return {"code": "server_error", "message": f"GitHub 服务暂时不可用（HTTP {status}），请稍后重试"}
    return {"code": "http_error", "message": f"更新源返回异常状态（HTTP {status}）"}


def classify_exception(exc: Exception) -> dict:
    # Error strings may contain proxy userinfo, signed CDN query tokens, paths,
    # or other sensitive request context. Inspect internally; return only labels.
    causes: list[BaseException] = []
    cursor: BaseException | None = exc
    while cursor is not None and cursor not in causes and len(causes) < 8:
        causes.append(cursor)
        cursor = cursor.__cause__ or cursor.__context__
    description = " ".join(str(item).lower() for item in causes)
    if any(isinstance(item, ssl.SSLError) for item in causes) or any(
        k in description for k in ("certificate", "ssl:", "ssl error", "tls", "handshake", "cert_verify")
    ):
        return {"code": "tls_error", "message": "更新服务 TLS 证书或握手校验失败，已中止",
                "phase": "tls"}
    if isinstance(exc, httpx.ProxyError):
        return {"code": "proxy_error", "message": "代理连接失败，请检查系统代理配置", "phase": "proxy"}
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        phase = ("connect" if isinstance(exc, httpx.ConnectTimeout)
                 else "read" if isinstance(exc, httpx.ReadTimeout)
                 else "write" if isinstance(exc, httpx.WriteTimeout)
                 else "pool" if isinstance(exc, httpx.PoolTimeout) else "deadline")
        return {"code": "timeout", "message": "连接更新服务超时，请检查网络后重试", "phase": phase}
    if isinstance(exc, httpx.ConnectError):
        if any(isinstance(item, socket.gaierror) for item in causes) or any(
            k in description for k in ("name or service", "getaddrinfo", "nodename", "name resolution")
        ):
            return {"code": "dns_error", "message": "无法解析更新服务域名（DNS 失败），请检查网络", "phase": "dns"}
        return {"code": "network_error", "message": "无法连接更新服务，请检查网络", "phase": "connect"}
    if isinstance(exc, (httpx.ReadError, httpx.RemoteProtocolError)):
        return {"code": "network_error", "message": "更新服务响应连接中断，请稍后重试", "phase": "read"}
    if isinstance(exc, httpx.HTTPError):
        return {"code": "network_error", "message": "更新请求失败，请稍后重试", "phase": "transport"}
    return {"code": "network_error", "message": "更新检查失败", "phase": "unknown"}


def channel_capability(settings: Any, arch: str = "x64") -> dict:
    key = (getattr(settings, "updater_public_key", "") or "").strip()
    installed = bool(getattr(settings, "update_installed", False))
    supported = bool(key) and installed and arch in ARCHES
    if supported:
        reason = ""
    elif not key:
        reason = "此构建未内置更新公钥，仅提供可信 Release 页面"
    elif not installed:
        reason = "当前不是已安装的桌面构建，仅提供可信 Release 页面"
    else:
        reason = f"不支持当前架构（{arch}）"
    return {
        "supported": supported,
        "publicKeyConfigured": bool(key),
        "installed": installed,
        "arch": arch,
        "reason": reason,
        "releasePage": RELEASES_HTML,
    }


def _setting_get(row: Any, default: Any) -> Any:
    value = getattr(row, "value", None) if row is not None else None
    if isinstance(value, dict) and "value" in value:
        value = value["value"]
    return default if value is None else value


async def _get_setting(db: Any, key: str, default: Any) -> Any:
    from ..models import AppSetting

    return _setting_get(await db.get(AppSetting, key), default)


async def _put_setting(db: Any, key: str, value: Any) -> None:
    from ..models import AppSetting

    row = await db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value
        row.updated_at = utcnow()
    await db.commit()


def _make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=httpx.Timeout(ATTEMPT_SECONDS), follow_redirects=False,
                             trust_env=False)


def _make_proxy_client(proxy: str) -> httpx.AsyncClient:
    # Explicit proxy transport only; never inherit SSL_CERT_FILE/SSL_CERT_DIR or
    # arbitrary environmental transport settings. TLS verification remains on.
    return httpx.AsyncClient(proxy=proxy, timeout=httpx.Timeout(ATTEMPT_SECONDS),
                             follow_redirects=False, trust_env=False)


def _system_proxy(url: httpx.URL) -> str | None:
    """Owner opted in to OS/standard HTTPS_PROXY configuration (including NO_PROXY).

    urllib discovers Windows registry or environment configuration. PAC,
    unsupported SOCKS, or malformed proxy endpoints are not silently evaluated.
    This function never sends proxy credentials to an application endpoint.
    """
    proxies = getproxies()
    if proxy_bypass(url.host):
        return None
    raw = proxies.get(url.scheme) or proxies.get("all")
    if not raw:
        return None
    try:
        parsed = httpx.URL(raw if "://" in raw else "http://" + raw)
        if (parsed.scheme not in ("http", "https") or not parsed.host
                or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            raise ValueError
        return str(parsed)
    except (ValueError, httpx.InvalidURL):
        raise UpdateGateError(400, "proxy_config_invalid",
                              "系统代理配置无效或协议不受支持；请配置 HTTP/HTTPS 代理或选择直接连接") from None


class UpdateNetwork:
    """Short-lived, fixed-destination update transport; all attempts share one wall deadline."""

    def __init__(self, mode: str, transport: httpx.AsyncBaseTransport | None = None):
        self.mode = mode
        self.transport = transport
        self.deadline = time.monotonic() + NETWORK_DEADLINE_SECONDS
        self.attempts: list[dict] = []
        self.clients: dict[str | None, httpx.AsyncClient] = {}
        self.routes: dict[str, str | None] = {}
        self.stack = AsyncExitStack()

    async def __aenter__(self):
        await self.stack.__aenter__()
        return self

    async def __aexit__(self, *exc):
        return await self.stack.__aexit__(*exc)

    def remaining(self) -> float:
        return self.deadline - time.monotonic()

    async def _client(self, proxy: str | None) -> httpx.AsyncClient:
        if proxy not in self.clients:
            if self.transport is not None:
                client = httpx.AsyncClient(transport=self.transport, timeout=httpx.Timeout(ATTEMPT_SECONDS),
                                           follow_redirects=False, trust_env=False)
            else:
                try:
                    client = _make_proxy_client(proxy) if proxy else _make_client()
                except (ValueError, httpx.InvalidURL) as exc:
                    if proxy:
                        raise UpdateGateError(400, "proxy_config_invalid", "已配置代理无法建立受支持的连接") from None
                    raise exc
            self.clients[proxy] = await self.stack.enter_async_context(client)
        return self.clients[proxy]

    async def get(self, url: str | httpx.URL, *, headers: dict, follow_redirects: bool = False) -> httpx.Response:
        target = httpx.URL(url)
        # Never expose CDN signed query parameters, proxy endpoints, or URLs in diagnostics.
        stage = "release_list" if target.host == "api.github.com" or target.host == "127.0.0.1" else (
            "manifest_cdn" if target.host == "release-assets.githubusercontent.com" else "manifest")
        host_key = target.scheme + "://" + target.host
        for number in range(1, NETWORK_ATTEMPTS + 1):
            start = time.monotonic()
            record = {"stage": stage, "attempt": number, "route": "unresolved" if self.mode == "system" else "direct"}
            response = None
            try:
                remaining = self.remaining()
                if remaining <= 0:
                    raise TimeoutError
                async with asyncio.timeout(min(remaining, ATTEMPT_SECONDS)):
                    proxy = None
                    if self.mode == "system" and target.host != "127.0.0.1":
                        if host_key not in self.routes:
                            self.routes[host_key] = await asyncio.to_thread(_system_proxy, target)
                        proxy = self.routes[host_key]
                    record["route"] = "proxy" if proxy else "direct"
                    client = await self._client(proxy)
                    response = await client.get(target, headers=headers, follow_redirects=False)
                record.update({"status": response.status_code,
                               "result": "http" if response.status_code >= 400 else "response"})
                retry = (response.status_code in (500, 502, 503, 504) and
                         not response.headers.get("retry-after"))
            except UpdateGateError as exc:
                record.update({"result": exc.code, "phase": "proxy"})
                retry = False
                failure = exc
            except Exception as exc:  # noqa: BLE001
                classified = classify_exception(exc)
                record.update({"result": classified["code"], "phase": classified["phase"]})
                retry = classified["code"] in ("timeout", "dns_error", "network_error") and classified["phase"] != "unknown"
                failure = exc
            finally:
                record["elapsedMs"] = max(0, int((time.monotonic() - start) * 1000))
                self.attempts.append(record)
            if retry and number < NETWORK_ATTEMPTS and self.remaining() > RETRY_DELAY_SECONDS:
                await asyncio.sleep(RETRY_DELAY_SECONDS)
                continue
            if response is not None:
                return response
            raise failure
        raise AssertionError("unreachable")


async def _get_manifest(client: UpdateNetwork, source: str, headers: dict) -> httpx.Response:
    """GitHub redirects release assets. Follow only its canonical manifest and asset CDN."""
    url = httpx.URL(source)
    for hop in range(3):
        response = await client.get(url, headers=headers, follow_redirects=False)
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get("location", "")
        try:
            target = url.join(location)
        except (ValueError, httpx.InvalidURL):
            raise UpdateGateError(502, "manifest_untrusted", "更新清单重定向格式无效，已拒绝") from None
        tagged = re.fullmatch(rf"/{re.escape(REPO)}/releases/download/v([^/]+)/latest\.json", target.path)
        same_manifest = (str(url) == STABLE_MANIFEST_URL and target.host == "github.com"
                         and tagged and SAFE_VERSION_RE.fullmatch(tagged[1]) and not target.query)
        asset_cdn = (url.host == "github.com" and target.host == "release-assets.githubusercontent.com"
                     and target.path.startswith("/github-production-release-asset/"))
        if (not location or hop == 2 or target.scheme != "https" or target.port not in (None, 443)
                or target.userinfo or target.fragment or not (same_manifest or asset_cdn)):
            raise UpdateGateError(502, "manifest_untrusted", "更新清单重定向超出受信来源，已拒绝")
        url = target
    raise AssertionError("unreachable")


def offer_digest(offer: dict) -> str:
    keys = ("version", "sha256", "url", "signature", "channel", "arch", "repository")
    raw = json.dumps({k: offer.get(k, "") for k in keys}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------

async def current_state(db: Any) -> dict:
    return await _get_setting(db, STATE_SETTING, {"state": "idle", "history": []})


async def transition(db: Any, event: str, detail: dict | None = None) -> dict:
    record = await current_state(db)
    current = str(record.get("state") or "idle")
    if event not in STATES:
        raise UpdateGateError(400, "invalid_state_event", f"未知的更新状态事件：{event}")
    if event not in TRANSITIONS.get(current, set()):
        raise UpdateGateError(409, "invalid_transition", f"不允许从 {current} 进入 {event}")
    history = list(record.get("history") or [])
    entry = {"from": current, "to": event, "at": iso(utcnow())}
    if detail:
        entry["detail"] = detail
    history = (history + [entry])[-20:]
    record = {"state": event, "history": history, "detail": detail or {}}
    await _put_setting(db, STATE_SETTING, record)
    return record


# ---------------------------------------------------------------------------
# Check flow
# ---------------------------------------------------------------------------

async def _fetch_release_pages(client: UpdateNetwork, settings: Any, channel: str,
                               now: datetime) -> tuple[list[dict], dict | None]:
    """Collect preview releases across trusted pages. Returns (releases, error)."""
    url: str | None = releases_api(settings) + "?per_page=30&page=1"
    releases: list[dict] = []
    seen: set[str] = set()
    for _ in range(MAX_PAGES):
        if not url or url in seen:
            break
        seen.add(url)
        try:
            resp = await client.get(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "QuotaForge"})
        except UpdateGateError as exc:
            return releases, exc.as_dict()
        except Exception as exc:  # noqa: BLE001
            return releases, classify_exception(exc)
        if resp.status_code != 200:
            body = ""
            try:
                body = resp.text
            except Exception:
                pass
            return releases, classify_http_error(resp.status_code, resp.headers, body, channel, now)
        try:
            items = resp.json()
        except ValueError:
            return releases, {"code": "invalid_response", "message": "GitHub API 返回了无法解析的内容"}
        if not isinstance(items, list):
            return releases, {"code": "invalid_response", "message": "GitHub API 返回结构异常"}
        releases.extend(x for x in items if isinstance(x, dict))
        nxt = _trusted_page_link(resp.headers.get("link", ""), settings)
        if not nxt or len(releases) >= 100:
            break
        url = nxt
    return releases, None


def _select_preview(releases: list[dict], current_version: str, arch: str) -> dict | None:
    best: tuple[str, dict] | None = None
    for repo in releases:
        if repo.get("draft") is True:
            continue
        tag = str(repo.get("tag_name") or "")
        if not tag.startswith("v"):
            continue
        version = normalize_version(tag)
        if not version:
            continue
        if repo.get("prerelease") is True and not is_prerelease(version):
            continue
        assets = repo.get("assets")
        if not isinstance(assets, list):
            continue
        names = {str(a.get("name") or "") for a in assets if isinstance(a, dict)}
        if "latest.json" not in names or installer_name(version, arch) not in names:
            continue
        if compare_semver(version, current_version) <= 0:
            continue
        if best is None or compare_semver(version, best[0]) > 0:
            best = (version, {"version": version, "tag": tag})
    return best[1] if best else None


async def check_update(db: Any, *, channel: str, current_version: str, arch: str = "x64",
                       settings: Any = None, transport: httpx.AsyncBaseTransport | None = None,
                       now: datetime | None = None, dry_state: bool = False,
                       network_mode: str = "direct") -> dict:
    if network_mode not in NETWORK_MODES:
        raise UpdateGateError(400, "invalid_network_mode", "网络方式只能是 direct 或 system")
    if channel not in CHANNELS:
        raise UpdateGateError(400, "invalid_channel", "更新通道只能是 stable 或 preview")
    if arch not in ARCHES:
        raise UpdateGateError(400, "unsupported_arch", f"不支持的架构：{arch}")
    if parse_semver(current_version) is None:
        raise UpdateGateError(500, "invalid_current_version", "当前版本号不是有效 SemVer")
    now = _aware(now or utcnow())
    capability = channel_capability(settings, arch)
    cache_all: dict = await _get_setting(db, CACHE_SETTING, {})
    cache_key = f"{REPO}:{channel}:{arch}"
    # Copy the SQLAlchemy JSON value: in-place mutation may never flush.
    cache_all = dict(cache_all) if isinstance(cache_all, dict) else {}
    cached = cache_all.get(cache_key)
    if not isinstance(cached, dict):
        cached = None
    state_rec = await current_state(db)
    prev_state = str(state_rec.get("state") or "idle")
    if not dry_state:
        # Invalidate any earlier online proof before this request starts. A
        # failure, cancellation or another channel check cannot authorize an
        # offline install from the old display cache.
        if cached:
            cache_all[cache_key] = {**cached, "online": False}
            await _put_setting(db, CACHE_SETTING, cache_all)
        if prev_state in ("idle", "ready", "current", "available", "error", "recovery"):
            try:
                await transition(db, "checking")
            except UpdateGateError:
                pass
        elif prev_state not in ("checking",):
            # Explicit check from other states still refreshes the offer; reset state history.
            await _put_setting(db, STATE_SETTING, {
                "state": "checking", "history": (list(state_rec.get("history") or []) + [
                    {"from": prev_state, "to": "checking", "at": iso(now)}])[-20:], "detail": {}})

    headers = {"Accept": "application/vnd.github+json", "User-Agent": "QuotaForge"}
    client = UpdateNetwork(network_mode, transport)
    result: dict[str, Any] = {
        "network": {"mode": network_mode, "deadlineSeconds": NETWORK_DEADLINE_SECONDS,
                    "attempts": client.attempts},
        "state": "error",
        "channel": channel,
        "arch": arch,
        "currentVersion": current_version,
        "offer": None,
        "error": None,
        "cache": {"etag": cached.get("etag") if cached else None,
                  "checkedAt": cached.get("checkedAt") if cached else None,
                  "notModified": False, "stale": False},
        "source": {"repository": REPO, "manifestUrl": STABLE_MANIFEST_URL if channel == "stable" else releases_api(settings)},
        "observedAt": _iso(now),
        "install": capability,
        "notice": "",
    }

    def finish_error(error: dict) -> dict:
        if error.get("code") in ("manifest_untrusted", "signature_invalid", "signature_mismatch") and client.attempts:
            client.attempts[-1].update(result=error["code"], phase="security")
        result["state"] = "error"
        result["error"] = error
        result["offer"] = None
        if cached and isinstance(cached, dict):
            result["cache"]["stale"] = True
            result["cache"]["cachedVersion"] = cached.get("version")
        result["install"] = {
            **capability, "installAllowed": False,
            "reason": capability["reason"] if not capability["supported"]
            else "离线或检查失败时不允许安装，仅可显示过期缓存",
        }
        return result

    async def fetch_manifest(url: str, use_etag: bool) -> tuple[dict | None, dict | None, bool]:
        hdrs = dict(headers)
        if use_etag and cached and cached.get("manifestUrl") == url and cached.get("etag"):
            hdrs["If-None-Match"] = str(cached["etag"])
        try:
            resp = await _get_manifest(client, url, hdrs)
        except UpdateGateError as exc:
            return None, {"code": exc.code, "message": exc.message}, False
        except Exception as exc:  # noqa: BLE001
            return None, classify_exception(exc), False
        if resp.status_code == 304:
            if cached and cached.get("manifestUrl") == url:
                return None, None, True
            return None, {"code": "cache_missing", "message": "收到 304 但本地没有可用缓存，请重试"}, False
        if resp.status_code != 200:
            body = ""
            try:
                body = resp.text
            except Exception:
                pass
            return None, classify_http_error(resp.status_code, resp.headers, body, channel, now), False
        try:
            manifest = resp.json()
        except ValueError:
            return None, {"code": "manifest_untrusted", "message": "更新清单不是有效的 JSON"}, False
        try:
            offer = _manifest_to_offer(manifest, channel=channel, arch=arch)
        except UpdateGateError as exc:
            return None, {"code": exc.code, "message": exc.message}, False
        return {"offer": offer, "etag": resp.headers.get("etag")}, None, False

    async with client:
        manifest_url = STABLE_MANIFEST_URL
        if channel == "preview":
            releases, err = await _fetch_release_pages(client, settings, channel, now)
            if err:
                result = finish_error(err)
                return await _finalize(db, result, channel, capability, cached, cache_all, cache_key, dry_state)
            chosen = _select_preview(releases, current_version, arch)
            if chosen is None:
                result["state"] = "current"
                result["notice"] = "当前没有比已安装版本更高的可用预发布版本"
                await _finalize(db, result, channel, capability, cached, cache_all, cache_key, dry_state)
                return result
            manifest_url = f"{DOWNLOAD_PREFIX}v{chosen['version']}/latest.json"
        result["source"]["manifestUrl"] = manifest_url
        payload, err, not_modified = await fetch_manifest(manifest_url, use_etag=True)
        if err:
            result = finish_error(err)
            return await _finalize(db, result, channel, capability, cached, cache_all, cache_key, dry_state)
        if not_modified:
            cached_offer = dict(cached.get("offer") or {})
            try:
                offer = validate_offer(cached_offer, channel=channel, arch=arch)
            except UpdateGateError as exc:
                result = finish_error({"code": exc.code, "message": exc.message})
                return await _finalize(db, result, channel, capability, cached, cache_all, cache_key, dry_state)
            result["cache"]["notModified"] = True
            result["cache"]["checkedAt"] = cached.get("checkedAt")
            result["offer"] = offer
        else:
            assert payload is not None
            try:
                offer = validate_offer(payload["offer"], channel=channel, arch=arch)
            except UpdateGateError as exc:
                result = finish_error({"code": exc.code, "message": exc.message})
                return await _finalize(db, result, channel, capability, cached, cache_all, cache_key, dry_state)
            etag = payload.get("etag")
            cache_all[cache_key] = {
                "etag": etag,
                "version": offer["version"],
                "offer": offer,
                "manifestUrl": manifest_url,
                "checkedAt": _iso(now),
                "repository": REPO,
                "channel": channel,
                "arch": arch,
            }
            result["cache"]["etag"] = etag
            result["cache"]["checkedAt"] = _iso(now)
            result["offer"] = offer

        assert result["offer"] is not None
        cmp = compare_semver(result["offer"]["version"], current_version)
        if cmp < 0:
            result = finish_error({"code": "downgrade_blocked",
                                   "message": f"检测到更低版本 {result['offer']['version']}，禁止降级"})
            return await _finalize(db, result, channel, capability, cached, cache_all, cache_key, dry_state)
        if cmp == 0:
            result["state"] = "current"
            result["offer"] = None
            result["notice"] = "已是最新版本"
        else:
            result["state"] = "available"
            stale = True
            if result["cache"].get("checkedAt"):
                try:
                    at = _aware(datetime.fromisoformat(str(result["cache"]["checkedAt"]).replace("Z", "+00:00")))
                    stale = (now - at).total_seconds() > STALE_AFTER_SECONDS
                except ValueError:
                    pass
            result["cache"]["stale"] = stale
        install_allowed = bool(capability["supported"] and result["state"] == "available"
                               and not result["cache"]["stale"])
        if not capability["supported"]:
            reason = capability["reason"]
        elif result["state"] != "available":
            reason = "当前没有可安装的新版本"
        elif result["cache"]["stale"]:
            reason = "缓存过期，请重新检查后再确认安装"
        else:
            reason = ""
        result["install"] = {**capability, "installAllowed": install_allowed, "reason": reason}
        if not dry_state:
            cache_all = {**cache_all, cache_key: {
                **cache_all[cache_key], "online": result["state"] == "available" and not result["cache"]["stale"],
            }}
            await _put_setting(db, CACHE_SETTING, cache_all)
        return await _finalize(db, result, channel, capability, cached, cache_all, cache_key, dry_state)


async def _finalize(db: Any, result: dict, channel: str, capability: dict, cached: Any,
                    cache_all: dict, cache_key: str, dry_state: bool) -> dict:
    if dry_state:
        return result
    state = result["state"]
    if state in ("available", "current", "error"):
        record = await current_state(db)
        detail = {"error": result.get("error")} if state == "error" else {}
        if state == "available" and result["offer"]:
            detail = {"digest": offer_digest(result["offer"]), "channel": channel, "arch": result["arch"]}
        if record.get("state") == "checking":
            await transition(db, state, detail)
        else:
            await _put_setting(db, STATE_SETTING, {
                "state": state,
                "history": (list(record.get("history") or []) + [
                    {"from": record.get("state"), "to": state, "at": result["observedAt"]}])[-20:],
                "detail": detail,
            })
    return result


# ---------------------------------------------------------------------------
# Confirmation + install verification
# ---------------------------------------------------------------------------

async def confirm_offer(db: Any, *, channel: str, offer: dict, current_version: str,
                        arch: str = "x64", settings: Any = None) -> dict:
    capability = channel_capability(settings, arch)
    if not capability["supported"]:
        raise UpdateGateError(409, "install_unsupported", capability["reason"])
    normalized = validate_offer(offer, channel=channel, arch=arch, current_version=current_version)
    record = await current_state(db)
    if record.get("state") not in ("available", "confirmed"):
        raise UpdateGateError(409, "offer_not_checked", "请先成功在线检查更新，再确认安装")
    if channel == "stable" and is_prerelease(normalized["version"]):
        raise UpdateGateError(400, "manifest_untrusted", "正式通道不允许预发布版本")
    cache_all: dict = await _get_setting(db, CACHE_SETTING, {})
    cached = cache_all.get(f"{REPO}:{channel}:{arch}") if isinstance(cache_all, dict) else None
    if not cached or cached.get("online") is not True or not isinstance(cached.get("offer"), dict):
        raise UpdateGateError(409, "offer_not_checked", "请先检查更新，再确认安装")
    cached_offer = validate_offer(cached["offer"], channel=channel, arch=arch)
    if offer_digest(cached_offer) != offer_digest(normalized):
        raise UpdateGateError(409, "offer_changed", "报价、版本、摘要或来源已变化，请重新检查并确认")
    checked_at = str(cached.get("checkedAt") or "")
    try:
        at = _aware(datetime.fromisoformat(checked_at.replace("Z", "+00:00")))
        if (_aware(utcnow()) - at).total_seconds() > STALE_AFTER_SECONDS:
            raise UpdateGateError(409, "offer_stale", "更新信息已过期，请重新检查")
    except ValueError:
        raise UpdateGateError(409, "offer_stale", "更新检查时间无效，请重新检查") from None
    record = await current_state(db)
    proof = {"digest": offer_digest(normalized), "channel": channel, "arch": arch}
    if record.get("detail") != proof or record.get("state") not in ("available", "confirmed"):
        raise UpdateGateError(409, "offer_not_checked", "当前报价不是最近一次成功在线检查的结果")
    if record.get("state") == "available":
        await transition(db, "confirmed", proof)
    confirmation = {
        "confirmationId": hashlib.sha256(
            f"{offer_digest(normalized)}:{_iso(utcnow())}".encode()).hexdigest()[:24],
        "digest": offer_digest(normalized),
        "offer": normalized,
        "confirmedAt": _iso(utcnow()),
    }
    await _put_setting(db, CONFIRM_SETTING, confirmation)
    return {"confirmation": confirmation, "state": (await current_state(db)).get("state")}


async def verify_before_install(db: Any, *, channel: str, offer: dict, confirmation_id: str,
                                current_version: str, arch: str = "x64", settings: Any = None) -> dict:
    capability = channel_capability(settings, arch)
    if not capability["supported"]:
        return {"allowed": False, "code": "install_unsupported", "message": capability["reason"]}
    try:
        normalized = validate_offer(offer, channel=channel, arch=arch, current_version=current_version)
    except UpdateGateError as exc:
        return {"allowed": False, "code": exc.code, "message": exc.message}
    record = await current_state(db)
    if record.get("state") != "confirmed":
        return {"allowed": False, "code": "offer_not_checked", "message": "请先成功在线检查并确认当前更新"}
    stored: dict = await _get_setting(db, CONFIRM_SETTING, {})
    if not stored or stored.get("confirmationId") != confirmation_id:
        return {"allowed": False, "code": "not_confirmed", "message": "安装前必须由用户显式确认当前报价"}
    if stored.get("digest") != offer_digest(normalized):
        return {"allowed": False, "code": "offer_changed", "message": "报价、版本、摘要或来源已变化，请重新确认"}
    if record.get("detail") != {"digest": offer_digest(normalized), "channel": channel, "arch": arch}:
        return {"allowed": False, "code": "offer_not_checked", "message": "当前报价不是最近一次成功在线检查的结果"}
    cache_all: dict = await _get_setting(db, CACHE_SETTING, {})
    cached = cache_all.get(f"{REPO}:{channel}:{arch}") if isinstance(cache_all, dict) else None
    if not cached or cached.get("online") is not True or not isinstance(cached.get("offer"), dict):
        return {"allowed": False, "code": "offer_not_checked", "message": "缺少有效的检查记录，请重新检查"}
    if offer_digest(validate_offer(cached["offer"], channel=channel, arch=arch)) != offer_digest(normalized):
        return {"allowed": False, "code": "offer_changed", "message": "报价与最近一次检查结果不一致，请重新检查"}
    try:
        at = _aware(datetime.fromisoformat(str(cached.get("checkedAt") or "").replace("Z", "+00:00")))
        if (_aware(utcnow()) - at).total_seconds() > STALE_AFTER_SECONDS:
            return {"allowed": False, "code": "offer_stale", "message": "更新信息已过期，请重新检查"}
    except ValueError:
        return {"allowed": False, "code": "offer_stale", "message": "更新检查时间无效，请重新检查"}
    return {"allowed": True, "digest": offer_digest(normalized), "message": "确认有效，可进入下载与验签阶段"}


# ---------------------------------------------------------------------------
# Database backup, restore verification, post-update health
# ---------------------------------------------------------------------------

async def database_fingerprint(db: Any) -> dict:
    from sqlalchemy import func, select

    from ..models import (
        Account, BudgetPolicy, ConnectorRecord, Project, Provider, QuotaBlock, Task, Team,
        UsagePosting,
    )

    async def count(model: Any) -> int:
        try:
            return int(await db.scalar(select(func.count()).select_from(model)) or 0)
        except Exception:
            return -1

    def _surface(providers: list, accounts: list, connectors: list) -> tuple[str, int]:
        raw = json.dumps({
            "providers": [[p.id, p.kind, bool(p.enabled), bool(p.is_mock)] for p in providers],
            "accounts": [[a.id, a.provider_id, a.status, a.auth_mode] for a in accounts],
            "connectors": [[c.kind, c.status, c.auth_mode] for c in connectors],
        }, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode()).hexdigest(), len(providers) + len(accounts) + len(connectors)

    try:
        providers = (await db.execute(select(Provider).order_by(Provider.id))).scalars().all()
        accounts = (await db.execute(select(Account).order_by(Account.id))).scalars().all()
        connectors = (await db.execute(select(ConnectorRecord).order_by(ConnectorRecord.id))).scalars().all()
        surface_digest, surface_count = _surface(providers, accounts, connectors)
    except Exception:
        surface_digest, surface_count = "", -1
    ledger_total = 0.0
    ledger_count = 0
    try:
        row = (await db.execute(
            select(func.count(UsagePosting.id), func.coalesce(func.sum(UsagePosting.delta), 0.0))
        )).one()
        ledger_count, ledger_total = int(row[0] or 0), float(row[1] or 0.0)
    except Exception:
        pass
    return {
        "projects": await count(Project),
        "teams": await count(Team),
        "tasks": await count(Task),
        "accounts": await count(Account),
        "quotaBlocks": await count(QuotaBlock),
        "budgetPolicies": await count(BudgetPolicy),
        "authSurface": surface_count,
        "authDigest": surface_digest,
        "ledgerCount": ledger_count,
        "ledgerTotal": round(ledger_total, 6),
    }


def backup_before_update(data_dir: Path, db_path: Path, fingerprint: dict, *,
                         tag: str | None = None, now: datetime | None = None) -> dict:
    now = now or utcnow()
    tag = tag or now.strftime("%Y%m%dT%H%M%SZ")
    if not db_path.is_file():
        raise UpdateGateError(500, "db_missing", "找不到数据库文件，无法进行一致备份")
    backup_dir = data_dir / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"pre-update-{tag}.db"
    with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(backup_path)) as dst:
            src.backup(dst)
            check = dst.execute("PRAGMA quick_check").fetchone()
            if not check or check[0] != "ok":
                raise UpdateGateError(500, "backup_corrupt", "备份数据库完整性检查失败")
    manifest = {
        "kind": "pre-update-backup",
        "createdAt": iso(now),
        "tag": tag,
        "backupPath": str(backup_path),
        "fingerprint": fingerprint,
    }
    manifest_path = backup_dir / f"pre-update-{tag}.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "backupPath": str(backup_path),
        "manifestPath": str(manifest_path),
        "sizeBytes": backup_path.stat().st_size,
        "fingerprint": fingerprint,
        "verified": True,
        "createdAt": manifest["createdAt"],
    }


def verify_restore(backup_path: Path, manifest_path: Path) -> dict:
    checks: list[dict] = []
    if not backup_path.is_file() or not manifest_path.is_file():
        return {"ok": False, "checks": [{"name": "files_exist", "ok": False, "detail": "备份或清单缺失"}]}
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return {"ok": False, "checks": [{"name": "manifest_parse", "ok": False, "detail": "恢复清单无法解析"}]}
    expected = manifest.get("fingerprint") or {}
    with closing(sqlite3.connect(backup_path.as_uri() + "?mode=ro", uri=True)) as conn:
        check = conn.execute("PRAGMA quick_check").fetchone()
        checks.append({"name": "integrity", "ok": bool(check and check[0] == "ok"), "detail": "quick_check"})
        fk = conn.execute("PRAGMA foreign_key_check").fetchall()
        checks.append({"name": "foreign_keys", "ok": not fk, "detail": f"{len(fk)} 个外键异常"})
        for table, key in (("projects", "projects"), ("teams", "teams"), ("tasks", "tasks")):
            try:
                actual = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            except sqlite3.Error:
                actual = -1
            want = expected.get(key, actual)
            checks.append({"name": f"count_{key}", "ok": actual == want, "detail": f"备份={actual} 记录={want}"})
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "manifest": manifest}


async def post_update_health(db: Any, *, expected_version: str, app_version: str, pre: dict,
                             bind_host: str, bind_port: int, settings: Any) -> dict:
    """Post-install health checks: version, DB, data preservation, no grant expansion, unique port."""
    from sqlalchemy import text

    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("version", expected_version == app_version,
        f"期望 {expected_version}，实际 {app_version}")
    try:
        integrity = await db.scalar(text("PRAGMA integrity_check"))
        add("database", str(integrity).lower() == "ok", f"integrity_check={integrity}")
    except Exception as exc:  # noqa: BLE001
        add("database", False, f"数据库检查失败：{type(exc).__name__}")
    now_fp = await database_fingerprint(db)
    for key, label in (("projects", "项目"), ("teams", "团队"), ("tasks", "任务"), ("accounts", "账号")):
        before = int(pre.get(key, 0) or 0)
        after = int(now_fp.get(key, -1) or 0)
        add(f"preserve_{key}", after >= before if before >= 0 else False,
            f"{label} 更新前 {before}，更新后 {after}")
    ledger_before = float(pre.get("ledgerTotal", 0.0) or 0.0)
    ledger_after = float(now_fp.get("ledgerTotal", 0.0) or 0.0)
    add("preserve_ledger", ledger_after + 1e-9 >= ledger_before - 1e-6,
        f"账本合计更新前 {ledger_before}，更新后 {ledger_after}")
    prev_auth_digest = str(pre.get("authDigest") or "")
    prev_auth_count = int(pre.get("authSurface", 0) or 0)
    same_surface = (not prev_auth_digest) or (
        now_fp.get("authDigest") == prev_auth_digest and int(now_fp.get("authSurface", 0) or 0) <= prev_auth_count)
    add("no_grant_expansion", same_surface,
        "授权面未扩张" if same_surface else "检测到授权面变化（账号/连接器/启用状态），须人工核对")
    configured_host = getattr(settings, "host", "")
    configured_port = int(getattr(settings, "port", 0) or 0)
    add("single_port", bind_host == configured_host and int(bind_port) == configured_port,
        f"监听 {bind_host}:{bind_port}，配置 {configured_host}:{configured_port}")
    return {"ok": all(c["ok"] for c in checks), "checks": checks, "fingerprint": now_fp}
