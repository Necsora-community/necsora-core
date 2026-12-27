"""Necsora conventions: schemas and validation rules for components, applications and events."""

from necsora_conventions.rules import (
    best_version,
    check_application,
    check_component,
    check_event,
    check_tenant_paths,
    env_prefix,
    is_valid_range,
    normalize_tag,
    parse_version,
    satisfies,
    schema_errors,
    validate_document,
    version_key,
)

__version__ = "0.6.0"

__all__ = [
    "best_version",
    "check_application",
    "check_component",
    "check_event",
    "check_tenant_paths",
    "env_prefix",
    "is_valid_range",
    "normalize_tag",
    "parse_version",
    "satisfies",
    "schema_errors",
    "validate_document",
    "version_key",
]
