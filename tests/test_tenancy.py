"""The application tenant in the path, the customer tenant in the token."""

from typing import Annotated

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient

from necsora_core import (
    TENANT_ID_PATTERN,
    ComponentSettings,
    Principal,
    TenantDep,
    create_app,
    require_scopes,
)
from necsora_core.testing import LocalIssuer

CanRead = Annotated[Principal, Depends(require_scopes("notes:read", customer=True))]


def build():
    settings = ComponentSettings(
        auth_mode="oidc",
        oidc_issuer_url="https://issuer.test",
        oidc_audience="notes",
        _env_file=None,
    )
    app = create_app(name="notes", version="1.0.0", settings=settings)
    router = APIRouter(prefix="/tenants/{tenantId}")
    store: dict[tuple[str, str], list[str]] = {}

    @router.put("/notes/{text}", status_code=201)
    def add(text: str, principal: CanRead, tenant: TenantDep):
        store.setdefault(tenant.key, []).append(text)
        return {"customer": tenant.customer_id, "tenant": tenant.id}

    @router.get("/notes")
    def list_notes(principal: CanRead, tenant: TenantDep):
        return {"items": store.get(tenant.key, [])}

    app.include_router(router, prefix="/v1")
    return app


@pytest.fixture
def issuer():
    return LocalIssuer(audience="notes")


@pytest.fixture
def client(issuer):
    app = build()
    issuer.install(app)
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c


def test_tenant_comes_from_the_path_and_customer_from_the_token(client, issuer):
    headers = issuer.headers(scopes=["notes:read"], customer="marco")
    response = client.put("/v1/tenants/fit-point/notes/hello", headers=headers)
    assert response.status_code == 201
    assert response.json() == {"customer": "marco", "tenant": "fit-point"}


def test_same_tenant_id_under_two_customers_is_two_tenants(client, issuer):
    marco = issuer.headers(scopes=["notes:read"], customer="marco")
    luisa = issuer.headers(scopes=["notes:read"], customer="luisa")
    client.put("/v1/tenants/shared/notes/from-marco", headers=marco)
    client.put("/v1/tenants/shared/notes/from-luisa", headers=luisa)
    assert client.get("/v1/tenants/shared/notes", headers=marco).json() == {"items": ["from-marco"]}
    assert client.get("/v1/tenants/shared/notes", headers=luisa).json() == {"items": ["from-luisa"]}
    assert client.get("/v1/tenants/other/notes", headers=marco).json() == {"items": []}


def test_a_token_without_customer_is_refused(client, issuer):
    headers = issuer.headers(scopes=["notes:read"], customer=None)
    response = client.get("/v1/tenants/fit-point/notes", headers=headers)
    assert response.status_code == 403


def test_requires_a_token(client):
    assert client.get("/v1/tenants/fit-point/notes").status_code == 401


@pytest.mark.parametrize("bad", ["-x", "has space", "x" * 65, "a%2Fb", ".hidden", "ünï"])
def test_tenant_id_is_validated(client, issuer, bad):
    response = client.get(f"/v1/tenants/{bad}/notes", headers=issuer.headers(scopes=["notes:read"]))
    assert response.status_code in (404, 422), bad


def test_good_tenant_ids_are_accepted(client, issuer):
    headers = issuer.headers(scopes=["notes:read"])
    for good in ["a", "fit-point", "org_8k2", "A1.b:c", "x" * 64]:
        assert client.get(f"/v1/tenants/{good}/notes", headers=headers).status_code == 200, good


def test_openapi_declares_the_tenant_parameter_with_the_standard_pattern(client):
    spec = client.app.openapi()
    for path, item in spec["paths"].items():
        if not path.startswith("/v1/"):
            continue
        for operation in item.values():
            tenant = next(p for p in operation["parameters"] if p["name"] == "tenantId")
            assert tenant["in"] == "path"
            assert tenant["schema"]["pattern"] == TENANT_ID_PATTERN


def test_mcp_tools_take_the_tenant_as_an_argument(client):
    from necsora_core.mcp_tools import operations_from_openapi

    tools = operations_from_openapi(client.app.openapi())
    for tool in tools.values():
        assert "tenantId" in tool.input_schema["properties"]
        assert "tenantId" in tool.input_schema["required"]
