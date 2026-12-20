"""Calling other components: get, cache and renew the tokens the catalog signs for them.

An agent or an application holds one long-lived catalog token (``ncat_...``). To call a
component it exchanges that token at the catalog (RFC 8693) for a short-lived one signed for
that component. This module does the exchange once per component, keeps the result until just
before it expires and renews it, so callers never think about it::

    tokens = TokenSource("https://catalog.example.com", agent_token)
    httpx.get(url, headers=tokens.headers_for("necsora-identity"))

The component verifies the token on its own, so nothing here sits in the path of a call.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from necsora_core.auth import USER_AGENT

GRANT = "urn:ietf:params:oauth:grant-type:token-exchange"


class TokenRequestError(Exception):
    """The catalog refused to sign a token (RFC 6749 section 5.2) or could not be reached.

    ``error`` is the OAuth error code: ``invalid_target`` when the person has not turned the
    component on, ``invalid_grant`` when the catalog token is revoked or expired,
    ``invalid_scope`` when it asks for more than the token or the person's choice allows.
    """

    def __init__(self, error: str, description: str, status: int | None = None) -> None:
        super().__init__(f"{error}: {description}")
        self.error, self.description, self.status = error, description, status


@dataclass
class _Cached:
    token: str
    expires_at: float  # on the source's clock


class TokenSource:
    """Short-lived component tokens for one catalog token, cached per component.

    Safe to share between threads (and, with ``atoken_for``, between tasks): concurrent
    callers that need the same token wait for a single request to the catalog.
    """

    def __init__(
        self,
        catalog_url: str,
        agent_token: str,
        *,
        refresh_margin: float = 60.0,
        timeout: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not catalog_url.startswith(("https://", "http://")):
            raise ValueError("catalog_url must be an http(s) URL")
        if not agent_token:
            raise ValueError("agent_token is required")
        self._endpoint = catalog_url.rstrip("/") + "/oauth/token"
        self._agent_token = agent_token
        self._margin = refresh_margin
        self._timeout = timeout
        self._clock = clock
        self._cache: dict[tuple[str, str | None], _Cached] = {}
        self._locks: dict[tuple[str, str | None], threading.Lock] = {}
        self._guard = threading.Lock()

    def __repr__(self) -> str:  # never show the secret
        return f"TokenSource({self._endpoint!r})"

    def token_for(self, audience: str, *, scope: str | None = None) -> str:
        """A valid token for ``audience``, from the cache or freshly exchanged.

        ``scope`` asks for fewer scopes than the catalog token allows, e.g.
        ``"necsora-identity:read"``. Raises ``TokenRequestError``.
        """
        key = (audience, scope)
        cached = self._fresh(key)
        if cached:
            return cached
        with self._lock_for(key):
            cached = self._fresh(key)  # another caller may have just renewed it
            if cached:
                return cached
            token, lifetime = self._exchange(audience, scope)
            self._cache[key] = _Cached(token, self._clock() + lifetime)
            return token

    def headers_for(self, audience: str, *, scope: str | None = None) -> dict[str, str]:
        """``{"Authorization": "Bearer ..."}`` for a call to ``audience``."""
        return {"Authorization": f"Bearer {self.token_for(audience, scope=scope)}"}

    async def atoken_for(self, audience: str, *, scope: str | None = None) -> str:
        """``token_for`` for async code: the exchange runs in a thread, the loop is not blocked."""
        return await asyncio.to_thread(self.token_for, audience, scope=scope)

    def invalidate(self, audience: str | None = None) -> None:
        """Forget the cached tokens of a component (or all). Call it when a component answers
        401 to a token that has not expired by the clock, then ask again and retry once."""
        with self._guard:
            for key in [k for k in self._cache if audience is None or k[0] == audience]:
                del self._cache[key]

    def _fresh(self, key: tuple[str, str | None]) -> str | None:
        cached = self._cache.get(key)
        if cached and self._clock() < cached.expires_at - self._margin:
            return cached.token
        return None

    def _lock_for(self, key: tuple[str, str | None]) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(key, threading.Lock())

    def _exchange(self, audience: str, scope: str | None) -> tuple[str, float]:
        form = {"grant_type": GRANT, "subject_token": self._agent_token, "audience": audience}
        if scope:
            form["scope"] = scope
        request = urllib.request.Request(  # noqa: S310
            self._endpoint,
            data=urllib.parse.urlencode(form).encode(),
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:  # noqa: S310
                body = json.load(response)
        except urllib.error.HTTPError as exc:
            try:
                detail = json.load(exc)
            except ValueError:
                detail = {}
            raise TokenRequestError(
                detail.get("error", "server_error"),
                detail.get("error_description", f"The catalog answered {exc.code}"),
                exc.code,
            ) from None
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise TokenRequestError(
                "temporarily_unavailable", f"Catalog unreachable: {exc}"
            ) from exc
        try:
            return body["access_token"], float(body["expires_in"])
        except (KeyError, TypeError, ValueError) as exc:
            raise TokenRequestError("server_error", "Unexpected answer from the catalog") from exc
