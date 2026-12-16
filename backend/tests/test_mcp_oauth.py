"""OAuth 2.1 for the remote MCP endpoint: configuration, the sign-in flow end to end, token
handling, and the legacy `x-token` fallback. Real FastAPI app and workflows; the same faked
boundaries as the Studio API tests (in-memory Supabase, fixed clock)."""

import base64
import hashlib
import json
import secrets
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from mcp_server import oauth
from mcp_server.oauth import OAuthConfig

from .api_support import ADMIN_EMAIL, ADMIN_PASSWORD, Harness, make_harness

CLIENT_ID = "claude"
CLIENT_SECRET = "c" * 40
REDIRECT = "https://claude.ai/api/mcp/auth_callback"
OAUTH_ENV = {
    "MCP_PUBLIC_URL": "http://localhost:8000",
    "MCP_OAUTH_CLIENT_ID": CLIENT_ID,
    "MCP_OAUTH_CLIENT_SECRET": CLIENT_SECRET,
    "MCP_OAUTH_SIGNING_KEY": "k" * 40,
}
LEGACY = "legacy-shared-token"


def harness(**extra: str) -> Harness:
    return make_harness(environ={**OAUTH_ENV, **extra})


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorize(h: Harness, challenge: str, **overrides: str) -> Any:
    params = {
        "client_id": CLIENT_ID,
        "response_type": "code",
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "xyz",
        "scope": "studio:admin",
        **overrides,
    }
    return h.client.get("/authorize", params=params, follow_redirects=False)


def sign_in(
    h: Harness, challenge: str, password: str = ADMIN_PASSWORD, ip: str | None = None, **form: str
) -> Any:
    """/authorize, the form (CSRF cookie included), then the POST. Returns the POST response."""
    redirect = authorize(h, challenge)
    assert redirect.status_code == 302
    login_url = path_of(redirect.headers["location"])
    page = h.client.get(login_url)
    assert page.status_code == 200
    csrf = page.text.split("name='csrf' value='")[1].split("'")[0]
    req = parse_qs(urlparse(login_url).query)["req"][0]
    body = {
        "req": req,
        "csrf": csrf,
        "email": ADMIN_EMAIL,
        "password": password,
        "action": "allow",
        **form,
    }
    headers = {"x-real-ip": ip} if ip else {}
    return h.client.post("/oauth/login", data=body, headers=headers, follow_redirects=False)


def path_of(url: str) -> str:
    """The absolute issuer URL, reduced to what the test client (host `testserver`) can follow."""
    parsed = urlparse(url)
    return f"{parsed.path}?{parsed.query}"


def code_from(response: Any) -> str:
    assert response.status_code == 302
    code: str = parse_qs(urlparse(response.headers["location"]).query)["code"][0]
    return code


def exchange(h: Harness, code: str, verifier: str, **overrides: str) -> Any:
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": REDIRECT,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        **overrides,
    }
    return h.client.post("/token", data=data)


def tokens(h: Harness) -> dict[str, Any]:
    verifier, challenge = pkce()
    response = exchange(h, code_from(sign_in(h, challenge)), verifier)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def refresh(h: Harness, token: str, **overrides: str) -> Any:
    data = {
        "grant_type": "refresh_token",
        "refresh_token": token,
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
        **overrides,
    }
    return h.client.post("/token", data=data)


INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    },
}


def call_mcp(h: Harness, headers: dict[str, str]) -> Any:
    return h.client.post(
        "/mcp",
        json=INITIALIZE,
        headers={
            "accept": "application/json, text/event-stream",
            "host": "localhost:8000",
            **headers,
        },
    )


# ---- configuration -------------------------------------------------------------------------


def test_oauth_is_off_without_a_public_url() -> None:
    assert OAuthConfig.from_environ({}) is None


def test_defaults_to_the_claude_callbacks_and_exposes_the_resource_url() -> None:
    config = OAuthConfig.from_environ(OAUTH_ENV)
    assert config is not None
    assert config.redirect_uris == oauth.DEFAULT_REDIRECT_URIS
    assert config.resource_url == "http://localhost:8000/mcp"


@pytest.mark.parametrize(
    "missing",
    ["MCP_OAUTH_CLIENT_ID", "MCP_OAUTH_CLIENT_SECRET", "MCP_OAUTH_SIGNING_KEY"],
)
def test_refuses_to_start_half_configured(missing: str) -> None:
    env = {k: v for k, v in OAUTH_ENV.items() if k != missing}
    with pytest.raises(ValueError, match=missing):
        OAuthConfig.from_environ(env)


def test_refuses_weak_secrets() -> None:
    with pytest.raises(ValueError, match="at least 32"):
        OAuthConfig.from_environ({**OAUTH_ENV, "MCP_OAUTH_SIGNING_KEY": "short"})


# ---- discovery and access control -----------------------------------------------------------


