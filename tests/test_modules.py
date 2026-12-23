import io
import json
import urllib.error
import urllib.parse

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import MetaData, create_engine

from necsora_core import ComponentSettings, create_app
from necsora_core.modules import (
    HttpModules,
    ModuleInstallation,
    ModuleRegistry,
    ModuleTables,
    RegistryTables,
    installation_router,
    registry_router,
)
from necsora_core.testing import LocalIssuer
from necsora_core.versions import satisfies

SCOPES = [f"{n}:{v}" for n in ("identity", "members", "gym") for v in ("read", "write")]
BASE = "/v1/tenants/a/modules"


@pytest.fixture
def issuer():
    return LocalIssuer(audience="test")


@pytest.fixture
def events():
    return []


def make_app(name, issuer):
    app = create_app(name=name, version="1.0.0", settings=ComponentSettings(auth_mode="none"))
    issuer.install(app)
    return app


def make_module(tmp_path, issuer, events, name, version, requires=None, purge=True):
    engine = create_engine(f"sqlite:///{tmp_path}/{name}.db")
    metadata = MetaData()
    tables = ModuleTables(metadata)
    metadata.create_all(engine)
    installation = ModuleInstallation(
        engine,
        tables,
        name=name,
        version=version,
        requires=requires,
        on_install=lambda s, t, previous: events.append(("install", name, previous)),
        on_uninstall=lambda s, t: events.append(("uninstall", name)),
        on_purge=(lambda s, t: events.append(("purge", name))) if purge else None,
    )
    app = make_app(name, issuer)
    app.include_router(installation_router(installation), prefix="/v1")

    @app.get("/v1/tenants/{tenantId}/things", dependencies=[Depends(installation.require)])
    def things(tenantId: str):
        return []

    return installation, TestClient(app)


@pytest.fixture
def world(tmp_path, issuer, events, monkeypatch):
    """Two modules (members needs identity) and an application, talking through HttpModules."""
    modules = {
        "identity": make_module(tmp_path, issuer, events, "identity", "0.1.0", purge=False),
        "members": make_module(tmp_path, issuer, events, "members", "0.2.0", {"identity": "^0.1"}),
    }

    def urlopen(request, timeout):
        url = urllib.parse.urlsplit(request.full_url)
        response = modules[url.hostname][1].request(
            request.get_method(),
            url.path + (f"?{url.query}" if url.query else ""),
            content=request.data,
            headers=dict(request.header_items()),
        )
        if response.status_code >= 400:
            raise urllib.error.HTTPError(
                request.full_url, response.status_code, "", {}, io.BytesIO(response.content)
            )
        body = io.BytesIO(response.content)
        body.status = response.status_code
        return body

    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    engine = create_engine(f"sqlite:///{tmp_path}/app.db")
    metadata = MetaData()
    tables = RegistryTables(metadata)
    metadata.create_all(engine)
    http = HttpModules(
        url_for=lambda name: f"http://{name}" if name in modules else None,
        headers_for=lambda name, customer: issuer.headers(scopes=SCOPES, customer=customer),
    )
    app = make_app("gym", issuer)
    app.include_router(registry_router(ModuleRegistry(engine, tables, http), "gym"), prefix="/v1")
    client = TestClient(app, headers=issuer.headers(scopes=SCOPES))
    return client, modules


def listed(client):
    return {m["name"]: m["version"] for m in client.get(BASE).json()["items"]}


def test_a_dependency_must_be_installed_first(world, events):
    client, _ = world
    response = client.put(f"{BASE}/members")
    assert response.status_code == 409
    assert response.json()["missing"] == [
        {"name": "identity", "version": "^0.1", "installed": None}
    ]
    assert events == [] and listed(client) == {}

    assert client.put(f"{BASE}/identity").status_code == 200
    assert client.put(f"{BASE}/members").json() == {"name": "members", "version": "0.2.0"}
    assert listed(client) == {"identity": "0.1.0", "members": "0.2.0"}


def test_a_needed_module_cannot_be_uninstalled(world):
    client, _ = world
    client.put(f"{BASE}/identity")
    client.put(f"{BASE}/members")
    response = client.delete(f"{BASE}/identity")
    assert response.status_code == 409
    assert response.json()["requiredBy"] == ["members"]
    assert client.delete(f"{BASE}/members").status_code == 204
    assert client.delete(f"{BASE}/identity").status_code == 204
    assert listed(client) == {}


