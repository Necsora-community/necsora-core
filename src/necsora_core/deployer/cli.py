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
        description="Generate a docker-compose.yaml from a component.yaml, with what it requires, "
        "or from an application.yaml",
    )
    parser.add_argument("application", type=Path, help="path of component.yaml or application.yaml")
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
    parser.add_argument(
        "--frontend", type=Path, help="folder of a built frontend, served by the gateway"
    )
    args = parser.parse_args(argv)
    auth = args.auth or ("oidc" if args.target == "production" else "none")
    if args.frontend and not (args.frontend / "index.html").is_file():
        parser.error(f"no index.html in {args.frontend}: build the frontend first")

    base = args.application.resolve().parent
    application = yaml.safe_load(args.application.read_text(encoding="utf-8"))

    known = load_catalog(args.components)

    def published(entries: list[dict]) -> dict[str, dict]:
        """Manifests of the entries that name a version: --components first, then the catalog."""
        missing = [e for e in entries if e["name"] not in known]
        if missing and args.catalog:
            client = CatalogClient(args.catalog, os.environ.get("NECSORA_CATALOG_TOKEN"))
            known.update(client.manifests_for(missing))
        return {e["name"]: known[e["name"]] for e in entries if e["name"] in known}

    root_component = application.get("kind") == "Component"
    try:
        if root_component:
            errors = check_component(application)
            if errors:
                print("component.yaml is not valid:", file=sys.stderr)
                for error in errors:
                    print(f"  - {error}", file=sys.stderr)
                return 1
            if args.frontend:
                parser.error("--frontend is for application.yaml: a component serves its own")
            application, found = compose_component(application, base, published)
            known.update(found)
        else:
            published([e for e in application["components"] if "source" not in e])
    except (CatalogError, CompositionError) as exc:
        print(f"cannot compose: {exc}", file=sys.stderr)
        return 1
    missing = [e for e in application["components"] if "source" not in e and e["name"] not in known]

    errors = check_application(application, base, known)
    if errors:
        print("application.yaml is not valid:", file=sys.stderr)
        for error in errors:
            print(f"  - {error}", file=sys.stderr)
        if missing and not args.catalog:
            print("  (no --catalog given: only --components were searched)", file=sys.stderr)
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
            frontend=args.frontend,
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
    caddyfile = build_gateway(
        application, manifests, target=args.target, frontend=args.frontend is not None
    )
    if caddyfile:
        (args.out / "Caddyfile").write_text(caddyfile, encoding="utf-8")
    print(f"written {args.out}/docker-compose.yaml and {args.out}/.env.example")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
