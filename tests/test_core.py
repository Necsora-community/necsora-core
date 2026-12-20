import json
import logging
from typing import Annotated

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient

from necsora_core import (
    ComponentSettings,
    ConfigurationError,
    NotFound,
    Principal,
    create_app,
    new_ulid,
    require_scopes,
)
from necsora_core.context import correlation_id
from necsora_core.logging import JsonFormatter
from necsora_core.testing import LocalIssuer


def oidc_settings(**overrides) -> ComponentSettings:
    values = {
        "auth_mode": "oidc",
        "oidc_issuer_url": "https://issuer.test",
        "oidc_audience": "demo",
        "_env_file": None,
    }
    values.update(overrides)
    return ComponentSettings(**values)


CanRead = Annotated[Principal, Depends(require_scopes("demo:read", customer=True))]


def build(settings: ComponentSettings | None = None, checks=None):
    app = create_app(
        name="demo", version="1.2.3", settings=settings or oidc_settings(), ready_checks=checks
    )

    @app.get("/v1/things/{thing_id}")
    async def get_thing(thing_id: str, principal: CanRead):
        if thing_id == "missing":
            raise NotFound(f"Thing {thing_id} does not exist")
        if thing_id == "boom":
            raise RuntimeError("secret internal detail")
        return {"id": thing_id, "tenant": principal.customer_id, "actor": principal.actor}

    @app.get("/v1/count")
    async def count(limit: int):
        return {"limit": limit}

    return app


@pytest.fixture
def issuer():
    return LocalIssuer(audience="demo")


@pytest.fixture
def client(issuer):
    app = build()
    issuer.install(app)
    return TestClient(app, raise_server_exceptions=False)


# --- ids -------------------------------------------------------------------


def test_ulids_are_strictly_increasing():
    ids = [new_ulid() for _ in range(10_000)]  # many share the same millisecond
    assert all(len(i) == 26 for i in ids)
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids)


# --- settings --------------------------------------------------------------


def test_oidc_requires_issuer_and_audience():
    with pytest.raises(ConfigurationError):
        create_app(
            name="demo",
            version="0.1.0",
            settings=ComponentSettings(auth_mode="oidc", _env_file=None),
        )


# --- health ----------------------------------------------------------------


def test_health_and_version(client):
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/version").json() == {
        "name": "demo",
        "version": "1.2.3",
        "commit": "unknown",
    }


def test_ready_reports_failing_checks():
    def broken():
        raise ConnectionError("db down")

    async def fine():
        return True

    app = build(checks={"database": broken, "cache": fine})
    response = TestClient(app).get("/ready")
    assert response.status_code == 503
    assert response.json()["checks"] == {"database": "failed: ConnectionError", "cache": "ok"}


# --- auth ------------------------------------------------------------------


def test_missing_token_is_401_problem(client):
    response = client.get("/v1/things/a")
    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["type"] == "https://necsora.com/problems/unauthorized"


def test_valid_token_with_scope(client, issuer):
    headers = issuer.headers(scopes=["demo:read"], customer="t-42", actor="agent-7")
    response = client.get("/v1/things/a", headers=headers)
    assert response.status_code == 200
    assert response.json() == {"id": "a", "tenant": "t-42", "actor": "agent-7"}


def test_missing_scope_is_403_with_required_scopes(client, issuer):
    response = client.get("/v1/things/a", headers=issuer.headers(scopes=["demo:write"]))
    assert response.status_code == 403
    assert response.json()["requiredScopes"] == ["demo:read"]


def test_missing_tenant_is_403(client, issuer):
    response = client.get(
        "/v1/things/a", headers=issuer.headers(scopes=["demo:read"], customer=None)
    )
    assert response.status_code == 403


def test_expired_token(client, issuer):
    headers = issuer.headers(scopes=["demo:read"], expires_in=-120)
    response = client.get("/v1/things/a", headers=headers)
    assert response.status_code == 401
    assert response.json()["detail"] == "The token has expired"


def test_wrong_audience_and_foreign_key_are_rejected(client):
    other_audience = LocalIssuer(audience="someone-else")
    assert client.get("/v1/things/a", headers=other_audience.headers()).status_code == 401
    foreign_key = LocalIssuer(audience="demo")
    assert client.get("/v1/things/a", headers=foreign_key.headers()).status_code == 401


def test_auth_mode_none_allows_everything():
    app = build(ComponentSettings(auth_mode="none", _env_file=None))
    response = TestClient(app).get("/v1/things/a")
    assert response.status_code == 200
    assert response.json()["tenant"] == "default"


# --- errors and correlation id ---------------------------------------------


def test_not_found_problem_carries_correlation_id(client, issuer):
    response = client.get(
        "/v1/things/missing",
        headers={**issuer.headers(scopes=["demo:read"]), "X-Correlation-Id": "req-123"},
    )
    body = response.json()
    assert response.status_code == 404
    assert response.headers["x-correlation-id"] == "req-123"
    assert body == {
        "type": "https://necsora.com/problems/not-found",
        "title": "Resource not found",
        "status": 404,
        "instance": "/v1/things/missing",
        "detail": "Thing missing does not exist",
        "correlationId": "req-123",
    }


def test_invalid_correlation_id_is_replaced(client):
    response = client.get("/health", headers={"X-Correlation-Id": "bad value with spaces"})
    assert len(response.headers["x-correlation-id"]) == 26


def test_validation_error_is_422_problem(client):
    response = client.get("/v1/count?limit=abc")
    body = response.json()
    assert response.status_code == 422
    assert body["type"] == "https://necsora.com/problems/validation-error"
    assert body["errors"][0]["location"] == "query.limit"


def test_unknown_route_is_404_problem(client):
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"


def test_unexpected_error_hides_details(client, issuer):
    response = client.get("/v1/things/boom", headers=issuer.headers(scopes=["demo:read"]))
    assert response.status_code == 500
    assert "secret" not in response.text
    assert response.json()["type"] == "https://necsora.com/problems/internal-error"


# --- logging ---------------------------------------------------------------


def test_json_log_line_contains_context():
    token = correlation_id.set("corr-1")
    try:
        record = logging.LogRecord("x", logging.INFO, __file__, 1, "hello %s", ("world",), None)
        record.orderId = "o-1"
        line = json.loads(JsonFormatter("demo").format(record))
    finally:
        correlation_id.reset(token)
    assert line["message"] == "hello world"
    assert line["level"] == "info"
    assert line["component"] == "demo"
    assert line["correlationId"] == "corr-1"
    assert line["orderId"] == "o-1"
    assert line["timestamp"].endswith("Z")


def test_405_lists_every_method_of_the_path():
    app = create_app(
        name="demo", version="0.1.0", settings=ComponentSettings(auth_mode="none", _env_file=None)
    )

    @app.get("/v1/things")
    async def list_things():
        return []

    @app.post("/v1/things")
    async def create_thing():
        return {}

    response = TestClient(app).delete("/v1/things")
    assert response.status_code == 405
    assert set(response.headers["allow"].split(", ")) >= {"GET", "POST"}
    assert response.headers["content-type"] == "application/problem+json"