def test_uninstall_keeps_data_until_purged(world, events, issuer):
    client, modules = world
    client.put(f"{BASE}/identity")
    client.put(f"{BASE}/members")
    things = "/v1/tenants/a/things"
    headers = issuer.headers(scopes=SCOPES)
    assert modules["members"][1].get(things, headers=headers).status_code == 200

    events.clear()
    client.delete(f"{BASE}/members")
    assert modules["members"][1].get(things, headers=headers).status_code == 409
    client.put(f"{BASE}/members")
    assert events == [("uninstall", "members"), ("install", "members", "0.2.0")]

    events.clear()
    client.delete(f"{BASE}/members")
    assert client.delete(f"{BASE}/members?purge=true").status_code == 204
    client.put(f"{BASE}/members")
    assert events == [("uninstall", "members"), ("purge", "members"), ("install", "members", None)]


def test_purge_is_refused_without_a_hook(world):
    client, _ = world
    client.put(f"{BASE}/identity")
    assert client.delete(f"{BASE}/identity?purge=true").status_code == 409
    assert listed(client) == {"identity": "0.1.0"}


def test_upgrade_must_suit_the_modules_that_need_it(world, events):
    client, modules = world
    client.put(f"{BASE}/identity")
    client.put(f"{BASE}/members")
    events.clear()
    client.put(f"{BASE}/members")  # same version: nothing to do
    assert events == []

    modules["identity"][0].version = "0.2.0"
    assert client.put(f"{BASE}/identity").status_code == 409
    modules["identity"][0].version = "0.1.5"
    assert client.put(f"{BASE}/identity").status_code == 200
    assert events == [("install", "identity", "0.1.0")]
    assert listed(client)["identity"] == "0.1.5"


def test_tenants_and_customers_are_separate(world, issuer):
    client, _ = world
    client.put(f"{BASE}/identity")
    assert client.get("/v1/tenants/b/modules").json() == {"items": []}
    other = issuer.headers(scopes=SCOPES, customer="customer-2")
    assert client.get(BASE, headers=other).json() == {"items": []}
    assert client.put("/v1/tenants/b/modules/members").status_code == 409


def test_a_failing_hook_leaves_nothing_behind(world):
    client, modules = world

    def boom(session, tenant, previous):
        raise RuntimeError("boom")

    modules["identity"][0].on_install = boom
    with pytest.raises(RuntimeError):
        client.put(f"{BASE}/identity")
    assert listed(client) == {}


def test_unknown_module_and_missing_scope(world, issuer):
    client, _ = world
    assert client.put(f"{BASE}/nope").status_code == 404
    reader = issuer.headers(scopes=["gym:read"])
    assert client.put(f"{BASE}/identity", headers=reader).status_code == 403
    assert json.loads(client.get(BASE, headers=reader).content) == {"items": []}


def test_open_until_uninstalled(tmp_path, issuer, events):
    installation, client = make_module(tmp_path, issuer, events, "identity", "0.1.0")
    installation.open_until_uninstalled = True
    headers = issuer.headers(scopes=SCOPES)
    things, setup = "/v1/tenants/a/things", "/v1/tenants/a/installation"
    assert client.get(things, headers=headers).status_code == 200  # never installed

    assert client.delete(f"{setup}?purge=true", headers=headers).status_code == 204
    assert events == [("uninstall", "identity"), ("purge", "identity")]
    assert client.get(things, headers=headers).status_code == 409  # stays closed

    events.clear()
    client.put(setup, json={"installed": []}, headers=headers)
    assert events == [("install", "identity", None)]
    assert client.get(things, headers=headers).status_code == 200


@pytest.mark.parametrize(
    ("version", "spec", "expected"),
    [
        ("0.1.9", "^0.1", True),
        ("0.2.0", "^0.1", False),
        ("1.9.0", "^1.2", True),
        ("0.3.5", "~0.3.1", True),
        ("2.0.0", ">=1.0.0 <2.0.0", False),
        ("1.2.3", "1.2.3", True),
    ],
)
def test_version_ranges(version, spec, expected):
    assert satisfies(version, spec) is expected