def test_discovery_documents_sit_at_the_root_and_offer_no_registration() -> None:
    h = harness()
    server = h.client.get("/.well-known/oauth-authorization-server").json()
    assert server["issuer"] == "http://localhost:8000"
    assert server["authorization_endpoint"] == "http://localhost:8000/authorize"
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert "registration_endpoint" not in server
    resource = h.client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert resource["resource"] == "http://localhost:8000/mcp"
    assert resource["authorization_servers"] == ["http://localhost:8000/"] or resource[
        "authorization_servers"
    ] == ["http://localhost:8000"]
    assert h.client.post("/register", json={}).status_code in (404, 405)


def test_mcp_refuses_anonymous_requests_and_points_to_the_metadata() -> None:
    h = harness()
    response = h.client.post("/mcp", json=INITIALIZE)
    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert 'resource_metadata="http://localhost:8000/.well-known/oauth-protected-resource/mcp"' in (
        challenge
    )


def test_mcp_refuses_a_forged_bearer_token() -> None:
    h = harness()
    assert call_mcp(h, {"authorization": "Bearer not.a-token"}).status_code == 401


def test_a_valid_access_token_reaches_the_mcp_server() -> None:
    h = harness()
    issued = tokens(h)
    with h.client:
        response = call_mcp(h, {"authorization": f"Bearer {issued['access_token']}"})
    assert response.status_code == 200


def test_the_legacy_token_still_works_while_configured() -> None:
    h = harness(MCP_REMOTE_TOKEN=LEGACY)
    with h.client:
        assert call_mcp(h, {"x-token": LEGACY}).status_code == 200
        assert call_mcp(h, {"x-token": "wrong"}).status_code == 401


def test_the_legacy_token_is_ignored_once_unset() -> None:
    h = harness()
    assert call_mcp(h, {"x-token": LEGACY}).status_code == 401


# ---- authorization endpoint and sign-in page --------------------------------------------------


def test_an_unregistered_redirect_uri_is_refused_without_redirecting() -> None:
    h = harness()
    _, challenge = pkce()
    response = authorize(h, challenge, redirect_uri="https://evil.example/cb")
    assert response.status_code == 400
    assert "location" not in response.headers


def test_an_unknown_client_is_refused() -> None:
    h = harness()
    _, challenge = pkce()
    assert authorize(h, challenge, client_id="someone-else").status_code == 400


def test_the_sign_in_page_is_locked_down() -> None:
    h = harness()
    _, challenge = pkce()
    page = h.client.get(path_of(authorize(h, challenge).headers["location"]))
    assert page.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert "https://claude.ai" in page.headers["content-security-policy"]
    assert "httponly" in page.headers["set-cookie"].lower()
    assert "samesite=strict" in page.headers["set-cookie"].lower()


def test_a_tampered_or_missing_request_shows_the_expired_page() -> None:
    h = harness()
    assert h.client.get("/oauth/login?req=garbage").status_code == 400
    assert h.client.get("/oauth/login").status_code == 400


def test_a_post_without_the_csrf_cookie_is_refused() -> None:
    h = harness()
    _, challenge = pkce()
    login_url = authorize(h, challenge).headers["location"]
    req = parse_qs(urlparse(login_url).query)["req"][0]
    h.client.cookies.clear()
    response = h.client.post(
        "/oauth/login",
        data={"req": req, "csrf": "x", "email": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
        follow_redirects=False,
    )
    assert response.status_code == 400


def test_a_wrong_password_issues_no_code() -> None:
    h = harness()
    _, challenge = pkce()
    response = sign_in(h, challenge, password="wrong password")
    assert response.status_code == 401
    assert "location" not in response.headers
    assert not h.fakes.rows_of("auth", oauth.CODES)


def test_denying_redirects_with_access_denied_and_the_state() -> None:
    h = harness()
    _, challenge = pkce()
    response = sign_in(h, challenge, action="deny")
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query["error"] == ["access_denied"]
    assert query["state"] == ["xyz"]
    assert not h.fakes.rows_of("auth", oauth.CODES)


def test_sign_in_attempts_share_the_studio_limiter() -> None:
    h = harness()
    _, challenge = pkce()
    statuses = [
        sign_in(h, challenge, password="nope", ip="203.0.113.7").status_code for _ in range(12)
    ]
    assert statuses[-1] == 429


# ---- token endpoint --------------------------------------------------------------------------


def test_the_full_flow_issues_an_access_and_a_refresh_token() -> None:
    h = harness()
    verifier, challenge = pkce()
    response = sign_in(h, challenge)
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert response.headers["location"].startswith(REDIRECT)
    assert query["state"] == ["xyz"]
    issued = exchange(h, query["code"][0], verifier).json()
    assert issued["token_type"] == "Bearer"
    assert issued["expires_in"] == oauth.ACCESS_TTL_S
    assert issued["scope"] == "studio:admin"
    assert issued["refresh_token"]


def test_a_wrong_client_secret_is_refused() -> None:
    h = harness()
    verifier, challenge = pkce()
    code = code_from(sign_in(h, challenge))
    assert exchange(h, code, verifier, client_secret="x" * 40).status_code == 401


def test_http_basic_client_authentication_is_accepted_too() -> None:
    h = harness()
    verifier, challenge = pkce()
    code = code_from(sign_in(h, challenge))
    basic = base64.b64encode(f"{CLIENT_ID}:{CLIENT_SECRET}".encode()).decode()
    response = h.client.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": REDIRECT,
            "client_id": CLIENT_ID,
        },
        headers={"authorization": f"Basic {basic}"},
    )
    assert response.status_code == 200


