from pathlib import Path

import pytest
import yaml

from necsora_core.conventions import (
    best_version,
    check_application,
    check_component,
    check_tenant_paths,
    is_valid_range,
    normalize_tag,
    satisfies,
    validate_document,
)
from necsora_core.conventions.cli import main
from necsora_core.conventions.rules import TENANT_ID_PATTERN

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def manifest(name: str) -> dict:
    return yaml.safe_load((EXAMPLES / "components" / name / "component.yaml").read_text())


def test_examples_pass_the_cli():
    files = [str(p) for p in EXAMPLES.glob("components/*/component.yaml")]
    files += [str(p) for p in EXAMPLES.glob("events/*.json")]
    assert main([*files, "--components", str(EXAMPLES / "components")]) == 0


def test_file_lookup_is_pluggable():
    doc = manifest("notifications")
    present = {"./api/openapi.yaml", "./events/notification.sent.json"}
    errors = check_component(doc, check_files=True, file_exists=lambda ref: ref in present)
    assert errors == ["referenced file not found: ./events/notification.failed.json"]


def test_naming_rules():
    doc = manifest("notifications")
    doc["provides"]["events"][0]["type"] = "com.necsora.other.notification.sent"
    assert any("must start with 'com.necsora.notifications.'" in e for e in check_component(doc))


def test_local_sources_need_a_base():
    app = yaml.safe_load((Path(__file__).parent / "fixtures" / "composition.yaml").read_text())
    catalog = {n: manifest(n) for n in ("identity", "notifications", "agent-runner")}
    errors = check_application(app, None, catalog)
    assert any("local source" in e for e in errors)


@pytest.mark.parametrize(
    ("version", "spec", "ok"),
    [
        ("0.1.3", "^0.1", True),
        ("0.2.0", "^0.1", False),
        ("1.4.0", "^1.2", True),
        ("1.5.0", ">=1.0.0 <2.0.0", True),
        ("2.0.0", ">=1.0.0 <2.0.0", False),
    ],
)
def test_satisfies(version, spec, ok):
    assert satisfies(version, spec) is ok


def test_version_helpers():
    assert normalize_tag("v1.2.3") == "1.2.3"
    assert normalize_tag("release-1") is None
    versions = ["0.1.0", "0.1.5", "0.2.0-rc.1", "0.2.0", "1.0.0"]
    assert best_version(versions, "^0.1") == "0.1.5"
    assert best_version(versions, "latest") == "1.0.0"
    assert best_version(["0.2.0-rc.1", "0.2.0"], None) == "0.2.0"
    assert best_version(versions, "^3") is None


def test_invalid_ranges_are_reported_not_raised():
    assert is_valid_range(">=1.0.0 <2.0.0") and is_valid_range("^0.1") and is_valid_range("1")
    assert not is_valid_range("abc") and not is_valid_range("") and not is_valid_range("^^1")
    with pytest.raises(ValueError):
        satisfies("1.0.0", "garbage")
    assert best_version(["1.0.0"], "garbage") is None
    app = {
        "apiVersion": "necsora.com/v0",
        "kind": "Application",
        "metadata": {"name": "x", "version": "0.1.0", "description": "x"},
        "components": [{"name": "notifications", "version": "not-a-range"}],
    }
    errors = check_application(app, None, {"notifications": manifest("notifications")})
    assert errors == ["component 'notifications': invalid version range 'not-a-range'"]


@pytest.mark.parametrize(
    "cost",
    [
        {"model": "free"},
        {"model": "flat", "currency": "EUR", "price": 20, "period": "month"},
        {"model": "usage", "currency": "EUR", "price": 0.002, "unit": "request", "freeQuota": 10},
    ],
)
def test_valid_cost_policies(cost):
    doc = manifest("notifications")
    doc["cost"] = cost
    assert check_component(doc) == []


@pytest.mark.parametrize(
    "cost",
    [
        {},  # model is required
        {"model": "cheap"},
        {"model": "usage", "currency": "EUR", "price": 1},  # unit missing
        {"model": "usage", "currency": "euro", "price": 1, "unit": "request"},
        {"model": "usage", "currency": "EUR", "price": -1, "unit": "request"},
        {"model": "flat", "currency": "EUR", "price": 20},  # period missing
        {"model": "free", "price": 1},  # a free component has no price
        {"model": "free", "surprise": True},
    ],
)
def test_invalid_cost_policies(cost):
    doc = manifest("notifications")
    doc["cost"] = cost
    assert check_component(doc) != []


def test_cost_is_optional():
    assert "cost" not in manifest("notifications")
    assert check_component(manifest("notifications")) == []


TENANT_PARAM = {
    "name": "tenantId",
    "in": "path",
    "required": True,
    "schema": {"type": "string", "pattern": TENANT_ID_PATTERN},
}


def openapi(paths: dict) -> dict:
    return {"openapi": "3.1.0", "paths": paths}


def test_tenant_paths_accept_the_convention():
    spec = openapi(
        {
            "/v1/tenants/{tenantId}/members": {
                "get": {"operationId": "listMembers", "parameters": [TENANT_PARAM]},
                "post": {"operationId": "addMember", "parameters": [TENANT_PARAM]},
            },
            "/v1/usage": {"get": {"operationId": "getUsage", "x-necsora-account-level": True}},
            "/health": {"get": {"operationId": "health"}},
        }
    )
    assert check_tenant_paths(spec) == []


def test_tenant_paths_reject_what_breaks_it():
    spec = openapi(
        {
            "/v1/members": {"get": {"operationId": "listMembers"}},
            "/v1/tenants/{tenantId}/usage": {
                "get": {"operationId": "getUsage", "x-necsora-account-level": True}
            },
            "/v1/tenants/{tenantId}/things": {"get": {"operationId": "listThings"}},
            "/v1/tenants/{tenantId}/stuff": {
                "get": {
                    "operationId": "listStuff",
                    "parameters": [{**TENANT_PARAM, "schema": {"type": "string"}}],
                }
            },
        }
    )
    errors = check_tenant_paths(spec)
    assert len(errors) == 4
    assert "GET /v1/members: must be under /vN/tenants/{tenantId}/" in errors[0]
    assert "account-level operation must not be under" in errors[1]
    assert "'tenantId' is not declared" in errors[2]
    assert "must use the pattern" in errors[3]


def test_tenant_id_pattern():
    import re

    ok = ["fit-point", "org_8k2", "a", "A1.b:c", "x" * 64]
    bad = ["", "-x", "has space", "slash/inside", "x" * 65, "ünï"]
    assert all(re.match(TENANT_ID_PATTERN, v) for v in ok)
    assert not any(re.match(TENANT_ID_PATTERN, v) for v in bad)


def test_multi_tenant_manifest_checks_its_openapi_file(tmp_path):
    doc = manifest("notifications")
    doc["security"]["tenancy"] = "multi"
    (tmp_path / "api").mkdir()
    (tmp_path / "events").mkdir()
    (tmp_path / "api" / "openapi.yaml").write_text(
        yaml.safe_dump(openapi({"/v1/notifications": {"get": {"operationId": "list"}}}))
    )
    for ev in doc["provides"].get("events", []):
        (tmp_path / ev["schema"]).write_text("{}")
    errors = check_component(doc, tmp_path, check_files=True)
    assert errors and "must be under /vN/tenants/{tenantId}/" in errors[0]
    doc["security"]["tenancy"] = "single"
    assert check_component(doc, tmp_path, check_files=True) == []


def test_an_application_manifest_is_refused():
    kind, errors = validate_document({"kind": "Application"})
    assert kind == "Application" and "component.yaml" in errors[0]
