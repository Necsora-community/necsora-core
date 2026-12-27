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
# The usage endpoints show the last 24 hours by default, so the fake clock starts from today.
NOW = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)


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


# ---- call log ----------------------------------------------------------------------------


def call_rows(parts):
    engine, tables, meter = parts
    meter.flush()
    with engine.connect() as connection:
        return list(connection.execute(select(tables.calls).order_by(tables.calls.c.call_id)))


def test_every_versioned_call_is_logged_with_who_and_what(client, parts, issuer):
    headers = issuer.headers(
        scopes=["notes:read"], customer="marco", subject="user:7", actor="token:abc"
    )
    client.get("/v1/tenants/fit-point/notes?secret=1", headers=headers)
    client.get("/v1/tenants/fit-point/missing", headers=headers)
    first, second = call_rows(parts)
    assert (first.customer_id, first.tenant_id, first.subject, first.actor) == (
        "marco",
        "fit-point",
        "user:7",
        "token:abc",
    )
    assert (first.method, first.operation, first.path, first.status) == (
        "GET",
        "GET /v1/tenants/{tenantId}/notes",
        "/v1/tenants/fit-point/notes",
        200,
    )
    assert first.at == NOW.replace(tzinfo=None) or first.at == NOW
    assert first.correlation_id
    assert second.status == 404
    assert "secret" not in first.path  # never the query string


def test_unauthenticated_calls_are_logged_but_belong_to_nobody(client, parts):
    client.get("/health")  # not versioned
    client.get("/v1/tenants/a/notes")
    client.get("/v1/tenants/a/notes", headers={"Authorization": "Bearer junk"})
    rows = call_rows(parts)
    assert [(r.customer_id, r.subject, r.status) for r in rows] == [("", "", 401), ("", "", 401)]
    _, _, meter = parts
    assert meter.calls("") == []


def test_the_log_does_not_change_the_counters(client, parts, issuer):
    _, _, meter = parts
    client.get("/v1/tenants/a/notes", headers=issuer.headers(scopes=["notes:read"], customer="m"))
    assert [r.requests for r in meter.usage("m")] == [1]


def test_calls_endpoint_returns_only_my_calls_newest_first(client, issuer):
    marco = issuer.headers(scopes=["notes:read"], customer="marco", subject="user:1")
    luisa = issuer.headers(scopes=["notes:read"], customer="luisa", subject="user:2")
    client.get("/v1/tenants/a/notes", headers=marco)
    client.get("/v1/tenants/b/notes", headers=luisa)
    client.get("/v1/tenants/a/missing", headers=marco)
    items = client.get("/v1/calls", headers=marco).json()["items"]
    assert [i["path"] for i in items] == ["/v1/tenants/a/missing", "/v1/tenants/a/notes"]
    assert {i["subject"] for i in items} == {"user:1"}
    assert items[0]["tenantId"] == "a" and items[0]["durationMs"] >= 0


def test_calls_endpoint_filters_and_pages(client, issuer):
    headers = issuer.headers(scopes=["notes:read"], customer="marco")
    for _ in range(3):
        client.get("/v1/tenants/a/notes", headers=headers)
    client.get("/v1/tenants/b/notes", headers=headers)
    client.get("/v1/tenants/a/missing", headers=headers)

    first = client.get("/v1/calls", params={"limit": 2}, headers=headers).json()
    assert len(first["items"]) == 2 and first["nextCursor"] == first["items"][-1]["id"]
    second = client.get(
        "/v1/calls", params={"limit": 2, "cursor": first["nextCursor"]}, headers=headers
    ).json()
    third = client.get(
        "/v1/calls", params={"limit": 2, "cursor": second["nextCursor"]}, headers=headers
    ).json()
    seen = [i["id"] for page in (first, second, third) for i in page["items"]]
    assert len(seen) == len(set(seen)) == 5  # a call is logged once it has been answered
    assert third["nextCursor"] is None

    errors = client.get("/v1/calls", params={"errorsOnly": "true"}, headers=headers).json()
    assert [i["status"] for i in errors["items"]] == [404]
    only_b = client.get("/v1/calls", params={"tenantId": "b"}, headers=headers).json()
    assert [i["path"] for i in only_b["items"]] == ["/v1/tenants/b/notes"]


def test_calls_endpoint_is_account_level_and_needs_a_customer(client, issuer):
    operation = client.app.openapi()["paths"]["/v1/calls"]["get"]
    assert operation["operationId"] == "listCalls"
    assert operation["x-necsora-account-level"] is True
    no_customer = issuer.headers(scopes=["notes:read"], customer=None)
    assert client.get("/v1/calls", headers=no_customer).status_code == 403
    assert client.get("/v1/calls").status_code == 401


def test_old_calls_are_purged(parts, clock):
    _, _, meter = parts
    meter.retention_days = 90
    kwargs = dict(
        customer_id="m", tenant_id=None, subject="u", actor=None, method="GET",
        operation="GET /v1/x", path="/v1/x", status=200, duration_ms=1, correlation_id=None,
    )  # fmt: skip
    clock.now = NOW - timedelta(days=100)
    meter.record_call(**kwargs)
    clock.now = NOW - timedelta(days=10)
    meter.record_call(**kwargs)
    clock.now = NOW
    meter.flush()
    assert meter.purge() == 1
    assert len(meter.calls("m", since=NOW - timedelta(days=365))) == 1


def test_failed_call_writes_are_kept_and_bounded(parts, monkeypatch):
    _, _, meter = parts
    meter.max_pending_calls = 3
    kwargs = dict(
        customer_id="m", tenant_id=None, subject="u", actor=None, method="GET",
        operation="GET /v1/x", path="/v1/x", status=200, duration_ms=1, correlation_id=None,
    )  # fmt: skip
    monkeypatch.setattr(meter.engine, "begin", lambda: (_ for _ in ()).throw(RuntimeError("down")))
    for _ in range(5):
        meter.record_call(**kwargs)
    assert meter.flush_calls() == 0
    assert len(meter._calls) == 3  # the oldest two were dropped
    monkeypatch.undo()
    assert meter.flush_calls() == 3


def test_create_app_applies_the_configured_retention(parts):
    _, _, meter = parts
    settings = ComponentSettings(auth_mode="none", usage_call_retention_days=7, _env_file=None)
    create_app(name="notes", version="1", settings=settings, usage=meter)
    assert meter.retention_days == 7
