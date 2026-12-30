"""The built frontend of a component."""

import base64

import pytest
from fastapi.testclient import TestClient

from necsora_core import ComponentSettings, ConfigurationError, create_app
from necsora_core.frontend import serve_frontend

KEY = "pk_test_" + base64.b64encode(b"sample.clerk.accounts.dev$").decode().rstrip("=")


@pytest.fixture
def built(tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<div id=root></div>")
    (tmp_path / "assets" / "app.js").write_text("app()")
    return str(tmp_path)


def app():
    return create_app(name="notes", version="1.0.0", settings=ComponentSettings(auth_mode="none"))


def test_pages_assets_and_configuration(built):
    component = app()
    serve_frontend(component, built, {"tenantId": "demo"}, clerk_key=KEY)
    with TestClient(component) as client:
        page = client.get("/")
        assert page.text == "<div id=root></div>"
        assert "https://sample.clerk.accounts.dev" in page.headers["content-security-policy"]
        assert '"tenantId": "demo"' in client.get("/config.js").text
        assert "immutable" in client.get("/assets/app.js").headers["cache-control"]
        assert client.get("/health").status_code == 200


def test_without_clerk_nothing_external_is_allowed(built):
    component = app()
    serve_frontend(component, built, {})
    with TestClient(component) as client:
        assert "clerk" not in client.get("/").headers["content-security-policy"]


def test_nothing_without_a_directory():
    component = app()
    serve_frontend(component, "", {})
    with TestClient(component) as client:
        assert client.get("/").status_code == 404


def test_a_secret_key_is_refused(built):
    with pytest.raises(ConfigurationError):
        serve_frontend(app(), built, {}, clerk_key="sk_test_secret")
