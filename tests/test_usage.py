"""Hourly usage per customer tenant and application tenant."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, create_engine, func, select

from necsora_core import (
    ComponentSettings,
    NotFound,
    Principal,
    TenantDep,
    UsageMeter,
    UsageTables,
    create_app,
    require_scopes,
    usage_router,
)
from necsora_core.testing import LocalIssuer
from necsora_core.usage import hour_of

CanRead = Annotated[Principal, Depends(require_scopes("notes:read", customer=True))]
NOW = datetime(2026, 12, 20, 10, 30, tzinfo=UTC)


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def parts(tmp_path, clock):
    engine = create_engine(f"sqlite:///{tmp_path / 'usage.db'}")
    metadata = MetaData()
    tables = UsageTables(metadata)
    metadata.create_all(engine)
    meter = UsageMeter(engine, tables, flush_interval=3600, clock=clock)
    return engine, tables, meter


@pytest.fixture
def issuer():
    return LocalIssuer(audience="notes")


@pytest.fixture
def client(parts, issuer):
    _, _, meter = parts
    settings = ComponentSettings(
        auth_mode="oidc",
        oidc_issuer_url="https://issuer.test",
        oidc_audience="notes",
        _env_file=None,
    )
    app = create_app(name="notes", version="1.0.0", settings=settings, usage=meter)
    router = APIRouter(prefix="/tenants/{tenantId}")

    @router.get("/notes")
    def list_notes(principal: CanRead, tenant: TenantDep):
        return {"items": []}

    @router.get("/missing")
    def missing(principal: CanRead, tenant: TenantDep):
        raise NotFound("nope")

    app.include_router(router, prefix="/v1")
    app.include_router(usage_router("notes"), prefix="/v1")
    issuer.install(app)
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def rows(meter, customer, **kwargs):
    return {
        (r.tenant_id, r.operation, r.hour): (r.requests, r.errors)
        for r in meter.usage(customer, **kwargs)
    }


def test_calls_are_counted_per_customer_tenant_and_operation(client, parts, issuer):
    _, _, meter = parts
    marco = issuer.headers(scopes=["notes:read"], customer="marco")
    for _ in range(3):
        client.get("/v1/tenants/fit-point/notes", headers=marco)
    client.get("/v1/tenants/other-gym/notes", headers=marco)
    client.get("/v1/tenants/fit-point/missing", headers=marco)

    hour = hour_of(NOW)
    assert rows(meter, "marco") == {
        ("fit-point", "GET /v1/tenants/{tenantId}/notes", hour): (3, 0),
        ("other-gym", "GET /v1/tenants/{tenantId}/notes", hour): (1, 0),
        ("fit-point", "GET /v1/tenants/{tenantId}/missing", hour): (1, 1),  # a 404 is an error
    }


def test_customers_never_see_each_other(client, parts, issuer):
    _, _, meter = parts
    client.get(
        "/v1/tenants/a/notes", headers=issuer.headers(scopes=["notes:read"], customer="marco")
    )
    client.get(
        "/v1/tenants/a/notes", headers=issuer.headers(scopes=["notes:read"], customer="luisa")
    )
    assert sum(r[0] for r in rows(meter, "marco").values()) == 1
    assert sum(r[0] for r in rows(meter, "luisa").values()) == 1
    assert rows(meter, "nobody") == {}


def test_only_authenticated_versioned_calls_are_counted(client, parts):
    _, _, meter = parts
    client.get("/health")
    client.get("/v1/tenants/a/notes")  # no token
    client.get("/v1/tenants/a/notes", headers={"Authorization": "Bearer junk"})
    meter.flush()
    engine, tables, _ = parts
    with engine.connect() as connection:
        assert connection.execute(select(func.count()).select_from(tables.hourly)).scalar() == 0


def test_hours_are_separate_buckets(client, parts, issuer, clock):
    _, _, meter = parts
    headers = issuer.headers(scopes=["notes:read"], customer="marco")
    client.get("/v1/tenants/a/notes", headers=headers)
    clock.now = NOW + timedelta(hours=1)
    client.get("/v1/tenants/a/notes", headers=headers)
    client.get("/v1/tenants/a/notes", headers=headers)
    counts = sorted(r[0] for r in rows(meter, "marco").values())
    assert counts == [1, 2]


def test_flushing_twice_adds_up(client, parts, issuer):
    _, _, meter = parts
    headers = issuer.headers(scopes=["notes:read"], customer="marco")
    client.get("/v1/tenants/a/notes", headers=headers)
    assert meter.flush() == 1
    client.get("/v1/tenants/a/notes", headers=headers)
    client.get("/v1/tenants/a/notes", headers=headers)
    assert meter.flush() == 1
    assert [r[0] for r in rows(meter, "marco").values()] == [3]


def test_two_instances_write_the_same_row(parts):
    engine, tables, first = parts
    second = UsageMeter(engine, tables, clock=first.clock)
    for meter, n in ((first, 2), (second, 5)):
        for _ in range(n):
            meter.record("marco", "a", "GET /v1/x", 200, 10)
        meter.flush()
    (only,) = first.usage("marco")
    assert (only.requests, only.errors, only.duration_ms) == (7, 0, 70)


def test_failed_writes_are_kept_for_the_next_attempt(parts, monkeypatch):
    _, _, meter = parts
    meter.record("marco", "a", "GET /v1/x", 200, 5)
    monkeypatch.setattr(meter, "_add", lambda *a: (_ for _ in ()).throw(RuntimeError("db down")))
    assert meter.flush() == 0
    monkeypatch.undo()
    assert meter.flush() == 1
    assert [r.requests for r in meter.usage("marco")] == [1]


def test_usage_endpoint_returns_only_my_usage(client, issuer):
    marco = issuer.headers(scopes=["notes:read"], customer="marco")
    luisa = issuer.headers(scopes=["notes:read"], customer="luisa")
    client.get("/v1/tenants/fit-point/notes", headers=marco)
    client.get("/v1/tenants/x/notes", headers=luisa)
    items = client.get("/v1/usage", headers=marco).json()["items"]
    assert [(i["tenantId"], i["operation"]) for i in items if "usage" not in i["operation"]] == [
        ("fit-point", "GET /v1/tenants/{tenantId}/notes")
    ]
    filtered = client.get("/v1/usage", params={"tenantId": "fit-point"}, headers=marco).json()
    assert {i["tenantId"] for i in filtered["items"]} == {"fit-point"}


def test_usage_endpoint_is_account_level_and_needs_a_customer(client, issuer):
    operation = client.app.openapi()["paths"]["/v1/usage"]["get"]
    assert operation["x-necsora-account-level"] is True
    no_customer = issuer.headers(scopes=["notes:read"], customer=None)
    assert client.get("/v1/usage", headers=no_customer).status_code == 403
    assert client.get("/v1/usage").status_code == 401
