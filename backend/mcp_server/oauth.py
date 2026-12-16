"""OAuth 2.1 authorization server for the remote MCP endpoint (single administrator).

Minimal on purpose; the protocol itself (routes, PKCE, metadata) is the MCP SDK's. This module is
the provider behind it:

* ONE pre-registered client (id and secret from the environment). Dynamic registration is off, so
  nothing anonymous is ever written to Supabase.
* Access tokens are stateless: an HMAC-signed payload, 15 minutes, verified with no database read.
  Revoking one early is not possible; its short life is the trade-off.
* Refresh tokens and authorization codes are stored hashed (SHA-256) in the `auth` namespace.
  Refresh tokens rotate on every use, last 30 days, and die when the admin password changes.
  Expired rows are purged lazily when a new one is written: no background task, no timer (the
  Render free instance sleeps).
"""

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    IdentityAssertionParams,
    RefreshToken,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from auth import CredentialRepository
from runtime.ports import PersistencePort

SCOPE = "studio:admin"
ACCESS_TTL_S = 15 * 60
REFRESH_TTL_S = 30 * 24 * 3600
CODE_TTL_S = 60
REQUEST_TTL_S = 10 * 60
CODES = "oauth-codes"
REFRESH = "oauth-refresh"
MIN_SECRET_LENGTH = 32
DEFAULT_REDIRECT_URIS = (
    "https://claude.ai/api/mcp/auth_callback",
    "https://claude.com/api/mcp/auth_callback",
)

_now: Callable[[], float] = time.time


@dataclass(frozen=True)
class OAuthConfig:
    public_url: str  # the issuer: the public origin of this API, no trailing slash
    client_id: str
    client_secret: str
    signing_key: bytes
    redirect_uris: tuple[str, ...]
    client_name: str = "Claude"

    @property
    def resource_url(self) -> str:
        return f"{self.public_url}/mcp"

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> "OAuthConfig | None":
        """None when OAuth is off (no `MCP_PUBLIC_URL`). Once it is on, anything missing or weak
        raises: the service refuses to start rather than run with a guessable secret."""
        public_url = (environ.get("MCP_PUBLIC_URL") or "").strip().removesuffix("/")
        if not public_url:
            return None
        client_id = environ.get("MCP_OAUTH_CLIENT_ID") or ""
        client_secret = environ.get("MCP_OAUTH_CLIENT_SECRET") or ""
        signing_key = environ.get("MCP_OAUTH_SIGNING_KEY") or ""
        if not client_id:
            raise ValueError("MCP_OAUTH_CLIENT_ID is required when MCP_PUBLIC_URL is set")
        for name, value in (
            ("MCP_OAUTH_CLIENT_SECRET", client_secret),
            ("MCP_OAUTH_SIGNING_KEY", signing_key),
        ):
            if len(value) < MIN_SECRET_LENGTH:
                raise ValueError(f"{name} must be at least {MIN_SECRET_LENGTH} characters")
        listed = environ.get("MCP_OAUTH_REDIRECT_URIS") or ""
        redirect_uris = tuple(u.strip() for u in listed.split(",") if u.strip())
        return cls(
            public_url=public_url,
            client_id=client_id,
            client_secret=client_secret,
            signing_key=signing_key.encode(),
            redirect_uris=redirect_uris or DEFAULT_REDIRECT_URIS,
        )


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(key: bytes, kind: str, payload: dict[str, Any]) -> str:
    """`body.mac`. `kind` is part of the MAC: an access token never passes as a login request."""
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    mac = hmac.new(key, f"{kind}.{body}".encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(mac)}"