def test_a_wrong_pkce_verifier_is_refused() -> None:
    h = harness()
    _, challenge = pkce()
    code = code_from(sign_in(h, challenge))
    response = exchange(h, code, "v" * 50)
    assert response.status_code == 400
    assert response.json()["error"] == "invalid_grant"


def test_an_authorization_code_works_once_only() -> None:
    h = harness()
    verifier, challenge = pkce()
    code = code_from(sign_in(h, challenge))
    assert exchange(h, code, verifier).status_code == 200
    assert exchange(h, code, verifier).status_code == 400


def test_an_expired_authorization_code_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    h = harness()
    verifier, challenge = pkce()
    code = code_from(sign_in(h, challenge))
    (row_id,) = {r["id"] for r in h.fakes.rows_of("auth", oauth.CODES).values()}
    h.fakes.put_row(
        "auth",
        oauth.CODES,
        row_id,
        {**h.fakes.rows_of("auth", oauth.CODES)[f"auth/{oauth.CODES}/{row_id}"], "expires_at": 1},
    )
    assert exchange(h, code, verifier).status_code == 400


def test_nothing_secret_is_stored_in_clear() -> None:
    h = harness()
    verifier, challenge = pkce()
    code = code_from(sign_in(h, challenge))
    issued = exchange(h, code, verifier).json()
    stored = json.dumps(
        [h.fakes.rows_of("auth", oauth.CODES), h.fakes.rows_of("auth", oauth.REFRESH)]
    )
    assert code not in stored
    assert issued["refresh_token"] not in stored
    assert issued["access_token"] not in stored


# ---- refresh, expiry, revocation -------------------------------------------------------------


def test_refresh_rotates_and_the_old_token_dies() -> None:
    h = harness()
    first = tokens(h)
    second = refresh(h, first["refresh_token"])
    assert second.status_code == 200
    assert second.json()["refresh_token"] != first["refresh_token"]
    assert refresh(h, first["refresh_token"]).status_code == 400
    assert len(h.fakes.rows_of("auth", oauth.REFRESH)) == 1


def test_a_new_sign_in_ends_the_previous_refresh_token() -> None:
    h = harness()
    first = tokens(h)
    tokens(h)
    assert refresh(h, first["refresh_token"]).status_code == 400
    assert len(h.fakes.rows_of("auth", oauth.REFRESH)) == 1


def test_a_password_change_kills_the_refresh_token() -> None:
    h = harness()
    issued = tokens(h)
    admin = h.fakes.rows_of("auth", "auth")["auth/auth/admin"]
    h.fakes.put_row("auth", "auth", "admin", {**admin, "updatedAt": "2027-01-01T00:00:00.000Z"})
    assert refresh(h, issued["refresh_token"]).status_code == 400
    assert not h.fakes.rows_of("auth", oauth.REFRESH)


def test_an_access_token_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    h = harness()
    issued = tokens(h)
    headers = {"authorization": f"Bearer {issued['access_token']}"}
    with h.client:
        assert call_mcp(h, headers).status_code == 200
        later = oauth._now() + oauth.ACCESS_TTL_S + 5
        monkeypatch.setattr(oauth, "_now", lambda: later)
        assert call_mcp(h, headers).status_code == 401


def test_a_tampered_access_token_is_refused() -> None:
    h = harness()
    issued = tokens(h)
    body, mac = issued["access_token"].split(".")
    forged_body = base64.urlsafe_b64encode(
        json.dumps({"cid": CLIENT_ID, "scp": ["studio:admin"], "exp": 9999999999}).encode()
    ).decode()
    assert body != forged_body
    response = call_mcp(h, {"authorization": f"Bearer {forged_body.rstrip('=')}.{mac}"})
    assert response.status_code == 401


def test_a_login_request_cannot_pass_as_an_access_token() -> None:
    h = harness()
    _, challenge = pkce()
    req = parse_qs(urlparse(authorize(h, challenge).headers["location"]).query)["req"][0]
    assert call_mcp(h, {"authorization": f"Bearer {req}"}).status_code == 401


def test_revoking_a_refresh_token_ends_it() -> None:
    h = harness()
    issued = tokens(h)
    response = h.client.post(
        "/revoke",
        data={
            "token": issued["refresh_token"],
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
        },
    )
    assert response.status_code == 200
    assert refresh(h, issued["refresh_token"]).status_code == 400
