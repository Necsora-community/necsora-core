"""A component.yaml is deployed with what it requires."""

import json
from pathlib import Path

import yaml

from necsora_core.deployer.cli import main


def manifest(name: str, **extra) -> dict:
    return {
        "apiVersion": "necsora.com/v0",
        "kind": "Component",
        "metadata": {
            "name": name,
            "version": "1.2.0",
            "description": f"The {name} component",
            "license": "AGPL-3.0-only",
        },
        "runtime": {"image": f"example/{name}:1.2.0", "port": 8080},
        "provides": {"api": {"openapi": "./openapi.yaml"}, "ui": {"title": name.title()}},
        **extra,
    }


def write(folder: Path, document: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "component.yaml").write_text(yaml.safe_dump(document))


DB = {"name": "db", "type": "postgres"}


def project(tmp_path: Path, **root_extra) -> Path:
    """gym requires identity, published; identity requires notifications, published."""
    catalog = tmp_path / "catalog"
    write(
        catalog / "identity",
        manifest(
            "identity",
            config=[{"name": "IDENTITY_KEY", "description": "Key", "secret": True, "default": ""}],
            requires={
                "resources": [DB],
                "components": [{"name": "notifications", "version": "^1", "path": "/ignored"}],
            },
        ),
    )
    write(catalog / "notifications", manifest("notifications", requires={"resources": [DB]}))
    root = manifest(
        "gym",
        requires={
            "resources": [DB],
            "components": [
                {"name": "identity", "version": "^1.2", "secretRef": ["IDENTITY_KEY"]},
            ],
        },
        config=[{"name": "GYM_KEY", "description": "Key of the gym", "secret": True}],
        **root_extra,
    )
    write(tmp_path / "gym", root)
    (tmp_path / "gym" / "Dockerfile").write_text("FROM scratch\n")
    return tmp_path / "gym" / "component.yaml"


def deploy(tmp_path: Path, component: Path) -> int:
    return main(
        [str(component), "--components", str(tmp_path / "catalog"), "-o", str(tmp_path / "out")]
    )


def test_the_root_and_everything_it_requires(tmp_path):
    assert deploy(tmp_path, project(tmp_path)) == 0
    services = yaml.safe_load((tmp_path / "out" / "docker-compose.yaml").read_text())["services"]
    assert set(services) == {"db", "gym", "identity", "notifications", "gateway"}
    assert services["gym"]["build"]["context"] == str((tmp_path / "gym").resolve())
    assert services["gym"]["environment"]["GYM_KEY"] == "${GYM_KEY:-}"
    assert services["identity"]["environment"]["IDENTITY_KEY"].startswith("${IDENTITY_KEY:?")


def test_the_gateway_serves_each_under_its_path_and_the_root_last(tmp_path):
    assert deploy(tmp_path, project(tmp_path)) == 0
    caddy = (tmp_path / "out" / "Caddyfile").read_text()
    assert "redir /identity /identity/" in caddy
    # a deeper mention does not choose the path
    assert "handle_path /notifications/*" in caddy and "/ignored" not in caddy
    assert caddy.index("handle_path /identity/*") < caddy.index("reverse_proxy gym:8080")
    screens = json.loads(caddy.split("respond `")[1].split("`")[0])["items"]
    assert {(s["title"], s["path"]) for s in screens} == {
        ("Gym", "/"),
        ("Identity", "/identity/"),
        ("Notifications", "/notifications/"),
    }


def test_a_component_alone_runs(tmp_path):
    write(tmp_path / "solo", manifest("solo"))
    assert deploy(tmp_path, tmp_path / "solo" / "component.yaml") == 0


def test_a_missing_requirement_is_reported(tmp_path, capsys):
    component = project(tmp_path)
    (tmp_path / "catalog" / "notifications" / "component.yaml").unlink()
    assert deploy(tmp_path, component) == 1
    assert "notifications" in capsys.readouterr().err


def test_a_version_that_does_not_fit_is_reported(tmp_path, capsys):
    component = project(tmp_path)
    write(tmp_path / "catalog" / "notifications", manifest("notifications"))
    identity = tmp_path / "catalog" / "identity" / "component.yaml"
    identity.write_text(identity.read_text().replace("version: ^1\n", "version: ^2\n"))
    assert deploy(tmp_path, component) == 1
    assert "^2" in capsys.readouterr().err
