import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import ClassVar

import pytest
import yaml

from necsora_core.deployer.catalog import CatalogClient, CatalogError
from necsora_core.deployer.cli import main

GYM = Path(__file__).parent / "fixtures" / "gym"


def _manifest(name: str) -> dict:
    return yaml.safe_load((GYM / "components" / name / "component.yaml").read_text())


class FakeCatalog(BaseHTTPRequestHandler):
    seen: ClassVar[list[tuple[str, str, str | None]]] = []
    conflicts: ClassVar[list] = []

    def log_message(self, *args):  # silence
        pass

    def _send(self, status: int, body: dict):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.seen.append(("POST", self.path, self.headers.get("Authorization")))
        names = [c["name"] for c in body["components"]]
        self._send(
            200,
            {
                "components": [{"name": n, "version": "0.1.0", "requestedBy": []} for n in names],
                "added": [],
                "conflicts": self.conflicts,
            },
        )

    def do_GET(self):
        self.seen.append(("GET", self.path, self.headers.get("Authorization")))
        name = self.path.split("/")[3]
        if name not in ("identity", "notifications"):
            return self._send(404, {"title": "not found"})
        self._send(
            200,
            {"component": name, "version": "0.1.0", "status": "valid", "manifest": _manifest(name)},
        )


@pytest.fixture
def catalog():
    FakeCatalog.seen, FakeCatalog.conflicts = [], []
    server = HTTPServer(("127.0.0.1", 0), FakeCatalog)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", FakeCatalog
    server.shutdown()


def test_client_resolves_then_fetches_manifests(catalog):
    url, fake = catalog
    found = CatalogClient(url, token="t0k").manifests_for(
        [{"name": "identity", "version": "^0.1"}, {"name": "notifications", "version": "^0.1"}]
    )
    assert set(found) == {"identity", "notifications"}
    assert fake.seen[0][:2] == ("POST", "/v1/resolutions")
    assert all(auth == "Bearer t0k" for _, _, auth in fake.seen)


def test_conflicts_are_an_error(catalog):
    url, fake = catalog
    fake.conflicts = [
        {"component": "identity", "reason": "no version satisfies ^9", "constraints": []}
    ]
    with pytest.raises(CatalogError, match="no version satisfies"):
        CatalogClient(url).manifests_for([{"name": "identity", "version": "^9"}])


def test_unreachable_catalog_is_an_error():
    with pytest.raises(CatalogError):
        CatalogClient("http://127.0.0.1:1").resolve([{"name": "identity", "version": None}])


def test_cli_reads_manifests_from_the_catalog(catalog, tmp_path):
    url, fake = catalog
    code = main([str(GYM / "application.yaml"), "--catalog", url, "-o", str(tmp_path)])
    assert code == 0
    services = yaml.safe_load((tmp_path / "docker-compose.yaml").read_text())["services"]
    assert "notifications" in services and "gym-manager" in services
    assert not any(
        path.endswith("/gym-manager/versions/0.1.0/manifest") for _, path, _ in fake.seen
    )


def test_folder_is_used_before_the_catalog(catalog, tmp_path):
    url, fake = catalog
    code = main(
        [
            str(GYM / "application.yaml"),
            "--components",
            str(GYM / "components"),
            "--catalog",
            url,
            "-o",
            str(tmp_path),
        ]
    )
    assert code == 0
    assert fake.seen == []


def test_missing_components_without_a_catalog_say_so(tmp_path, capsys):
    code = main([str(GYM / "application.yaml"), "-o", str(tmp_path)])
    assert code == 1
    assert "no --catalog given" in capsys.readouterr().err
