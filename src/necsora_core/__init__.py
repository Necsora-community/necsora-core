"""Shared runtime for Necsora components."""

from necsora_core.app import create_app
from necsora_core.auth import Principal, TokenVerifier, get_principal, require_scopes
from necsora_core.errors import (
    BadRequest,
    Conflict,
    Forbidden,
    NotFound,
    Problem,
    Unauthorized,
)
from necsora_core.ids import new_ulid
from necsora_core.settings import ComponentSettings, ConfigurationError

__version__ = "0.3.0"

__all__ = [
    "BadRequest",
    "ComponentSettings",
    "ConfigurationError",
    "Conflict",
    "Forbidden",
    "NotFound",
    "Principal",
    "Problem",
    "TokenVerifier",
    "Unauthorized",
    "create_app",
    "get_principal",
    "new_ulid",
    "require_scopes",
]
