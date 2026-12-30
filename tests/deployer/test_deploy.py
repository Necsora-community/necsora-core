from pathlib import Path

import pytest
import yaml

from necsora_core.deployer.cli import main

GYM = Path(__file__).parent / "fixtures" / "gym"
ROOT = GYM / "gym-manager" / "component.yaml"


@pytest.fixture
def compose(tmp_path):
    out = tmp_path / "out"
    code = main([str(ROOT), "--components", str(GYM / "components"), "-o", str(out)])
    assert code == 0
    return yaml.safe_load((out / "docker-compose.yaml").read_text()), out


def test_one_service_per_component_and_resource(compose):
    doc, _ = compose
    assert set(doc["services"]) == {
        "db",
        "bus",
        "mail",
        "identity",
        "notifications",
        "gym-manager",
        "gateway",
    }


def test_resource_urls_and_config(compose):
    env = compose[0]["services"]["notifications"]["environment"]
    assert env["DB_URL"] == "postgresql://app:app@db:5432/app"
    assert env["BUS_URL"] == "nats://bus:4222"
    assert env["MAIL_URL"] == "smtp://mail:1025"
    assert env["NOTIFICATIONS_DEFAULT_SENDER"] == "info@palestre.example"
    assert env["AUTH_MODE"] == "none"


def test_secret_comes_from_the_environment_not_the_file(compose):
    doc, out = compose
    assert doc["services"]["identity"]["environment"]["IDENTITY_SIGNING_KEY"].startswith(
        "${IDENTITY_SIGNING_KEY:?"
    )
    assert "IDENTITY_SIGNING_KEY=" in (out / ".env.example").read_text()


def test_only_the_gateway_is_published(compose):
    doc, out = compose
    services = doc["services"]
    assert services["gateway"]["ports"] == ["${GATEWAY_PORT:-8000}:80"]
    assert all("ports" not in services[n] for n in ("identity", "gym-manager", "notifications"))
    caddyfile = (out / "Caddyfile").read_text()
    assert "handle_path /auth/*" in caddyfile
    assert "handle_path /notifications/*" in caddyfile
    assert "reverse_proxy gym-manager:8080" in caddyfile


def build(tmp_path, *options):
    args = [str(ROOT), "--components", str(GYM / "components")]
    return main([*args, "-o", str(tmp_path), *options])


def test_oidc_reads_the_issuer_from_the_environment(tmp_path):
    assert build(tmp_path, "--auth", "oidc") == 0
    doc = yaml.safe_load((tmp_path / "docker-compose.yaml").read_text())
    env = doc["services"]["identity"]["environment"]
    assert env["AUTH_MODE"] == "oidc"
    assert env["OIDC_ISSUER_URL"].startswith("${OIDC_ISSUER_URL:?")
    assert "OIDC_AUDIENCE=" in (tmp_path / ".env.example").read_text()


def test_production(tmp_path):
    out = tmp_path / "out"
    assert build(out, "--target", "production") == 0
    doc = yaml.safe_load((out / "docker-compose.yaml").read_text())
    services = doc["services"]
    assert "mail" not in services
    assert services["notifications"]["environment"]["MAIL_URL"].startswith("${MAIL_URL:?")
    assert "mail" not in services["notifications"]["depends_on"]
    assert services["identity"]["environment"]["AUTH_MODE"] == "oidc"
    assert "${POSTGRES_PASSWORD:?" in services["identity"]["environment"]["DB_URL"]
    assert services["gateway"]["ports"] == ["80:80", "443:443"]
    assert all(s["restart"] == "unless-stopped" for s in services.values())
    caddyfile = (out / "Caddyfile").read_text()
    assert "{$GATEWAY_HOST} {" in caddyfile


def test_production_refuses_no_authentication(tmp_path, capsys):
    assert build(tmp_path, "--target", "production", "--auth", "none") == 1
    assert "--auth oidc" in capsys.readouterr().err


def test_startup_order(compose):
    services = compose[0]["services"]
    assert services["identity"]["depends_on"]["db"] == {"condition": "service_healthy"}
    assert services["gym-manager"]["depends_on"]["identity"] == {"condition": "service_started"}


def changed_gym(tmp_path, change) -> Path:
    """A copy of the gym component with its manifest changed."""
    folder = tmp_path / "gym-manager"
    folder.mkdir()
    doc = yaml.safe_load(ROOT.read_text())
    change(doc)
    (folder / "component.yaml").write_text(yaml.safe_dump(doc))
    return folder / "component.yaml"


def test_invalid_composition_is_not_generated(tmp_path, capsys):
    def without_the_signing_key(doc):
        del doc["requires"]["components"][0]["secretRef"]

    app = changed_gym(tmp_path, without_the_signing_key)
    code = main([str(app), "--components", str(GYM / "components"), "-o", str(tmp_path / "o")])
    assert code == 1
    assert "IDENTITY_SIGNING_KEY" in capsys.readouterr().err
    assert not (tmp_path / "o").exists()


def test_unsupported_resource_is_reported(tmp_path, capsys):
    def with_a_model(doc):
        doc["requires"]["resources"].append({"name": "model", "type": "llm"})

    app = changed_gym(tmp_path, with_a_model)
    code = main([str(app), "--components", str(GYM / "components"), "-o", str(tmp_path / "o")])
    assert code == 1
    assert "llm" in capsys.readouterr().err


def test_an_application_manifest_is_refused(tmp_path, capsys):
    app = tmp_path / "application.yaml"
    app.write_text("kind: Application\n")
    with pytest.raises(SystemExit):
        main([str(app), "-o", str(tmp_path / "o")])
    assert "not a component.yaml" in capsys.readouterr().err
