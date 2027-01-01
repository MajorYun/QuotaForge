"""P1-06: GitHub OAuth/repository listing and verified repository import.

All GitHub traffic goes to a local HTTP stub (loopback) and clones use a local bare
repository, so the whole contract is verified offline without touching real accounts.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

import pytest

from app.config import get_settings
from app.services import connectors, github_import

TOKEN = "ghp_p01_github_token_1234567890abcdef"
OAUTH_TOKEN = "gho_p01_oauth_token_1234567890abcdef"


# ---------------------------------------------------------------------------
# Local GitHub API stub
# ---------------------------------------------------------------------------
class _GitHubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:  # noqa: D401 - silence test output
        return

    def _handle(self) -> None:
        stub: "GitHubStub" = self.server.stub  # type: ignore[attr-defined]
        parsed = urlsplit(self.path)
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else b""
        headers = {k.lower(): v for k, v in self.headers.items()}
        stub.requests.append(
            {"method": self.command, "path": parsed.path, "query": parsed.query, "headers": headers, "body": body}
        )
        fn = stub.routes.get((self.command.upper(), parsed.path))
        if fn is None:
            status, out_headers, payload = 404, {}, {"message": "Not Found"}
        else:
            try:
                status, out_headers, payload = fn(stub, parse_qs(parsed.query), headers, body)
            except Exception as exc:  # noqa: BLE001 - surface handler assertion failures
                stub.errors.append(repr(exc))
                status, out_headers, payload = 500, {}, {"message": f"stub handler error: {exc!r}"}
        if payload is None:
            raw = b""
        elif isinstance(payload, bytes):
            raw = payload
        elif isinstance(payload, str):
            raw = payload.encode("utf-8")
        else:
            raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        if not isinstance(payload, (bytes, type(None))) and not any(
            k.lower() == "content-type" for k in out_headers
        ):
            self.send_header("Content-Type", "application/json")
        for key, value in out_headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if raw:
            self.wfile.write(raw)

    do_GET = _handle
    do_POST = _handle


class GitHubStub:
    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.errors: list[str] = []
        self.routes: dict[tuple[str, str], Callable[..., tuple[int, dict[str, str], Any]]] = {}
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _GitHubHandler)
        self.httpd.stub = self  # type: ignore[attr-defined]
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._stopped = False

    def on(self, method: str, path: str, fn: Callable[..., tuple[int, dict[str, str], Any]]) -> None:
        self.routes[(method.upper(), path)] = fn

    def start(self) -> "GitHubStub":
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self.httpd.shutdown()
        self.httpd.server_close()

    def requests_to(self, method: str, path: str) -> list[dict[str, Any]]:
        return [r for r in self.requests if r["method"] == method.upper() and r["path"] == path]


@pytest.fixture
def stub():
    server = GitHubStub().start()
    yield server
    server.stop()


@pytest.fixture
def github_settings():
    settings = get_settings()
    keys = (
        "github_api_base",
        "github_oauth_base",
        "github_web_base",
        "github_allow_local_stub",
        "github_oauth_scope",
        "github_client_id",
        "github_client_secret_ref",
    )
    old = {k: getattr(settings, k) for k in keys}
    oauth_file = settings.data_dir / "github-oauth.json"
    try:
        oauth_file.unlink()
    except OSError:
        pass
    yield settings
    for key, value in old.items():
        setattr(settings, key, value)
    github_import.clear_caches()
    connectors._pending_github.clear()
    try:
        oauth_file.unlink()
    except OSError:
        pass


def _user_handler(login_getter: Callable[[], str] | None = None, expected_token: str = TOKEN):
    def handler(stub: GitHubStub, query: dict, headers: dict, body: bytes):
        assert headers.get("authorization") == f"Bearer {expected_token}"
        login = login_getter() if login_getter else "octo"
        scopes = getattr(stub, "scopes", "read:user, repo")
        extra = {"X-OAuth-Scopes": scopes} if scopes is not None else {}
        return 200, extra, {"login": login, "id": 1001, "name": "Octo Cat", "avatar_url": "https://avatars.local/octo"}

    return handler


def _repo(
    rid: int,
    full_name: str,
    *,
    private: bool = False,
    default_branch: str = "main",
    archived: bool = False,
    pull: bool = True,
    description: str = "",
    visibility: str | None = None,
) -> dict[str, Any]:
    return {
        "id": rid,
        "full_name": full_name,
        "private": private,
        "visibility": visibility or ("private" if private else "public"),
        "default_branch": default_branch,
        "archived": archived,
        "description": description,
        "permissions": {"pull": pull, "push": False, "admin": False},
        "fork": False,
    }


async def _authorize(client, token: str = TOKEN) -> None:
    response = await client.post("/api/connectors/github/authorize", json={"token": token})
    assert response.status_code == 200, response.text
    assert token not in response.text


def _detail_code(response) -> str:
    try:
        return response.json()["detail"]["code"]
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------------------
# Input validation / official origin guard / not connected
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_github_requires_connection_and_trusted_official_origins(client, github_settings, stub):
    for path in ("/api/connectors/github/account", "/api/connectors/github/repositories"):
        response = await client.get(path)
        assert response.status_code == 409, response.text
        assert _detail_code(response) == "github_not_connected"
    imported = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 5, "path": "never-created", "idempotencyKey": "unconnected-key"},
    )
    assert imported.status_code == 409 and _detail_code(imported) == "github_not_connected"
    assert not (get_settings().workspace_dir / "never-created").exists()

    # Connect a token, then point the base at non-official or loopback URLs without the test switch.
    await _authorize(client)
    github_settings.github_allow_local_stub = False
    for bad in (stub.base, "http://api.github.com", "https://api.github.com.evil.example", "https://github.com"):
        github_settings.github_api_base = bad
        response = await client.get("/api/connectors/github/repositories")
        assert response.status_code == 503, (bad, response.text)
        assert _detail_code(response) == "github_base_untrusted"
    github_settings.github_api_base = "https://api.github.com"
    github_settings.github_oauth_base = "https://github.com/login/oauth"
    with pytest.raises(github_import.GitHubError) as excinfo:
        github_import.oauth_base()
    assert excinfo.value.code == "github_base_untrusted"
    # A token pasted into a URL userinfo section is rejected too.
    github_settings.github_api_base = "https://user:pass@api.github.com"
    with pytest.raises(github_import.GitHubError):
        github_import.api_base()
    assert stub.requests_to("GET", "/user") == []


# ---------------------------------------------------------------------------
# OAuth (PKCE/state/expiry/cancel) against the local OAuth stub
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_github_oauth_flow_guards_and_token_exchange(client, github_settings, stub):
    github_settings.github_oauth_base = stub.base
    github_settings.github_api_base = stub.base
    github_settings.github_allow_local_stub = True
    unconfigured = await client.post("/api/connectors/github/oauth/start")
    assert unconfigured.status_code == 409

    first = await client.post(
        "/api/connectors/github/oauth/start",
        json={"client_id": "Iv1_testclient01", "client_secret": "s" * 32},
    )
    assert first.status_code == 200, first.text
    body = first.json()
    parsed = urlsplit(body["url"])
    assert body["url"].startswith(stub.base + "/login/oauth/authorize?")
    query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    assert query["client_id"] == "Iv1_testclient01"
    assert query["code_challenge_method"] == "S256" and len(query["code_challenge"]) >= 40
    assert query["scope"] == "read:user"
    assert query["redirect_uri"] == connectors.github_redirect()
    assert query["state"] in connectors._pending_github
    assert body["expires_in"] == 600

    # Wrong state is rejected.
    wrong = await client.get("/api/connectors/github/oauth/callback", params={"state": "nope", "code": "c"})
    assert wrong.status_code == 400 and _detail_code(wrong) == "github_oauth_state_invalid"

    # Expired state is rejected and consumed.
    expired = (await client.post("/api/connectors/github/oauth/start")).json()
    expired_state = parse_qs(urlsplit(expired["url"]).query)["state"][0]
    expiry, verifier = connectors._pending_github[expired_state]
    connectors._pending_github[expired_state] = (time.monotonic() - 5, verifier)
    stale = await client.get("/api/connectors/github/oauth/callback", params={"state": expired_state, "code": "c"})
    assert stale.status_code == 400 and _detail_code(stale) == "github_oauth_state_invalid"

    # Cancelled authorization is rejected and the state cannot be reused.
    cancelled = (await client.post("/api/connectors/github/oauth/start")).json()
    cancel_state = parse_qs(urlsplit(cancelled["url"]).query)["state"][0]
    cancel = await client.get(
        "/api/connectors/github/oauth/callback", params={"state": cancel_state, "error": "access_denied"}
    )
    assert cancel.status_code == 400 and _detail_code(cancel) == "github_oauth_cancelled"
    reuse_cancel = await client.get(
        "/api/connectors/github/oauth/callback", params={"state": cancel_state, "code": "c"}
    )
    assert reuse_cancel.status_code == 400 and _detail_code(reuse_cancel) == "github_oauth_state_invalid"

    # Successful exchange sends the PKCE verifier and saves the token into SecretStore.
    captured: dict[str, str] = {}

    def token_exchange(stub: GitHubStub, query: dict, headers: dict, body: bytes):
        form = {k: v[0] for k, v in parse_qs(body.decode("utf-8")).items()}
        captured.update(form)
        return 200, {}, {"access_token": OAUTH_TOKEN, "token_type": "bearer", "scope": "read:user"}

    stub.on("POST", "/login/oauth/access_token", token_exchange)
    stub.on("GET", "/user", _user_handler(expected_token=OAUTH_TOKEN))
    ok_start = (await client.post("/api/connectors/github/oauth/start")).json()
    ok_state = parse_qs(urlsplit(ok_start["url"]).query)["state"][0]
    verifier = connectors._pending_github[ok_state][1]
    callback = await client.get("/api/connectors/github/oauth/callback", params={"state": ok_state, "code": "good-code"})
    assert callback.status_code == 200, callback.text
    assert captured["code"] == "good-code"
    assert captured["code_verifier"] == verifier
    assert captured["client_id"] == "Iv1_testclient01"
    assert captured["client_secret"] == "s" * 32
    assert captured["redirect_uri"] == connectors.github_redirect()

    replay = await client.get("/api/connectors/github/oauth/callback", params={"state": ok_state, "code": "good-code"})
    assert replay.status_code == 400 and _detail_code(replay) == "github_oauth_state_invalid"

    listing = await client.get("/api/connectors")
    assert OAUTH_TOKEN not in listing.text
    github = next(c for c in listing.json()["connectors"] if c["kind"] == "github")
    assert github["authorized"] is True and github["has_secret"] is True
    assert github["status"] == "authorized"
    assert github["oauth_available"] is True and github["oauth_scope"] == "read:user"

    account = await client.get("/api/connectors/github/account")
    assert account.status_code == 200, account.text
    assert account.json()["login"] == "octo"
    assert OAUTH_TOKEN not in account.text


# ---------------------------------------------------------------------------
# Account identity / scopes / organizations / connection probe
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_github_identity_scopes_orgs_partial_and_probe(client, github_settings, stub):
    github_settings.github_api_base = stub.base
    github_settings.github_allow_local_stub = True
    github_settings.github_oauth_base = stub.base
    stub.on("GET", "/user", _user_handler())
    stub.on(
        "GET",
        "/user/orgs",
        lambda s, q, h, b: (200, {}, [{"login": "acme", "id": 1}, {"login": "beta", "id": 2}, {"login": "ACME", "id": 1}]),
    )
    await _authorize(client, TOKEN)

    account = await client.get("/api/connectors/github/account")
    assert account.status_code == 200, account.text
    body = account.json()
    assert body["connected"] is True
    assert body["login"] == "octo" and body["name"] == "Octo Cat"
    assert body["scopes"] == ["read:user", "repo"]
    assert body["scopeSource"] == "x-oauth-scopes"
    assert [o["login"] for o in body["organizations"]] == ["acme", "beta"]
    assert body["organizationsPartial"] is False
    assert body["verification"]["verifiedOn"] == "2027-01-01"
    assert TOKEN not in account.text

    # Organizations can fail on their own: still 200, but clearly partial.
    stub.on(
        "GET",
        "/user/orgs",
        lambda s, q, h, b: (500, {}, {"message": "boom"}),
    )
    partial = await client.get("/api/connectors/github/account")
    assert partial.status_code == 200, partial.text
    assert partial.json()["organizations"] == []
    assert partial.json()["organizationsPartial"] is True
    assert partial.json()["organizationsError"]["code"] == "github_upstream_error"

    # Token without classic scope header: scopes are honestly reported as unavailable.
    stub.scopes = None
    stub.on("GET", "/user/orgs", lambda s, q, h, b: (200, {}, []))
    fine = (await client.get("/api/connectors/github/account")).json()
    assert fine["scopes"] == [] and fine["scopeSource"] == "unavailable"

    # Real probe uses the same trusted API base.
    probe = await client.post("/api/connectors/github/test")
    assert probe.status_code == 200 and probe.json()["ok"] is True
    assert "octo" in probe.json()["message"]
    assert TOKEN not in probe.text

    stub.on("GET", "/user", lambda s, q, h, b: (401, {}, {"message": "Bad credentials"}))
    bad = await client.post("/api/connectors/github/test")
    assert bad.status_code == 200 and bad.json()["ok"] is False and bad.json()["status"] == "error"
    unauthorized = await client.get("/api/connectors/github/account")
    assert unauthorized.status_code == 401 and _detail_code(unauthorized) == "github_unauthorized"


# ---------------------------------------------------------------------------
# Repository listing: pagination, dedupe, cursors, partial failures, filters
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_github_repositories_pagination_dedupe_cursors_and_partial(client, github_settings, stub):
    github_settings.github_api_base = stub.base
    github_settings.github_allow_local_stub = True
    github_settings.github_oauth_base = stub.base
    state: dict[str, Any] = {"login": "octo", "fail_page2": False, "empty": False, "link_override": None}
    pages = {
        "1": [_repo(1, "octo/alpha", description="alpha tooling"), _repo(2, "octo/beta")],
        "2": [_repo(2, "octo/beta"), _repo(3, "acme/gamma", pull=False)],
    }

    def repos_handler(s: GitHubStub, query: dict, headers: dict, body: bytes):
        page = (query.get("page") or ["1"])[0]
        if state["empty"]:
            return 200, {}, []
        items = pages[page]
        out_headers: dict[str, str] = {"X-OAuth-Scopes": "read:user, repo"}
        if page == "1":
            if state["link_override"]:
                out_headers["Link"] = f'<{state["link_override"]}>; rel="next"'
            else:
                out_headers["Link"] = (
                    f'<{s.base}/user/repos?per_page=100&page=2>; rel="next", '
                    f'<{s.base}/user/repos?per_page=100&page=2>; rel="last"'
                )
        if page == "2" and state["fail_page2"]:
            return 500, {}, {"message": "server error"}
        return 200, out_headers, items

    def org_repos_handler(s: GitHubStub, query: dict, headers: dict, body: bytes):
        return 200, {}, [_repo(7, "acme/one", private=True, default_branch="trunk")]

    stub.on("GET", "/user", _user_handler(login_getter=lambda: state["login"]))
    stub.on("GET", "/user/repos", repos_handler)
    stub.on("GET", "/orgs/acme/repos", org_repos_handler)
    await _authorize(client, TOKEN)

    first = await client.get("/api/connectors/github/repositories")
    assert first.status_code == 200, first.text
    payload = first.json()
    assert payload["partial"] is False and payload["error"] is None
    assert payload["observedAt"] and payload["searchScope"] == "not_applied"
    assert payload["query"] == {"q": "", "owner": ""}
    assert payload["verification"]["verifiedOn"] == "2027-01-01"
    assert [i["repositoryId"] for i in payload["items"]] == [1, 2]
    assert set(payload["items"][0]) == {
        "repositoryId",
        "fullName",
        "visibility",
        "defaultBranch",
        "canRead",
        "archived",
        "owner",
    }
    assert payload["items"][0]["fullName"] == "octo/alpha"
    assert payload["items"][0]["visibility"] == "public"
    assert payload["items"][0]["canRead"] is True
    cursor1 = payload["nextCursor"]
    assert isinstance(cursor1, str) and cursor1
    assert github_import.cache_sizes()["pages"] >= 1 and github_import.cache_sizes()["cursors"] == 1

    second = await client.get("/api/connectors/github/repositories", params={"cursor": cursor1})
    assert second.status_code == 200, second.text
    second_body = second.json()
    assert [i["repositoryId"] for i in second_body["items"]] == [3]  # repo 2 deduped across pages
    assert second_body["items"][0]["canRead"] is False
    assert second_body["nextCursor"] is None and second_body["partial"] is False

    # Cursors are single-use.
    reused = await client.get("/api/connectors/github/repositories", params={"cursor": cursor1})
    assert reused.status_code == 400 and _detail_code(reused) == "github_cursor_invalid"

    # Cursor is bound to the query: changing q/owner is rejected.
    fresh = (await client.get("/api/connectors/github/repositories")).json()
    mismatch_query = await client.get(
        "/api/connectors/github/repositories", params={"cursor": fresh["nextCursor"], "q": "alpha"}
    )
    assert mismatch_query.status_code == 400 and _detail_code(mismatch_query) == "github_cursor_mismatch"

    # Cursor is bound to the account: a different login cannot continue it.
    state["login"] = "someone-else"
    mismatch_account = await client.get(
        "/api/connectors/github/repositories", params={"cursor": fresh["nextCursor"]}
    )
    assert mismatch_account.status_code == 400 and _detail_code(mismatch_account) == "github_cursor_mismatch"
    state["login"] = "octo"

    # q searches only the loaded page(s) and says so explicitly.
    searched = await client.get("/api/connectors/github/repositories", params={"q": "alpha"})
    searched_body = searched.json()
    assert [i["repositoryId"] for i in searched_body["items"]] == [1]
    assert searched_body["searchScope"] == "loaded"
    assert "已加载" in searched_body["note"]
    next_search = await client.get(
        "/api/connectors/github/repositories", params={"cursor": searched_body["nextCursor"], "q": "alpha"}
    )
    assert next_search.json()["items"] == [] and next_search.json()["nextCursor"] is None

    # Owner scope for an organization uses /orgs/{owner}/repos.
    org = await client.get("/api/connectors/github/repositories", params={"owner": "acme"})
    org_body = org.json()
    assert [i["repositoryId"] for i in org_body["items"]] == [7]
    assert org_body["items"][0]["visibility"] == "private"
    assert org_body["items"][0]["defaultBranch"] == "trunk"
    assert stub.requests_to("GET", "/orgs/acme/repos")

    bad_owner = await client.get("/api/connectors/github/repositories", params={"owner": "not an owner!"})
    assert bad_owner.status_code == 400 and _detail_code(bad_owner) == "github_invalid_query"
    bad_query = await client.get("/api/connectors/github/repositories", params={"q": "x" * 101})
    assert bad_query.status_code == 400 and _detail_code(bad_query) == "github_invalid_query"

    # Untrusted next links are never followed; response is partial.
    github_import.clear_caches()
    state["link_override"] = "https://evil.example/user/repos?page=2"
    untrusted = await client.get("/api/connectors/github/repositories")
    assert untrusted.status_code == 200, untrusted.text
    untrusted_body = untrusted.json()
    assert untrusted_body["partial"] is True
    assert untrusted_body["nextCursor"] is None
    assert untrusted_body["error"]["code"] == "github_untrusted_link"
    assert [i["repositoryId"] for i in untrusted_body["items"]] == [1, 2]
    state["link_override"] = None

    # A failing later page returns partial with a cursor that can be retried.
    retry_first = (await client.get("/api/connectors/github/repositories")).json()
    retry_cursor = retry_first["nextCursor"]
    state["fail_page2"] = True
    partial = await client.get("/api/connectors/github/repositories", params={"cursor": retry_cursor})
    assert partial.status_code == 200, partial.text
    partial_body = partial.json()
    assert partial_body["partial"] is True and partial_body["items"] == []
    assert partial_body["error"]["code"] == "github_upstream_error"
    assert partial_body["nextCursor"] == retry_cursor
    state["fail_page2"] = False
    retried = await client.get("/api/connectors/github/repositories", params={"cursor": retry_cursor})
    assert retried.json()["partial"] is False
    assert [i["repositoryId"] for i in retried.json()["items"]] == [3]

    # Empty list is a valid empty result, not an error.
    github_import.clear_caches()
    state["empty"] = True
    empty = await client.get("/api/connectors/github/repositories")
    assert empty.status_code == 200
    assert empty.json()["items"] == [] and empty.json()["nextCursor"] is None and empty.json()["partial"] is False
    state["empty"] = False
    github_import.clear_caches()

    # Revoke clears cursors and the protected page cache; old cursor is no longer valid.
    live_cursor = (await client.get("/api/connectors/github/repositories")).json()["nextCursor"]
    assert github_import.cache_sizes()["cursors"] >= 1 and github_import.cache_sizes()["pages"] >= 1
    revoke = await client.delete("/api/connectors/github/authorization")
    assert revoke.status_code == 200
    assert github_import.cache_sizes() == {"cursors": 0, "pages": 0}
    after_revoke = await client.get("/api/connectors/github/repositories", params={"cursor": live_cursor})
    assert after_revoke.status_code == 409 and _detail_code(after_revoke) == "github_not_connected"
    await _authorize(client, TOKEN)
    stale_cursor = await client.get("/api/connectors/github/repositories", params={"cursor": live_cursor})
    assert stale_cursor.status_code == 400 and _detail_code(stale_cursor) == "github_cursor_invalid"
    assert stub.errors == []


@pytest.mark.asyncio
async def test_github_repositories_error_classification(client, github_settings, stub):
    github_settings.github_api_base = stub.base
    github_settings.github_allow_local_stub = True
    github_settings.github_oauth_base = stub.base
    stub.on("GET", "/user", _user_handler())
    stub.on(
        "GET",
        "/orgs/sso-team/repos",
        lambda s, q, h, b: (
            403,
            {"X-GitHub-SSO": "required; url=https://github.com/orgs/sso-team/sso?authorization_request=abc"},
            {"message": "Resource protected by organization SAML enforcement"},
        ),
    )
    stub.on(
        "GET",
        "/orgs/limited/repos",
        lambda s, q, h, b: (429, {"Retry-After": "30"}, {"message": "API rate limit exceeded"}),
    )
    stub.on(
        "GET",
        "/orgs/quota-org/repos",
        lambda s, q, h, b: (
            403,
            {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(time.time()) + 120)},
            {"message": "API rate limit exceeded"},
        ),
    )
    stub.on("GET", "/orgs/blocked/repos", lambda s, q, h, b: (403, {}, {"message": "Resource not accessible"}))
    stub.on("GET", "/orgs/missing/repos", lambda s, q, h, b: (404, {}, {"message": "Not Found"}))
    stub.on("GET", "/orgs/broken/repos", lambda s, q, h, b: (500, {}, {"message": "boom"}))
    await _authorize(client, TOKEN)

    sso = await client.get("/api/connectors/github/repositories", params={"owner": "sso-team"})
    assert sso.status_code == 403 and _detail_code(sso) == "github_sso_required"

    limited = await client.get("/api/connectors/github/repositories", params={"owner": "limited"})
    assert limited.status_code == 429 and _detail_code(limited) == "github_rate_limited"
    assert limited.json()["detail"]["retryAfter"] == 30

    quota = await client.get("/api/connectors/github/repositories", params={"owner": "quota-org"})
    assert quota.status_code == 429 and _detail_code(quota) == "github_rate_limited"
    assert 0 < quota.json()["detail"]["retryAfter"] <= 130

    blocked = await client.get("/api/connectors/github/repositories", params={"owner": "blocked"})
    assert blocked.status_code == 403 and _detail_code(blocked) == "github_forbidden"

    missing = await client.get("/api/connectors/github/repositories", params={"owner": "missing"})
    assert missing.status_code == 404 and _detail_code(missing) == "github_not_found"

    broken = await client.get("/api/connectors/github/repositories", params={"owner": "broken"})
    assert broken.status_code == 502 and _detail_code(broken) == "github_upstream_error"

    stub.on("GET", "/user", lambda s, q, h, b: (401, {}, {"message": "Bad credentials"}))
    unauthorized = await client.get("/api/connectors/github/repositories")
    assert unauthorized.status_code == 401 and _detail_code(unauthorized) == "github_unauthorized"
    assert TOKEN not in unauthorized.text

    # Network unreachable: honest 502, never a fake empty list.
    stub.stop()
    offline = await client.get("/api/connectors/github/repositories")
    assert offline.status_code == 502 and _detail_code(offline) == "github_unreachable"


# ---------------------------------------------------------------------------
# Import: clone, verify, idempotency, conflicts, cleanup, token hygiene
# ---------------------------------------------------------------------------
def _clean_git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def _make_remote(root: Path, owner: str, name: str) -> dict[str, Any]:
    work = root / f"src-{owner}-{name}"
    work.mkdir(parents=True)
    env = _clean_git_env()

    def git(*args: str, cwd: Path | None = None) -> str:
        res = subprocess.run(
            ["git", *args],
            cwd=str(cwd or work),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        assert res.returncode == 0, (args, res.stderr)
        return res.stdout.strip()

    git("init", "-b", "main")
    (work / "README.md").write_text("# Demo\n", encoding="utf-8")
    (work / ".gitattributes").write_text("*.md filter=evil\n", encoding="utf-8")
    git("add", "-A")
    git("-c", "user.name=Test", "-c", "user.email=test@example.local", "commit", "-m", "init")
    heads = {"main": git("rev-parse", "HEAD")}
    git("checkout", "-b", "feature")
    (work / "feature.txt").write_text("feature\n", encoding="utf-8")
    git("add", "-A")
    git("-c", "user.name=Test", "-c", "user.email=test@example.local", "commit", "-m", "feature")
    heads["feature"] = git("rev-parse", "HEAD")
    bare = root / "remotes" / owner / f"{name}.git"
    bare.parent.mkdir(parents=True, exist_ok=True)
    git("clone", "--bare", str(work), str(bare), cwd=root)
    return {"bare": bare, "heads": heads, "work": work}


def _git_out(args: list[str], cwd: Path) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=_clean_git_env(),
    )
    assert res.returncode == 0, (args, res.stderr)
    return res.stdout.strip()


def _setup_github_stub(stub: GitHubStub, remotes: Path) -> None:
    stub.on("GET", "/user", _user_handler())
    stub.on(
        "GET",
        "/repositories/555",
        lambda s, q, h, b: (200, {}, _repo(555, "octo/hello", private=True, default_branch="main")),
    )
    stub.on(
        "GET",
        "/repositories/556",
        lambda s, q, h, b: (200, {}, _repo(556, "octo/private", private=True, pull=False)),
    )


@pytest.mark.asyncio
async def test_github_import_success_idempotency_conflicts_and_isolation(
    client, github_settings, stub, tmp_path, monkeypatch
):
    remotes = tmp_path / "remotes"
    remote = _make_remote(tmp_path, "octo", "hello")
    _make_remote(tmp_path, "octo", "private")
    _setup_github_stub(stub, remotes)

    github_settings.github_api_base = stub.base
    github_settings.github_oauth_base = stub.base
    github_settings.github_web_base = remotes.as_uri()
    github_settings.github_allow_local_stub = True
    await _authorize(client, TOKEN)

    # A hostile global git config (from the parent environment) must be ignored:
    # hooks and filters defined there must never run during import.
    evil_hooks = tmp_path / "evil-hooks"
    evil_hooks.mkdir()
    marker = tmp_path / "pwned-marker.txt"
    hook = evil_hooks / "post-checkout"
    hook.write_text(
        "#!/bin/sh\n"
        f'echo pwned > "{marker.as_posix()}"\n',
        encoding="utf-8",
    )
    evil_cfg = tmp_path / "evil.gitconfig"
    evil_cfg.write_text(
        "[core]\n"
        f"\thooksPath = {evil_hooks.as_posix()}\n"
        "[filter \"evil\"]\n"
        f"\tsmudge = sh -c 'echo pwned > \"{marker.as_posix()}\"; cat'\n"
        "[url \"file:///definitely-not-the-remote/\"]\n"
        f"\tinsteadOf = {remotes.as_uri()}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(evil_cfg))
    monkeypatch.setenv("GIT_CONFIG_PARAMETERS", f"'core.hooksPath'='{evil_hooks.as_posix()}'")

    response = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "ref": "main", "path": "gh-import-one", "idempotencyKey": "idem-1", "teamId": None},
    )
    assert response.status_code == 201, response.text
    assert TOKEN not in response.text
    body = response.json()
    assert body["idempotent"] is False
    project = body["project"]
    assert project["source"] == "import"
    assert project["base_branch"] == "main"
    assert project["base_commit"] == remote["heads"]["main"]
    assert project["path"] == str((github_settings.workspace_dir / "gh-import-one").resolve())
    imported = body["import"]
    assert imported["repositoryId"] == 555
    assert imported["fullName"] == "octo/hello"
    assert imported["ref"] == "main" and imported["requestedRef"] == "main"
    assert imported["headSha"] == remote["heads"]["main"]
    assert imported["webUrl"] == f"{remotes.as_uri()}/octo/hello"

    target = Path(project["path"])
    assert (target / "README.md").read_text(encoding="utf-8") == "# Demo\n"
    assert not (target / "feature.txt").exists()
    assert _git_out(["rev-parse", "HEAD"], target) == remote["heads"]["main"]
    assert _git_out(["remote", "get-url", "origin"], target) == f"{remotes.as_uri()}/octo/hello.git"
    assert _git_out(["status", "--porcelain"], target) == ""
    git_config = (target / ".git" / "config").read_text(encoding="utf-8")
    assert TOKEN not in git_config
    assert "extraheader" not in git_config.lower()
    assert "hookspath" not in git_config.lower()
    assert "insteadof" not in git_config.lower()
    assert not marker.exists(), "external hooks/filters from global git config must not run"
    assert not any(p.name.startswith(".qf-import-") for p in target.parent.iterdir())
    assert not (target / ".qf-import-meta").exists()

    # No project scripts/tasks run on import.
    tasks = await client.get(f"/api/projects/{project['id']}/tasks")
    assert tasks.status_code == 200 and tasks.json()["tasks"] == []

    # Audit trail exists and never contains the token.
    events = await client.get("/api/security/events")
    assert events.status_code == 200, events.text
    assert TOKEN not in events.text
    assert "github.import" in events.text

    # Idempotent repeat: same key returns the same project without re-cloning or re-verifying.
    requests_before = len(stub.requests_to("GET", "/repositories/555"))
    repeat = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "ref": "main", "path": "gh-import-one", "idempotencyKey": "idem-1"},
    )
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["idempotent"] is True
    assert repeat.json()["project"]["id"] == project["id"]
    assert repeat.json()["import"]["headSha"] == remote["heads"]["main"]
    assert len(stub.requests_to("GET", "/repositories/555")) == requests_before

    # Same key, different parameters -> conflict.
    conflict = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "ref": "main", "path": "gh-import-other", "idempotencyKey": "idem-1"},
    )
    assert conflict.status_code == 409 and _detail_code(conflict) == "github_import_conflict"
    assert not (github_settings.workspace_dir / "gh-import-other").exists()

    # Different key, same non-empty target -> refused without overwriting.
    occupied = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "ref": "main", "path": "gh-import-one", "idempotencyKey": "idem-2"},
    )
    assert occupied.status_code == 409 and _detail_code(occupied) == "github_target_not_empty"
    assert (target / "README.md").read_text(encoding="utf-8") == "# Demo\n"

    # Explicit branch + default branch fallback.
    feature = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "ref": "feature", "path": "gh-import-feature", "idempotencyKey": "idem-3"},
    )
    assert feature.status_code == 201, feature.text
    assert feature.json()["project"]["base_branch"] == "feature"
    assert feature.json()["project"]["base_commit"] == remote["heads"]["feature"]
    assert (Path(feature.json()["project"]["path"]) / "feature.txt").is_file()

    default_ref = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "path": "gh-import-default", "idempotencyKey": "idem-4"},
    )
    assert default_ref.status_code == 201, default_ref.text
    assert default_ref.json()["project"]["base_branch"] == "main"
    assert default_ref.json()["import"]["requestedRef"] is None

    # Concurrent double-click on the same idempotency key creates exactly one project.
    race_payload = {
        "repositoryId": 555,
        "ref": "main",
        "path": "gh-import-race",
        "idempotencyKey": "idem-race",
    }
    before_race = len(stub.requests_to("GET", "/repositories/555"))
    r1, r2 = await asyncio.gather(
        client.post("/api/projects/import/github", json=race_payload),
        client.post("/api/projects/import/github", json=race_payload),
    )
    assert sorted([r1.status_code, r2.status_code]) == [200, 201], (r1.text, r2.text)
    assert r1.json()["project"]["id"] == r2.json()["project"]["id"]
    assert len(stub.requests_to("GET", "/repositories/555")) == before_race + 1
    assert sum(1 for r in (r1, r2) if r.json()["idempotent"] is True) == 1

    # Target collisions / validation failures never touch existing user files.
    taken = github_settings.workspace_dir / "gh-import-taken"
    taken.mkdir(parents=True, exist_ok=True)
    (taken / "keep.txt").write_text("keep", encoding="utf-8")
    non_empty = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "path": "gh-import-taken", "idempotencyKey": "idem-taken"},
    )
    assert non_empty.status_code == 409 and _detail_code(non_empty) == "github_target_not_empty"
    assert (taken / "keep.txt").read_text(encoding="utf-8") == "keep"

    file_target = github_settings.workspace_dir / "gh-import-file"
    file_target.write_text("user file", encoding="utf-8")
    as_file = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "path": "gh-import-file", "idempotencyKey": "idem-file"},
    )
    assert as_file.status_code == 409 and _detail_code(as_file) == "github_target_conflict"
    assert file_target.read_text(encoding="utf-8") == "user file"
    file_target.unlink()

    escape = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "path": "../../outside-workspace", "idempotencyKey": "idem-escape"},
    )
    assert escape.status_code == 400 and _detail_code(escape) == "github_invalid_target"

    inside_data = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "path": str(github_settings.data_dir / "inside"), "idempotencyKey": "idem-data"},
    )
    assert inside_data.status_code == 400 and _detail_code(inside_data) == "github_invalid_target"

    for index, bad_ref in enumerate(["--upload-pack=evil", "a..b", "refs/tags/v1", ".hidden", "bad ref", "x.lock"]):
        bad = await client.post(
            "/api/projects/import/github",
            json={"repositoryId": 555, "ref": bad_ref, "path": f"gh-import-badref-{index}", "idempotencyKey": f"idem-badref-{index}"},
        )
        assert bad.status_code == 400, (bad_ref, bad.text)
        assert _detail_code(bad) == "github_invalid_ref"

    bad_key = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "path": "gh-import-badkey", "idempotencyKey": "bad\u0007key"},
    )
    assert bad_key.status_code == 400 and _detail_code(bad_key) == "github_invalid_request"

    # Permission / existence / ref failures are classified and leave no temporary items.
    forbidden = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 556, "path": "gh-import-forbidden", "idempotencyKey": "idem-forbidden"},
    )
    assert forbidden.status_code == 403 and _detail_code(forbidden) == "github_forbidden"
    assert not (github_settings.workspace_dir / "gh-import-forbidden").exists()

    missing_repo = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 999, "path": "gh-import-missing", "idempotencyKey": "idem-missing"},
    )
    assert missing_repo.status_code == 404 and _detail_code(missing_repo) == "github_not_found"
    assert not (github_settings.workspace_dir / "gh-import-missing").exists()

    missing_ref = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 555, "ref": "no-such-branch", "path": "gh-import-noref", "idempotencyKey": "idem-noref"},
    )
    assert missing_ref.status_code == 404 and _detail_code(missing_ref) == "github_ref_not_found"
    assert not (github_settings.workspace_dir / "gh-import-noref").exists()

    # Verified repository whose remote is missing: clone fails, temp files are cleaned up.
    stub.on(
        "GET",
        "/repositories/557",
        lambda s, q, h, b: (200, {}, _repo(557, "octo/brokenremote", default_branch="main")),
    )
    broken = await client.post(
        "/api/projects/import/github",
        json={"repositoryId": 557, "path": "gh-import-broken", "idempotencyKey": "idem-broken"},
    )
    assert broken.status_code == 502 and _detail_code(broken) == "github_clone_failed"
    assert TOKEN not in broken.text
    assert not (github_settings.workspace_dir / "gh-import-broken").exists()
    assert not any(p.name.startswith(".qf-import-") for p in github_settings.workspace_dir.iterdir())

    # Clone argument/env builder keeps credentials out of URLs and argv.
    env = github_import._git_env("https://github.com", TOKEN, "C:/hooks", "C:/tpl", "C:/cfg")
    assert env["GIT_CONFIG_NOSYSTEM"] == "1" and env["GIT_CONFIG_GLOBAL"] == "C:/cfg"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_ALLOW_PROTOCOL"] == "https:http"
    keys = [env[f"GIT_CONFIG_KEY_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))]
    values = [env[f"GIT_CONFIG_VALUE_{i}"] for i in range(int(env["GIT_CONFIG_COUNT"]))]
    joined = " ".join(keys + values)
    assert "core.hooksPath".lower() in joined.lower()
    assert "credential.helper" in keys
    assert "http.https://github.com/.extraheader" in keys
    header_value = values[keys.index("http.https://github.com/.extraheader")]
    assert header_value.startswith("AUTHORIZATION: Basic ")
    assert TOKEN not in header_value  # base64-encoded in env, never in argv/URL
    assert stub.errors == []


@pytest.mark.asyncio
async def test_github_import_offline_stub_mode_required(client, github_settings, stub):
    github_settings.github_api_base = stub.base
    stub.on("GET", "/user", _user_handler())
    stub.on("GET", "/user/repos", lambda s, q, h, b: (200, {}, []))
    await _authorize(client, TOKEN)
    # Loopback stub is rejected unless the explicit test switch is on.
    response = await client.get("/api/connectors/github/repositories")
    assert response.status_code == 503 and _detail_code(response) == "github_base_untrusted"
    github_settings.github_allow_local_stub = True
    ok = await client.get("/api/connectors/github/repositories")
    assert ok.status_code == 200
