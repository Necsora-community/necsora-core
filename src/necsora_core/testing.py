"""Test helpers: a local OIDC issuer that signs tokens with an in-memory key."""

import time
from collections.abc import Iterable
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI

from necsora_core.auth import TokenVerifier


class LocalIssuer:
    """Mints tokens for tests and installs a matching verifier on an app.

    Example::

        issuer = LocalIssuer(audience="notifications")
        issuer.install(app)
        client.get("/v1/items", headers=issuer.headers(scopes=["notifications:read"]))
    """

    def __init__(self, issuer: str = "https://issuer.test", audience: str = "test") -> None:
        self.issuer = issuer
        self.audience = audience
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def verifier(self) -> TokenVerifier:
        public_key = self._key.public_key()
        return TokenVerifier(
            issuer=self.issuer,
            audience=self.audience,
            key_resolver=lambda _token: public_key,
            algorithms=["RS256"],
        )

    def install(self, app: FastAPI) -> None:
        app.state.token_verifier = self.verifier()

    def token(
        self,
        subject: str = "user-1",
        *,
        customer: str | None = "customer-1",
        scopes: Iterable[str] = (),
        actor: str | None = None,
        expires_in: int = 300,
        **claims: Any,
    ) -> str:
        now = int(time.time())
        payload: dict[str, Any] = {
            "iss": self.issuer,
            "aud": self.audience,
            "sub": subject,
            "iat": now,
            "exp": now + expires_in,
            "scope": " ".join(scopes),
            **claims,
        }
        if customer is not None:
            payload["tid"] = customer
        if actor is not None:
            payload["act"] = {"sub": actor}
        return jwt.encode(payload, self._key, algorithm="RS256")

    def headers(self, subject: str = "user-1", **kwargs: Any) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(subject, **kwargs)}"}
