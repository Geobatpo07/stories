"""Mounts the Studio MCP tools over Streamable HTTP, behind OAuth and/or a shared secret.

`mcp_server` was designed for stdio only (README.md: "whoever can launch this process is the
administrator" — no session, token, or authorization layer). Exposing it over the network turns
that trust boundary into a URL anyone can reach, including anonymous publication to GitHub. Every
request is therefore checked before any MCP message is processed, by either:

* an OAuth access token (`Authorization: Bearer`, see `oauth.py`): the way claude.ai and Claude
  Desktop connect, enabled by `MCP_PUBLIC_URL` and its siblings;
* the legacy fixed token in `x-token` (`MCP_REMOTE_TOKEN`), kept only until the OAuth connection
  is validated in production, then removed.

Both are optional, but `create_app()` mounts nothing unless at least one is configured.
"""

import hmac
from urllib.parse import urlparse

from fastapi import FastAPI
from mcp.server.auth.routes import build_resource_metadata_url
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from api.deps import AppDependencies

from .oauth import StudioOAuthProvider
from .server import build_server

TOKEN_HEADER = b"x-token"


class RequireAccess:
    """ASGI middleware: refuses any HTTP request that carries neither a valid OAuth access token
    nor (when configured) the legacy `x-token`. Lifespan messages (the MCP session manager's
    startup/shutdown) pass straight through untouched.

    The legacy header is named `x-token`, not something more descriptive like `x-mcp-token`:
    claude.ai's custom connector UI only sends request header names Anthropic has pre-approved
    (its docs list authorization, x-api-key, and x-auth-token as examples of the approved set,
    "and more" — a custom name outside that set is rejected at save time)."""

    def __init__(
        self,
        app: ASGIApp,
        token: str | None = None,
        provider: StudioOAuthProvider | None = None,
        resource_metadata_url: str | None = None,
    ) -> None:
        self._app = app
        self._token = token
        self._provider = provider
        self._challenge = (
            f'Bearer resource_metadata="{resource_metadata_url}"' if resource_metadata_url else None
        )

    async def _allowed(self, headers: dict[bytes, bytes]) -> bool:
        if self._token is not None:
            supplied = headers.get(TOKEN_HEADER, b"").decode("latin-1")
            if hmac.compare_digest(supplied, self._token):
                return True
        if self._provider is not None:
            authorization = headers.get(b"authorization", b"").decode("latin-1")
            if authorization[:7].lower() == "bearer ":
                return await self._provider.load_access_token(authorization[7:]) is not None
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        if not await self._allowed(dict(scope["headers"])):
            response = PlainTextResponse(
                "Unauthorized",
                status_code=401,
                headers={"WWW-Authenticate": self._challenge} if self._challenge else None,
            )
            await response(scope, receive, send)
            return
        await self._app(scope, receive, send)


def build_http_app(
    deps: AppDependencies,
    token: str | None = None,
    provider: StudioOAuthProvider | None = None,
    resource_url: str | None = None,
) -> Starlette:
    """The Studio MCP tools (`build_server`, the same ones the stdio server exposes — no second
    implementation) over Streamable HTTP at the app root, gated by `RequireAccess`. Mount the
    result under a path (e.g. `/mcp`) on the main FastAPI app; `streamable_http_path="/"` avoids
    doubling that path (otherwise this would answer on `/mcp/mcp`)."""
    server = build_server(deps)
    mcp_app = server.streamable_http_app(
        streamable_http_path="/", transport_security=_transport_security(resource_url)
    )
    metadata_url = (
        str(build_resource_metadata_url(AnyHttpUrl(resource_url))) if resource_url else None
    )
    mcp_app.add_middleware(
        RequireAccess, token=token, provider=provider, resource_metadata_url=metadata_url
    )
    return mcp_app


def _transport_security(resource_url: str | None) -> TransportSecuritySettings:
    """Left unconfigured, the SDK defaults to a loopback-only Host/Origin allowlist (it only skips
    that when told the bind host is non-local, which this process never is: Render/Cloudflare
    terminate TLS in front of it, so the SDK only ever sees `host="127.0.0.1"`). Every real request
    then gets refused with 421 "Invalid Host header" right at `/mcp`, even though discovery and the
    OAuth sign-in page work fine — neither of those goes through this transport. Pin the allowlist
    explicitly to the one public host this service is actually reachable at instead."""
    if resource_url is None:
        # No OAuth configured: the legacy x-token is the only gate, and nothing here says which
        # host to pin to. Disable the check rather than guess; RequireAccess still gates access.
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    host = urlparse(resource_url).netloc
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=[host],
        allowed_origins=[f"https://{host}"],
    )


class _BareMountEndpoint:
    """Raw ASGI passthrough for a literal hit on the mount path with no trailing slash.

    `app.mount(path, mcp_app)` only ever matches `{path}/...` (Starlette's `Mount` compiles its
    regex as `path + "/{path:path}"`), never the bare `{path}` itself — that's a *different*,
    unmatched route as far as the outer router is concerned. With `redirect_slashes=True`
    (FastAPI's default), hitting the bare path 307-redirects to the slashed one, which is normally
    harmless. It isn't here: claude.ai's custom-connector UI strips the trailing slash from the
    URL when it saves a connector, and its MCP client does not follow that redirect — it reports
    "Impossible de se connecter au serveur" and never retries the corrected path. This endpoint is
    registered as an exact-path `Route` alongside the `Mount`, so the bare path gets Match.FULL
    immediately and the redirect logic never runs; it forwards straight into `mcp_app` with the
    path rewritten to `/` (the one route `mcp_app` actually has), so both spellings behave
    identically, headers, middleware (`RequireAccess` included) and streaming responses alike."""

    def __init__(self, mcp_app: ASGIApp) -> None:
        self._mcp_app = mcp_app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await self._mcp_app({**scope, "path": "/"}, receive, send)


def attach_mcp(app: FastAPI, mcp_app: Starlette, path: str = "/mcp") -> None:
    """Mount an already-built `mcp_app` (from `build_http_app`) on `app` at `path`, answering
    identically whether a client requests `path` or `path/` (see `_BareMountEndpoint`).

    Takes `mcp_app` rather than building it itself because the caller needs it before `app`
    exists too, to enter its lifespan (see the comment in `api/app.py` on why)."""
    app.mount(path, mcp_app)
    app.router.routes.append(Route(path, _BareMountEndpoint(mcp_app)))
