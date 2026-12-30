from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import yaml

from necsora_core.conventions import check_application, check_component
from necsora_core.conventions.rules import load_catalog

from .catalog import CatalogClient, CatalogError
from .compose import (
    AUTH_MODES,
    TARGETS,
    UnsupportedError,
    build_compose,
    build_gateway,
    render_compose,
    render_env_example,
)
from .composition import CompositionError, compose_component


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="necsora-deploy",
        description="Generate a docker-compose.yaml from a component.yaml, with what it requires",
    )
    parser.add_argument("component", type=Path, help="path of component.yaml")
    parser.add_argument(
        "--catalog",
        default=os.environ.get("NECSORA_CATALOG_URL"),
        help="catalog URL (default: $NECSORA_CATALOG_URL); the token is read from "
        "$NECSORA_CATALOG_TOKEN",
    )
    parser.add_argument(
        "--components",
        type=Path,
        help="folder with <name>/component.yaml, used before the catalog",
    )
    parser.add_argument("-o", "--out", type=Path, default=Path("deploy"), help="output folder")
    parser.add_argument(
        "--target",
        choices=TARGETS,
        default="local",
        help="local development (default) or a single production server",
    )
    parser.add_argument(
        "--auth",
        choices=AUTH_MODES,
        help="default: none for local, oidc for production (production allows only oidc)",
    )
    args = parser.parse_args(argv)
    auth = args.auth or ("oidc" if args.target == "production" else "none")

    base = args.component.resolve().parent
    root = yaml.safe_load(args.component.read_text(encoding="utf-8"))
    if not isinstance(root, dict) or root.get("kind") != "Component":
        parser.error(f"{args.component} is not a component.yaml (kind: Component)")
    errors = check_component(root)
    if errors:
        print("component.yaml is not valid:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1

    known = load_catalog(args.components)

    def published(entries: list[dict]) -> dict[str, dict]:
        """Manifests of the entries that name a version: --components first, then the catalog."""
        missing = [e for e in entries if e["name"] not in known]
        if missing and args.catalog:
            client = CatalogClient(args.catalog, os.environ.get("NECSORA_CATALOG_TOKEN"))
            known.update(client.manifests_for(missing))
        return {e["name"]: known[e["name"]] for e in entries if e["name"] in known}

    try:
        application, found = compose_component(root, base, published)
    except (CatalogError, CompositionError) as exc:
        print(f"cannot compose: {exc}", file=sys.stderr)
        if not args.catalog:
            print("  (no --catalog given: only --components were searched)", file=sys.stderr)
        return 1
    known.update(found)

    errors = check_application(application, base, known)
    if errors:
        print("the composition is not valid:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        return 1
    manifests = dict(known)
    sources: dict[str, Path] = {}
    for entry in application["components"]:
        if "source" in entry:
            folder = (base / entry["source"]).resolve()
            manifest_file = folder / "component.yaml"
            manifests[entry["name"]] = yaml.safe_load(manifest_file.read_text(encoding="utf-8"))
            sources[entry["name"]] = folder

    try:
        compose = build_compose(
            application,
            manifests,
            sources,
            target=args.target,
            auth=auth,
        )
    except UnsupportedError as exc:
        print(f"cannot generate: {exc}", file=sys.stderr)
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "docker-compose.yaml").write_text(render_compose(compose), encoding="utf-8")
    (args.out / ".env.example").write_text(
        render_env_example(application, manifests, target=args.target, auth=auth),
        encoding="utf-8",
    )
    caddyfile = build_gateway(application, manifests, target=args.target)
    if caddyfile:
        (args.out / "Caddyfile").write_text(caddyfile, encoding="utf-8")
    print(f"written {args.out}/docker-compose.yaml and {args.out}/.env.example")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
