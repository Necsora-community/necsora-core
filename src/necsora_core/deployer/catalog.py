"""Read component manifests from a Necsora catalog over its REST API."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


class CatalogError(Exception):
    """The catalog could not answer, or has no consistent answer."""


class CatalogClient:
    def __init__(self, url: str, token: str | None = None, timeout: float = 15.0) -> None:
        self.base = url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _call(self, method: str, path: str, body: dict | None = None) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        request = urllib.request.Request(
            f"{self.base}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            hint = " (set NECSORA_CATALOG_TOKEN)" if exc.code in (401, 403) else ""
            raise CatalogError(f"{method} {path}: HTTP {exc.code}{hint}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise CatalogError(f"{method} {path}: {exc}") from exc

    def resolve(self, requests: list[dict[str, str | None]]) -> dict[str, str]:
        """Compatible versions for the requested components: name -> version."""
        answer = self._call("POST", "/v1/resolutions", {"components": requests})
        if answer["conflicts"]:
            lines = [f"{c['component']}: {c['reason']}" for c in answer["conflicts"]]
            raise CatalogError("no compatible versions: " + "; ".join(lines))
        return {c["name"]: c["version"] for c in answer["components"]}

    def manifest(self, name: str, version: str) -> dict[str, Any]:
        answer = self._call("GET", f"/v1/components/{name}/versions/{version}/manifest")
        if answer.get("manifest") is None:
            raise CatalogError(f"{name} {version} was rejected by the catalog and has no manifest")
        return answer["manifest"]

    def manifests_for(self, entries: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """Manifests of the application entries that name a version range."""
        if not entries:
            return {}
        versions = self.resolve([{"name": e["name"], "version": e["version"]} for e in entries])
        wanted = {e["name"] for e in entries}
        return {name: self.manifest(name, v) for name, v in versions.items() if name in wanted}
