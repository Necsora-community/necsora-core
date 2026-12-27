"""Shared runtime for Necsora components."""

from necsora_core.app import create_app
from necsora_core.auth import Principal, TokenVerifier, get_principal, require_scopes
from necsora_core.client import TokenRequestError, TokenSource
from necsora_core.errors import (
    BadRequest,
    Conflict,
    Forbidden,
    NotFound,
    Problem,
    ServiceUnavailable,
    Unauthorized,
)
from necsora_core.ids import new_ulid
from necsora_core.modules import (
    HttpModules,
    ModuleInstallation,
    ModuleRegistry,
    ModuleTables,
    RegistryTables,
    installation_router,
    registry_router,
)
from necsora_core.settings import ComponentSettings, ConfigurationError
from necsora_core.tenancy import TENANT_ID_PATTERN, Tenant, TenantDep, current_tenant
from necsora_core.usage import UsageMeter, UsageTables, usage_router

__version__ = "0.8.0"

__all__ = [
    "HttpModules",
    "ModuleInstallation",
    "ModuleRegistry",
    "ModuleTables",
    "RegistryTables",
    "installation_router",
    "registry_router",
    "TENANT_ID_PATTERN",
    "TokenRequestError",
    "TokenSource",
    "Tenant",
    "TenantDep",
    "UsageMeter",
    "UsageTables",
    "current_tenant",
    "usage_router",
    "BadRequest",
    "ComponentSettings",
    "ConfigurationError",
    "Conflict",
    "Forbidden",
    "NotFound",
    "Principal",
    "Problem",
    "TokenVerifier",
    "ServiceUnavailable",
    "Unauthorized",
    "create_app",
    "get_principal",
    "new_ulid",
    "require_scopes",
]
