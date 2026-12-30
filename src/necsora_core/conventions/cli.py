"""Command line validator.

Usage:
    necsora-validate <file> [<file> ...] [--components DIR] [--check-files]

Automatically detects:
  - component manifests   (kind: Component)
  - application manifests (kind: Application)
  - CloudEvents events     (JSON files with "specversion")

For applications, --components points to a directory containing
<name>/component.yaml for each component in the catalog.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from necsora_core.conventions.rules import validate_document


def load_catalog(directory: Path | None) -> dict[str, dict]:
    catalog = {}
    if directory:
        for path in sorted(directory.glob("*/component.yaml")):
            doc = yaml.safe_load(path.read_text(encoding="utf-8"))
            catalog[doc["metadata"]["name"]] = doc
    return catalog


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--components", type=Path, help="catalog directory: <name>/component.yaml")
    parser.add_argument(
        "--check-files", action="store_true", help="check files referenced by component manifests"
    )
    args = parser.parse_args(argv)

    catalog = load_catalog(args.components)
    failed = False
    for path in args.files:
        text = path.read_text(encoding="utf-8")
        doc = json.loads(text) if path.suffix == ".json" else yaml.safe_load(text)
        kind, errors = validate_document(
            doc, path.parent, catalog=catalog, check_files=args.check_files
        )
        if errors:
            failed = True
            print(f"\u2717 {path} [{kind}]")
            for err in errors:
                print(f"    - {err}")
        else:
            print(f"\u2713 {path} [{kind}]")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