def verify(key: bytes, kind: str, token: str) -> dict[str, Any] | None:
    """The payload when the signature holds and it has not expired, else None. Never raises."""
    try:
        body, mac = token.split(".")
        expected = hmac.new(key, f"{kind}.{body}".encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(_unb64(mac), expected):
            return None
        payload = json.loads(_unb64(body))
        if not isinstance(payload, dict) or payload.get("exp", 0) < _now():
            return None
        return payload
    except ValueError:
        return None


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class StoredRefreshToken(RefreshToken):
    """`token` holds the stored id (the digest), never the secret. `epoch` is the admin
    credential's `updatedAt` at issue time: a password change invalidates the token."""

    epoch: str


# Set by `basic_auth_aware` around /token: the client authenticated with HTTP Basic rather than the
# form body. The SDK reads one method per client, and claude.ai's choice is not documented.
_basic_auth: ContextVar[bool] = ContextVar("mcp_oauth_basic_auth", default=False)


def basic_auth_aware(app: Any) -> Any:
    async def wrapper(scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await app(scope, receive, send)
            return
        header = dict(scope["headers"]).get(b"authorization", b"")
        marker = _basic_auth.set(header.lower().startswith(b"basic "))
        try:
            await app(scope, receive, send)
        finally:
            _basic_auth.reset(marker)

    return wrapper


class StudioOAuthProvider:
    def __init__(
        self,
        config: OAuthConfig,
        persistence: PersistencePort,
        credentials: CredentialRepository,
    ) -> None:
        self._config = config
        self._persistence = persistence
        self._credentials = credentials

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        if not hmac.compare_digest(client_id.encode(), self._config.client_id.encode()):
            return None
        return OAuthClientInformationFull.model_validate(
            {
                "client_id": self._config.client_id,
                "client_secret": self._config.client_secret,
                "client_name": self._config.client_name,
                "redirect_uris": list(self._config.redirect_uris),
                "token_endpoint_auth_method": (
                    "client_secret_basic" if _basic_auth.get() else "client_secret_post"
                ),
                "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"],
                "scope": SCOPE,
            }
        )

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        raise NotImplementedError("Dynamic client registration is disabled")

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        """The SDK has validated client, redirect URI and scopes; the sign-in page takes over.
        The request travels in the URL, signed, so nothing is stored until the admin signs in."""
        request = sign(
            self._config.signing_key,
            "request",
            {
                "cid": client.client_id,
                "ru": str(params.redirect_uri),
                "rue": params.redirect_uri_provided_explicitly,
                "st": params.state,
                "cc": params.code_challenge,
                "sc": params.scopes or [SCOPE],
                "rs": params.resource,
                "exp": int(_now()) + REQUEST_TTL_S,
            },
        )
        return f"{self._config.public_url}/oauth/login?req={request}"

    def read_request(self, signed: str) -> dict[str, Any] | None:
        return verify(self._config.signing_key, "request", signed)

    async def issue_code(self, request: dict[str, Any]) -> str:
        """Called once the admin has signed in and consented."""
        code = secrets.token_urlsafe(32)
        stored = digest(code)
        await self._purge(CODES)
        record = AuthorizationCode(
            code=stored,
            scopes=request["sc"],
            expires_at=_now() + CODE_TTL_S,
            client_id=request["cid"],
            code_challenge=request["cc"],
            redirect_uri=request["ru"],
            redirect_uri_provided_explicitly=request["rue"],
            resource=request["rs"],
        )
        await self._persistence.save(
            CODES, stored, {**record.model_dump(mode="json"), "id": stored}
        )
        return code

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        row = await self._persistence.load(CODES, digest(authorization_code))
        if row is None:
            return None
        record = AuthorizationCode.model_validate(row)
        return record if record.client_id == client.client_id else None

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        # Single use: the code is consumed before anything is issued.
        if await self._persistence.load(CODES, authorization_code.code) is None:
            raise TokenError("invalid_grant", "authorization code already used")
        await self._persistence.delete(CODES, authorization_code.code)
        return await self._issue(
            client.client_id, authorization_code.scopes, authorization_code.resource, fresh=True
        )

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> StoredRefreshToken | None:
        stored = digest(refresh_token)
        row = await self._persistence.load(REFRESH, stored)
        if row is None:
            return None
        record = StoredRefreshToken.model_validate(row)
        if record.client_id != client.client_id:
            return None
        credential = await self._credentials.get()
        if (
            (record.expires_at or 0) < _now()
            or credential is None
            or credential.updatedAt != record.epoch
        ):
            await self._persistence.delete(REFRESH, stored)
            return None
        return record

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        # Rotation: the presented token is spent; presenting it again finds nothing.
        if await self._persistence.load(REFRESH, refresh_token.token) is None:
            raise TokenError("invalid_grant", "refresh token already used")
        await self._persistence.delete(REFRESH, refresh_token.token)
        return await self._issue(client.client_id, scopes, refresh_token.resource, fresh=False)

    async def load_access_token(self, token: str) -> AccessToken | None:
        payload = verify(self._config.signing_key, "access", token)
        if payload is None:
            return None
        return AccessToken(
            token=token,
            client_id=payload["cid"],
            scopes=payload["scp"],
            expires_at=payload["exp"],
            resource=payload.get("res"),
            subject="admin",
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        # Only refresh tokens exist in storage; an access token just runs out (<= 15 minutes).
        if isinstance(token, StoredRefreshToken):
            await self._persistence.delete(REFRESH, token.token)

    async def exchange_identity_assertion(
        self, client: OAuthClientInformationFull, params: IdentityAssertionParams
    ) -> OAuthToken:
        raise TokenError("unsupported_grant_type")  # SEP-990 is off; the SDK never routes here

    async def _issue(
        self, client_id: str, scopes: list[str], resource: str | None, *, fresh: bool
    ) -> OAuthToken:
        credential = await self._credentials.get()
        if credential is None:
            raise TokenError("invalid_grant", "no administrator is configured")
        now = _now()
        await self._purge(REFRESH, drop_all=fresh)
        refresh = secrets.token_urlsafe(32)
        stored = digest(refresh)
        record = StoredRefreshToken(
            token=stored,
            client_id=client_id,
            scopes=scopes,
            expires_at=int(now) + REFRESH_TTL_S,
            resource=resource,
            epoch=credential.updatedAt,
        )
        await self._persistence.save(
            REFRESH, stored, {**record.model_dump(mode="json"), "id": stored}
        )
        access = sign(
            self._config.signing_key,
            "access",
            {"cid": client_id, "scp": scopes, "exp": int(now) + ACCESS_TTL_S, "res": resource},
        )
        return OAuthToken(
            access_token=access,
            expires_in=ACCESS_TTL_S,
            scope=" ".join(scopes),
            refresh_token=refresh,
        )

    async def _purge(self, collection: str, *, drop_all: bool = False) -> None:
        """Lazy cleanup, on writes only. A new sign-in (`drop_all`) also ends older refresh tokens:
        there is one administrator, so one live connection."""
        now = _now()
        for row in await self._persistence.list(collection):
            expires_at = row.get("expires_at") or 0
            if drop_all or expires_at < now:
                await self._persistence.delete(collection, row["id"])
