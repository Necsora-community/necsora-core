"""A component deployed with everything it requires.

The component being deployed is the root: it is built from its folder and served at ``/``. What it
requires, directly or not, runs once each, under its own path. The result has the shape of an
``application.yaml``, so that validation and generation are the same for both.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import yaml

# fields of a required component that say how it runs here: only the root's are applied
RUN_FIELDS = ("config", "secretRef", "bindings")

Lookup = Callable[[list[dict[str, Any]]], Mapping[str, dict[str, Any]]]


class CompositionError(Exception):
    pass


def _load(folder: Path) -> dict[str, Any]:
    path = folder / "component.yaml"
    if not path.exists():
        raise CompositionError(f"manifest not found at {path}")
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _variables(manifest: Mapping[str, Any]) -> tuple[dict[str, str], list[str]]:
    """The root has nobody who sets its variables: they come from the environment. Those with a
    default keep it."""
    optional: dict[str, str] = {}
    required: list[str] = []
    for variable in manifest.get("config", []):
        if "default" in variable:
            continue
        name = variable["name"]
        if variable.get("required"):
            required.append(name)
        else:
            optional[name] = f"${{{name}:-}}"
    return optional, required


def compose_component(
    root: dict[str, Any], base: Path, lookup: Lookup
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """The application made of ``root`` and what it requires, and the manifests found through
    ``lookup`` (component name -> manifest, for entries that name a version range)."""
    name = root["metadata"]["name"]
    config, secrets = _variables(root)
    root_entry: dict[str, Any] = {"name": name, "source": "."}
    if config:
        root_entry["config"] = config
    if secrets:
        root_entry["secretRef"] = secrets

    direct = {r["name"]: r for r in root.get("requires", {}).get("components", [])}
    entries: dict[str, dict[str, Any]] = {name: root_entry}
    manifests: dict[str, dict[str, Any]] = {name: root}
    found: dict[str, dict[str, Any]] = {}
    paths: dict[str, str] = {name: "/"}

    # breadth first, so that what the root says about a component wins over deeper mentions
    level: list[tuple[dict[str, Any], Path]] = [(r, base) for r in direct.values()]
    while level:
        fresh: dict[str, tuple[dict[str, Any], Path]] = {}
        for reference, folder in level:
            if reference["name"] not in entries:
                fresh.setdefault(reference["name"], (reference, folder))
        wanted = [
            {"name": n, "version": r["version"]}
            for n, (r, _) in fresh.items()
            if "source" not in direct.get(n, r)
        ]
        answer = dict(lookup(wanted)) if wanted else {}
        found |= answer

        level = []
        for dependency, (reference, folder) in fresh.items():
            said = direct.get(dependency, reference)
            entry: dict[str, Any] = {"name": dependency}
            if "source" in said:
                source = ((base if dependency in direct else folder) / said["source"]).resolve()
                entry["source"] = str(source)
                manifest = _load(source)
                below = source
            elif dependency in answer:
                entry["version"] = said["version"]
                manifest = answer[dependency]
                below = None
            else:
                raise CompositionError(
                    f"component '{dependency}' {said['version']}: not found in --components "
                    "nor in the catalog"
                )
            if dependency in direct:
                entry |= {k: said[k] for k in RUN_FIELDS if k in said}
            entries[dependency] = entry
            manifests[dependency] = manifest
            paths[dependency] = direct.get(dependency, {}).get("path", f"/{dependency}")
            for nested in manifest.get("requires", {}).get("components", []):
                if "source" in nested and below is None:
                    raise CompositionError(
                        f"'{dependency}' is published: it cannot require '{nested['name']}' "
                        "from a local source"
                    )
                level.append((nested, below or base))

    resources: dict[str, str] = {}
    for component, manifest in manifests.items():
        for resource in manifest.get("requires", {}).get("resources", []):
            known = resources.setdefault(resource["name"], resource["type"])
            if known != resource["type"]:
                raise CompositionError(
                    f"'{component}': resource '{resource['name']}' is {resource['type']}, "
                    f"elsewhere it is {known}"
                )

    gateway: dict[str, Any] = {
        "routes": [
            {"component": n, "path": paths[n]}
            for n, m in manifests.items()
            if "api" in m.get("provides", {}) or "ui" in m.get("provides", {})
        ]
    }
    if "host" in root.get("gateway", {}):
        gateway["host"] = root["gateway"]["host"]

    metadata = {k: root["metadata"][k] for k in ("name", "version", "description")}
    application = {
        "apiVersion": root["apiVersion"],
        "kind": "Application",
        "metadata": metadata,
        "resources": [{"name": n, "type": t} for n, t in resources.items()],
        "components": list(entries.values()),
        "gateway": gateway,
    }
    return application, found
