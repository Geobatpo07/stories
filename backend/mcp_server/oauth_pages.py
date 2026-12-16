"""The sign-in and consent page of the MCP OAuth flow, and the routes assembled for the app root.

One server-rendered HTML page, no JavaScript, no external asset. The signed `req` parameter carries
the authorization request (see `StudioOAuthProvider.authorize`); a double-submit CSRF cookie guards
the POST; the password goes through the same check, and the same attempt limiter, as the Studio
login. Discovery documents must sit at the domain root, so these routes go on the main app, not
under `/mcp`.
"""

import hmac
import secrets
from collections.abc import Awaitable, Callable
from html import escape
from typing import Any
from urllib.parse import urlparse

from mcp.server.auth.provider import construct_redirect_uri
from mcp.server.auth.routes import (
    create_auth_routes,
    create_protected_resource_routes,
)
from mcp.server.auth.settings import AuthSettings, RevocationOptions
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE, RequestBodyLimitMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route, request_response

from .oauth import SCOPE, OAuthConfig, StudioOAuthProvider, basic_auth_aware

LOGIN_PATH = "/oauth/login"
CSRF_COOKIE = "mcp_oauth_csrf"

VerifyCredentials = Callable[[str, str], Awaitable[bool]]
Throttle = Callable[[Request], bool]
ClearThrottle = Callable[[Request], None]

_STYLE = (
    "body{font:16px/1.5 system-ui,sans-serif;max-width:26rem;margin:3rem auto;padding:0 1rem}"
    "label{display:block;margin:.8rem 0 .2rem}input{width:100%;box-sizing:border-box;padding:.5rem}"
    ".row{display:flex;gap:.75rem;margin-top:1.2rem}button{flex:1;padding:.6rem;font:inherit;"
    "cursor:pointer}.err{color:#b00020}"
)


def _page(config: OAuthConfig, body: str, status: int = 200) -> HTMLResponse:
    origins = " ".join(
        f"{u.scheme}://{u.netloc}" for u in (urlparse(r) for r in config.redirect_uris)
    )
    return HTMLResponse(
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<meta name='robots' content='noindex'><title>Stories Studio · Sign in</title>"
        f"<style>{_STYLE}</style></head><body>{body}</body></html>",
        status_code=status,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; "
                f"base-uri 'none'; form-action 'self' {origins}"
            ),
        },
    )


def _invalid(config: OAuthConfig) -> HTMLResponse:
    return _page(
        config,
        "<h1>Link expired</h1><p>This sign-in link is invalid or has expired. "
        "Start the connection again from Claude.</p>",
        400,
    )


def _form(config: OAuthConfig, request: dict[str, Any], signed: str, error: str = "") -> Response:
    csrf = secrets.token_urlsafe(24)
    target = urlparse(request["ru"])
    message = f"<p class='err'>{escape(error)}</p>" if error else ""
    response = _page(
        config,
        f"<h1>Stories Studio</h1>"
        f"<p><strong>{escape(config.client_name)}</strong> ({escape(target.netloc)}) asks to read "
        f"and publish documents in the Studio, as the administrator.</p>{message}"
        f"<form method='post' action='{LOGIN_PATH}'>"
        f"<input type='hidden' name='req' value='{escape(signed)}'>"
        f"<input type='hidden' name='csrf' value='{escape(csrf)}'>"
        f"<label for='email'>Email</label>"
        f"<input id='email' name='email' type='email' autocomplete='username' required>"
        f"<label for='password'>Password</label>"
        f"<input id='password' name='password' type='password' "
        f"autocomplete='current-password' required>"
        f"<div class='row'><button name='action' value='deny' formnovalidate>Deny</button>"
        f"<button name='action' value='allow'>Allow</button></div></form>",
        401 if error else 200,
    )
    response.set_cookie(
        CSRF_COOKIE,
        csrf,
        max_age=600,
        path=LOGIN_PATH,
        secure=config.public_url.startswith("https://"),
        httponly=True,
        samesite="strict",
    )
    return response


def _redirect(request: dict[str, Any], **params: str | None) -> Response:
    return RedirectResponse(
        construct_redirect_uri(request["ru"], state=request["st"], **params),
        status_code=302,
        headers={"Cache-Control": "no-store"},
    )


def login_routes(
    config: OAuthConfig,
    provider: StudioOAuthProvider,
    verify_credentials: VerifyCredentials,
    throttled: Throttle,
    clear_throttle: ClearThrottle,
) -> list[Route]:
    async def show(request: Request) -> Response:
        signed = request.query_params.get("req", "")
        payload = provider.read_request(signed)
        return _invalid(config) if payload is None else _form(config, payload, signed)

    async def submit(request: Request) -> Response:
        form = await request.form()
        signed, csrf = str(form.get("req", "")), str(form.get("csrf", ""))
        payload = provider.read_request(signed)
        cookie = request.cookies.get(CSRF_COOKIE, "")
        if payload is None or not cookie or not hmac.compare_digest(cookie.encode(), csrf.encode()):
            return _invalid(config)
        if form.get("action") == "deny":
            return _redirect(payload, error="access_denied")
        if throttled(request):
            return _page(
                config, "<h1>Too many attempts</h1><p>Try again in a few minutes.</p>", 429
            )
        if not await verify_credentials(str(form.get("email", "")), str(form.get("password", ""))):
            return _form(config, payload, signed, "Incorrect email or password.")
        clear_throttle(request)
        return _redirect(payload, code=await provider.issue_code(payload))

    def limited(endpoint: Any) -> Any:
        return RequestBodyLimitMiddleware(endpoint, DEFAULT_MAX_REQUEST_BODY_SIZE)

    return [
        Route(LOGIN_PATH, endpoint=show, methods=["GET"]),
        Route(LOGIN_PATH, endpoint=limited(request_response(submit)), methods=["POST"]),
    ]


def oauth_routes(
    config: OAuthConfig,
    provider: StudioOAuthProvider,
    verify_credentials: VerifyCredentials,
    throttled: Throttle,
    clear_throttle: ClearThrottle,
) -> list[Route]:
    """Everything the main app serves at its root for OAuth: the two discovery documents,
    `/authorize`, `/token`, `/revoke` (SDK) and the sign-in page. No `/register`."""
    settings = AuthSettings(
        issuer_url=config.public_url,
        resource_server_url=config.resource_url,
        validate_token_resource=False,  # RequireAccess checks tokens; no per-resource binding
    )
    sdk_routes = create_auth_routes(
        provider=provider,
        issuer_url=settings.issuer_url,
        revocation_options=RevocationOptions(enabled=True),
    )
    for route in sdk_routes:
        if route.path == "/token" and isinstance(route, Route):
            route.app = basic_auth_aware(route.app)
    assert settings.resource_server_url is not None
    resource_routes = create_protected_resource_routes(
        resource_url=settings.resource_server_url,
        authorization_servers=[settings.issuer_url],
        scopes_supported=[SCOPE],
    )
    return [
        *sdk_routes,
        *resource_routes,
        *login_routes(config, provider, verify_credentials, throttled, clear_throttle),
    ]
