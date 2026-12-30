"""Validation rules of the Necsora conventions (schemas + naming and composition rules).

Used by the CLI (`necsora-validate`), by CI and by the catalog.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from importlib import resources as _resources
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource


def _schema_dir() -> Path:
    """Schemas ship inside the package; in a source checkout they live in <repo>/schemas."""
    packaged = Path(str(_resources.files("necsora_core.conventions") / "schemas"))
    if packaged.is_dir():
        return packaged
    return Path(__file__).resolve().parents[3] / "schemas"


SCHEMAS = _schema_dir()


# --------------------------------------------------------------------------- schemas


def load_registry() -> tuple[Registry, dict[str, dict]]:
    schemas = {}
    resources = []
    for path in SCHEMAS.glob("*.schema.json"):
        schema = json.loads(path.read_text(encoding="utf-8"))
        schemas[path.name] = schema
        resources.append((schema["$id"], Resource.from_contents(schema)))
    return Registry().with_resources(resources), schemas


REGISTRY, SCHEMA_FILES = load_registry()


def schema_errors(doc: dict, schema_file: str) -> list[str]:
    validator = Draft202012Validator(
        SCHEMA_FILES[schema_file], registry=REGISTRY, format_checker=FormatChecker()
    )
    out = []
    for err in sorted(validator.iter_errors(doc), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in err.absolute_path) or "(root)"
        out.append(f"schema: {where}: {err.message}")
    return out


# --------------------------------------------------------------------------- versions


def parse_version(text: str) -> tuple[int, int, int]:
    core = re.split(r"[-+]", text.strip(), maxsplit=1)[0]
    parts = [int(p) for p in core.split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])  # type: ignore[return-value]


def _caret_upper(text: str) -> tuple[int, int, int]:
    given = text.split(".")
    major, minor, patch = parse_version(text)
    if major > 0 or len(given) == 1:
        return (major + 1, 0, 0)
    if minor > 0 or len(given) == 2:
        return (0, minor + 1, 0)
    return (0, 0, patch + 1)


_RANGE_CLAUSE = re.compile(
    r"^(\^|~|>=|<=|>|<|=)?(0|[1-9]\d*)(\.(0|[1-9]\d*)){0,2}(-[0-9A-Za-z.-]+)?$"
)


def is_valid_range(spec: str) -> bool:
    """True for ranges such as 1.2.3, ^1.2, ~0.3.1, >=1.0.0 <2.0.0."""
    clauses = spec.split()
    return bool(clauses) and all(_RANGE_CLAUSE.match(c) for c in clauses)


def satisfies(version: str, spec: str) -> bool:
    """Supports: 1.2.3, ^1.2, ~1.2.3, >=1.0.0, <2.0.0 and space-separated combinations.
    Raises ValueError for a malformed range (check with ``is_valid_range`` first)."""
    if not is_valid_range(spec):
        raise ValueError(f"invalid version range: {spec!r}")
    v = parse_version(version)
    for clause in spec.split():
        if clause.startswith("^"):
            base = clause[1:]
            if not (parse_version(base) <= v < _caret_upper(base)):
                return False
        elif clause.startswith("~"):
            base = clause[1:]
            major, minor, _ = parse_version(base)
            upper = (major, minor + 1, 0) if len(base.split(".")) > 1 else (major + 1, 0, 0)
            if not (parse_version(base) <= v < upper):
                return False
        else:
            m = re.match(r"^(>=|<=|>|<|=)?(.+)$", clause)
            op, target = (m.group(1) or "="), parse_version(m.group(2))
            ok = {
                ">=": v >= target,
                "<=": v <= target,
                ">": v > target,
                "<": v < target,
                "=": v == target,
            }[op]
            if not ok:
                return False
    return True


# --------------------------------------------------------------------------- rules


TENANT_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$"
HTTP_METHODS = ("get", "post", "put", "patch", "delete")
ACCOUNT_LEVEL = "x-necsora-account-level"


def check_tenant_paths(spec: dict) -> list[str]:
    """Rules of a multi-tenant OpenAPI file: every versioned operation lives under
    /vN/tenants/{tenantId}/, unless it declares x-necsora-account-level: true, and the
    tenantId path parameter uses the standard pattern."""
    errors: list[str] = []
    for path, item in spec.get("paths", {}).items():
        if not re.match(r"^/v\d+/", path):
            continue
        under_tenant = re.match(r"^/v\d+/tenants/\{tenantId\}(/|$)", path) is not None
        for method in HTTP_METHODS:
            operation = item.get(method)
            if operation is None:
                continue
            where = f"{method.upper()} {path}"
            if operation.get(ACCOUNT_LEVEL) is True:
                if under_tenant:
                    errors.append(
                        f"{where}: an account-level operation must not be under "
                        "/tenants/{tenantId}"
                    )
                continue
            if not under_tenant:
                errors.append(
                    f"{where}: must be under /vN/tenants/{{tenantId}}/ "
                    f"(or declare {ACCOUNT_LEVEL}: true)"
                )
                continue
            params = [*item.get("parameters", []), *operation.get("parameters", [])]
            tenant = next((p for p in params if p.get("name") == "tenantId"), None)
            if tenant is None or tenant.get("in") != "path":
                errors.append(f"{where}: the path parameter 'tenantId' is not declared")
            elif tenant.get("schema", {}).get("pattern") != TENANT_ID_PATTERN:
                errors.append(f"{where}: 'tenantId' must use the pattern {TENANT_ID_PATTERN}")
    return errors


def env_prefix(name: str) -> str:
    return name.upper().replace("-", "_") + "_"


FileExists = Callable[[str], bool]


def check_component(
    doc: dict,
    base: Path | None = None,
    check_files: bool = False,
    *,
    file_exists: FileExists | None = None,
) -> list[str]:
    """Validate a component manifest.

    Referenced files (OpenAPI, event schemas) are checked when ``check_files`` is true,
    relative to ``base``, or through ``file_exists`` (e.g. a lookup in a git repository)."""
    if check_files and file_exists is None:
        if base is None:
            raise ValueError("check_files needs base or file_exists")
        root = base

        def file_exists(ref: str) -> bool:
            return (root / ref).exists()

    errors = schema_errors(doc, "component.schema.json")
    if errors:
        return errors

    name = doc["metadata"]["name"]
    provides = doc.get("provides", {})

    for ev in provides.get("events", []):
        if not ev["type"].startswith(f"com.necsora.{name}."):
            errors.append(f"event '{ev['type']}': must start with 'com.necsora.{name}.'")

    prefix = env_prefix(name)
    for var in doc.get("config", []):
        if not var["name"].startswith(prefix):
            errors.append(f"config '{var['name']}': must start with '{prefix}'")

    for scope in doc.get("security", {}).get("scopes", []):
        if not scope.startswith(f"{name}:"):
            errors.append(f"scope '{scope}': must start with '{name}:'")

    if provides.get("mcp", {}).get("enabled") and "api" not in provides:
        errors.append("provides.mcp.enabled requires provides.api")

    refs = [
        *doc.get("requires", {}).get("components", []),
        *doc.get("consumes", {}).get("apis", []),
    ]
    for ref in refs:
        if "version" in ref and not is_valid_range(ref["version"]):
            errors.append(f"component '{ref['name']}': invalid version range '{ref['version']}'")

    resource_names = [r["name"] for r in doc.get("requires", {}).get("resources", [])]
    if len(resource_names) != len(set(resource_names)):
        errors.append("requires.resources: duplicate names")

    if check_files:
        refs = []
        if "api" in provides:
            refs.append(provides["api"]["openapi"])
        refs += [ev["schema"] for ev in provides.get("events", []) if "schema" in ev]
        for ref in refs:
            if not file_exists(ref):
                errors.append(f"referenced file not found: {ref}")
        if (
            doc.get("security", {}).get("tenancy") == "multi"
            and "api" in provides
            and base is not None
            and (base / provides["api"]["openapi"]).is_file()
        ):
            spec = yaml.safe_load((base / provides["api"]["openapi"]).read_text(encoding="utf-8"))
            errors += check_tenant_paths(spec)

    return errors


def load_catalog(directory: Path | None) -> dict[str, dict]:
    catalog = {}
    if directory:
        for path in sorted(directory.glob("*/component.yaml")):
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
            catalog[doc["metadata"]["name"]] = doc
    return catalog


def check_application(doc: dict, base: Path | None, catalog: Mapping[str, dict]) -> list[str]:
    """Validate an application manifest against ``catalog`` (component name -> manifest).

    Entries with a local ``source`` are resolved relative to ``base``; with ``base=None``
    (e.g. inside the catalog service) they are reported as errors."""
    errors = schema_errors(doc, "application.schema.json")
    if errors:
        return errors

    resources = {r["name"]: r["type"] for r in doc.get("resources", [])}
    entries = doc["components"]
    resolved: dict[str, dict] = {}

    # 1. component resolution
    for entry in entries:
        name = entry["name"]
        if name in resolved:
            errors.append(f"component '{name}' declared twice")
            continue
        if "source" in entry:
            if base is None:
                errors.append(
                    f"component '{name}': local source '{entry['source']}' cannot be "
                    "resolved here; publish the component and reference it by version"
                )
                continue
            path = (base / entry["source"] / "component.yaml").resolve()
            if not path.exists():
                errors.append(f"component '{name}': manifest not found at {path}")
                continue
            manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
        elif name in catalog:
            manifest = catalog[name]
        else:
            errors.append(f"component '{name}': not found in the catalog")
            continue

        if "version" in entry and not is_valid_range(entry["version"]):
            errors.append(f"component '{name}': invalid version range '{entry['version']}'")
            continue
        if manifest["metadata"]["name"] != name:
            errors.append(
                f"component '{name}': the manifest is named '{manifest['metadata']['name']}'"
            )
        version = manifest["metadata"]["version"]
        if "version" in entry and not satisfies(version, entry["version"]):
            errors.append(
                f"component '{name}': version {version} does not satisfy '{entry['version']}'"
            )
        resolved[name] = manifest

    published = {
        ev["type"] for m in resolved.values() for ev in m.get("provides", {}).get("events", [])
    }

    # 2. dependencies, resources, configuration, events
    for entry in entries:
        name = entry["name"]
        manifest = resolved.get(name)
        if not manifest:
            continue
        requires = manifest.get("requires", {})

        for dep in requires.get("components", []):
            other = resolved.get(dep["name"])
            if not other:
                errors.append(
                    f"'{name}' requires component '{dep['name']}', "
                    "which is missing from the application"
                )
            elif "version" not in dep:
                continue
            elif not is_valid_range(dep["version"]):
                errors.append(
                    f"'{name}': invalid version range '{dep['version']}' for '{dep['name']}'"
                )
            elif not satisfies(other["metadata"]["version"], dep["version"]):
                errors.append(
                    f"'{name}' requires '{dep['name']}' {dep['version']}, "
                    f"found {other['metadata']['version']}"
                )

        bindings = entry.get("bindings", {})
        for res in requires.get("resources", []):
            target = bindings.get(res["name"])
            if target is None:
                same_type = [n for n, t in resources.items() if t == res["type"]]
                if res["name"] in resources and resources[res["name"]] == res["type"]:
                    target = res["name"]
                elif len(same_type) == 1:
                    target = same_type[0]
                else:
                    errors.append(
                        f"'{name}': resource '{res['name']}' ({res['type']}) is not bound "
                        f"(add a binding or a resource of type {res['type']})"
                    )
                    continue
            if target not in resources:
                errors.append(f"'{name}': binding to non-existent resource '{target}'")
            elif resources[target] != res["type"]:
                errors.append(
                    f"'{name}': resource '{res['name']}' requires {res['type']}, "
                    f"'{target}' is {resources[target]}"
                )

        provided = set(entry.get("config", {})) | set(entry.get("secretRef", []))
        for var in manifest.get("config", []):
            if var.get("required") and "default" not in var and var["name"] not in provided:
                errors.append(f"'{name}': required variable {var['name']} is not set")
        known = {v["name"] for v in manifest.get("config", [])}
        for var in provided - known:
            errors.append(f"'{name}': variable {var} is not declared in the component manifest")

        for ev in manifest.get("consumes", {}).get("events", []):
            if ev.get("required") and ev["type"] not in published:
                errors.append(f"'{name}': consumes '{ev['type']}' but no component publishes it")

    # 3. gateway
    paths = set()
    for route in doc.get("gateway", {}).get("routes", []):
        if route["component"] not in resolved:
            errors.append(
                f"gateway: route {route['path']} points to missing component '{route['component']}'"
            )
        elif not {"api", "ui"} & set(resolved[route["component"]].get("provides", {})):
            errors.append(f"gateway: '{route['component']}' does not expose an API")
        if route["path"] in paths:
            errors.append(f"gateway: duplicate path {route['path']}")
        paths.add(route["path"])

    return errors


def check_event(doc: dict) -> list[str]:
    errors = schema_errors(doc, "event-envelope.schema.json")
    if not errors:
        component = doc["source"].lstrip("/")
        if not doc["type"].startswith(f"com.necsora.{component}."):
            errors.append(f"type '{doc['type']}' is inconsistent with source '{doc['source']}'")
    return errors


SEMVER = re.compile(
    r"^v?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$"
)


def normalize_tag(tag: str) -> str | None:
    """'v1.2.3' or '1.2.3' -> '1.2.3'; anything else -> None."""
    return tag.removeprefix("v") if SEMVER.match(tag) else None


def version_key(version: str) -> tuple:
    """Sort key: release > prerelease of the same version."""
    core = parse_version(version)
    return (*core, "-" not in version.split("+")[0])


def best_version(versions: list[str], spec: str | None) -> str | None:
    """Highest version satisfying ``spec`` (any version when spec is None or 'latest')."""
    if spec not in (None, "", "latest") and not is_valid_range(spec):
        return None
    candidates = [v for v in versions if spec in (None, "", "latest") or satisfies(v, spec)]
    return max(candidates, key=version_key) if candidates else None


def validate_document(
    doc: dict,
    base: Path | None = None,
    *,
    catalog: Mapping[str, dict] | None = None,
    check_files: bool = False,
) -> tuple[str, list[str]]:
    """Detect the document kind and validate it. Returns (kind, errors)."""
    if isinstance(doc, dict) and "specversion" in doc:
        return "Event", check_event(doc)
    if isinstance(doc, dict) and doc.get("kind") == "Component":
        return "Component", check_component(doc, base, check_files)
    if isinstance(doc, dict) and doc.get("kind") == "Application":
        return "Application", [
            "applications are components now: "
            "write a component.yaml with requires.components (docs/04-composition.md)"
        ]
    return "?", ["unrecognized document type"]
