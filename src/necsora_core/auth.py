"""OIDC bearer-token authentication, scopes and customer tenant resolution."""

import json
import threading
import urllib.request
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Annotated, Any

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.concurrency import run_in_threadpool

from necsora_core import context
from necsora_core.errors import Forbidden, ServiceUnavailable, Unauthorized
from necsora_core.settings import ComponentSettings

ALL_SCOPES = "*"
UNREACHABLE = "The identity provider cannot be reached: the token cannot be checked"
DEFAULT_ALGORITHMS = ("RS256", "ES256", "EdDSA")
# Some CDNs (e.g. Cloudflare) reject the default "Python-urllib" user agent.
USER_AGENT = "necsora-core"

KeyResolver = Callable[[str], Any]


@dataclass(frozen=True)
class Principal:
    """Who is calling: a user, or an agent (possibly acting for a user)."""

    subject: str
    customer_id: str | None = None  # the `tid` claim: the customer tenant
    scopes: frozenset[str] = frozenset()
    actor: str | None = None
    claims: dict[str, Any] = field(default_factory=dict, compare=False)

    def has_scopes(self, required: Iterable[str]) -> bool:
        return ALL_SCOPES in self.scopes or set(required) <= self.scopes

    @property
    def is_agent_on_behalf(self) -> bool:
        return self.actor is not None


ANONYMOUS = Principal(subject="anonymous", customer_id="default", scopes=frozenset({ALL_SCOPES}))


class _JwksResolver:
    """Fetches signing keys from the issuer's JWKS, discovered lazily on first use."""

    def __init__(self, issuer: str, jwks_url: str | None) -> None:
        self._issuer = issuer.rstrip("/")
        self._jwks_url = jwks_url
        self._client: jwt.PyJWKClient | None = None
        self._lock = threading.Lock()

    def _discover(self) -> str:
        url = f"{self._issuer}/.well-known/openid-configuration"
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
        with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
            return json.load(response)["jwks_uri"]

    def __call__(self, token: str) -> Any:
        with self._lock:
            if self._client is None:
                try:
                    jwks_url = self._jwks_url or self._discover()
                except (OSError, ValueError, KeyError) as exc:
                    raise ServiceUnavailable(UNREACHABLE) from exc
                self._client = jwt.PyJWKClient(
                    jwks_url,
                    lifespan=600,
                    headers={"User-Agent": USER_AGENT},
                )
        try:
            return self._client.get_signing_key_from_jwt(token).key
        except jwt.PyJWKClientConnectionError as exc:
            raise ServiceUnavailable(UNREACHABLE) from exc


class TokenVerifier:
    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        key_resolver: KeyResolver,
        algorithms: Iterable[str] = DEFAULT_ALGORITHMS,
        leeway: int = 30,
    ) -> None:
        self.issuer = issuer
        self.audience = audience
        self.key_resolver = key_resolver
        self.algorithms = list(algorithms)
        self.leeway = leeway

    @classmethod
    def from_settings(cls, settings: ComponentSettings) -> "TokenVerifier":
        settings.check_auth()
        assert settings.oidc_issuer_url and settings.oidc_audience
        return cls(
            issuer=settings.oidc_issuer_url,
            audience=settings.oidc_audience,
            key_resolver=_JwksResolver(settings.oidc_issuer_url, settings.oidc_jwks_url),
        )

    def verify(self, token: str) -> Principal:
        try:
            key = self.key_resolver(token)
            claims = jwt.decode(
                token,
                key,
                algorithms=self.algorithms,
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway,
                options={"require": ["exp", "iss", "sub"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise Unauthorized("The token has expired") from exc
        except (jwt.PyJWTError, jwt.PyJWKClientError) as exc:
            raise Unauthorized("The token is not valid") from exc

        scope = claims.get("scope", "")
        scopes = scope.split() if isinstance(scope, str) else list(scope)
        actor = claims.get("act", {})
        return Principal(
            subject=claims["sub"],
            customer_id=claims.get("tid"),
            scopes=frozenset(scopes),
            actor=actor.get("sub") if isinstance(actor, dict) else None,
            claims=claims,
        )


_bearer = HTTPBearer(auto_error=False, description="OIDC access token")


async def get_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """FastAPI dependency returning the authenticated caller."""
    verifier: TokenVerifier | None = request.app.state.token_verifier
    if verifier is None:  # AUTH_MODE=none (local development only)
        principal = ANONYMOUS
    else:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise Unauthorized("Missing bearer token")
        # JWKS fetches are blocking network calls: keep them off the event loop.
        principal = await run_in_threadpool(verifier.verify, credentials.credentials)
    context.customer_id.set(principal.customer_id)
    context.user_id.set(principal.subject)
    request.state.principal = principal
    return principal


def require_scopes(*scopes: str, customer: bool = False) -> Callable[..., Awaitable[Principal]]:
    """Dependency factory: the caller must hold all ``scopes`` (and a customer tenant, if
    requested).

    Usage::

        CanRead = Annotated[Principal, Depends(require_scopes("items:read"))]

        @router.get("/items")
        async def list_items(principal: CanRead): ...
    """

    async def dependency(principal: Annotated[Principal, Depends(get_principal)]) -> Principal:
        if not principal.has_scopes(scopes):
            missing = sorted(set(scopes) - principal.scopes)
            raise Forbidden("Missing required scopes", requiredScopes=missing)
        if customer and not principal.customer_id:
            raise Forbidden("The token does not carry a customer tenant (tid claim)")
        return principal

    return dependency
