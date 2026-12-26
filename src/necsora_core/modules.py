"""Installing modules into an application tenant, and uninstalling them.

An installation belongs to a (customer, application tenant) pair. There are two sides.

**The module** says which modules it needs and exposes, under
``/v1/tenants/{tenantId}/installation``, how it is installed (``PUT``), uninstalled
(``DELETE``) and what its state is (``GET``)::

    module_tables = ModuleTables(Base.metadata)        # created by your migrations
    installation = ModuleInstallation(
        engine, module_tables, name="members", version="0.2.0",
        requires={"identity": "^0.1"},
        on_install=seed_tenant,      # fn(session, tenant, previous_version)
        on_purge=delete_tenant_data, # fn(session, tenant)
    )
    app.include_router(installation_router(installation), prefix="/v1")

    @app.get("/v1/tenants/{tenantId}/members", dependencies=[Depends(installation.require)])

**The application** keeps the register of what is installed and exposes it under
``/v1/tenants/{tenantId}/modules``::

    registry_tables = RegistryTables(Base.metadata)    # created by your migrations
    modules = HttpModules(url_for=urls.get, headers_for=module_headers)
    registry = ModuleRegistry(engine, registry_tables, modules)
    app.include_router(registry_router(registry, "gym-manager"), prefix="/v1")

A module whose tenants already work without being installed passes
``open_until_uninstalled=True``: only an explicit uninstall then closes a tenant.

Uninstalling keeps the module's data; only ``purge=true`` deletes it.
"""

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Protocol

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Engine,
    MetaData,
    String,
    Table,
    and_,
    select,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from necsora_core.auth import USER_AGENT, Principal, require_scopes
from necsora_core.errors import Conflict, NotFound, Problem
from necsora_core.tables import (
    close,
    current,
    current_index,
    current_user,
    history_columns,
    insert_version,
    primary_key,
    revise,
)
from necsora_core.tenancy import Tenant, TenantDep
from necsora_core.versions import is_valid_range, satisfies

InstallHook = Callable[[Session, Tenant, str | None], None]
DataHook = Callable[[Session, Tenant], None]


def _now() -> datetime:
    return datetime.now(UTC)


def _missing(requires: Mapping[str, str], installed: Mapping[str, str]) -> list[dict[str, Any]]:
    return [
        {"name": name, "version": spec, "installed": installed.get(name)}
        for name, spec in requires.items()
        if name not in installed or not satisfies(installed[name], spec)
    ]


def _check_dependencies(requires: Mapping[str, str], installed: Mapping[str, str]) -> None:
    if missing := _missing(requires, installed):
        names = ", ".join(f"{m['name']} {m['version']}" for m in missing)
        raise Conflict(f"Missing required modules: {names}", missing=missing)


# --- module side -------------------------------------------------------------


class ModuleTables:
    """The tenants a module is (or was) installed in, on the module's own metadata."""

    def __init__(self, metadata: MetaData) -> None:
        self.installations = Table(
            "module_installations",
            metadata,
            primary_key("module_installations"),
            Column("customer_id", String(64), nullable=False),
            Column("tenant_id", String(64), nullable=False),
            Column("version", String(64), nullable=False),
            Column("active", Boolean, nullable=False),  # False: uninstalled, data kept
            Column("installed_at", DateTime(timezone=True), nullable=False),
            Column("updated_at", DateTime(timezone=True), nullable=False),
            *history_columns(),
            current_index("module_installations", "customer_id", "tenant_id"),
        )


class ModuleInstallation:
    """How one module is installed and uninstalled.

    Every hook runs in the transaction that records the change: if it raises, nothing changes.

    * ``on_install(session, tenant, previous_version)`` prepares the tenant. It runs on the
      first install (``previous_version`` is None), on an upgrade and on a reinstall.
    * ``on_uninstall(session, tenant)`` stops what must stop. It must not delete data.
    * ``on_purge(session, tenant)`` deletes the tenant's data. Without it, purge is refused.
      It may run for a tenant that holds nothing.

    With ``open_until_uninstalled`` a tenant may use the module without installing it first,
    so it may hold data that no record knows about: uninstalling and purging work on it too,
    and it stays closed until the module is installed.
    """

    def __init__(
        self,
        engine: Engine,
        tables: ModuleTables,
        *,
        name: str,
        version: str,
        requires: Mapping[str, str] | None = None,
        on_install: InstallHook | None = None,
        on_uninstall: DataHook | None = None,
        on_purge: DataHook | None = None,
        open_until_uninstalled: bool = False,
    ) -> None:
        for module, spec in (requires or {}).items():
            if not is_valid_range(spec):
                raise ValueError(f"invalid version range for {module}: {spec!r}")
        self.engine = engine
        self.table = tables.installations
        self.name = name
        self.version = version
        self.requires = dict(requires or {})
        self.on_install = on_install
        self.on_uninstall = on_uninstall
        self.on_purge = on_purge
        self.open_until_uninstalled = open_until_uninstalled

    def _where(self, tenant: Tenant):
        t = self.table
        return and_(t.c.customer_id == tenant.customer_id, t.c.tenant_id == tenant.id)

    def _row(self, session: Session, tenant: Tenant):
        return session.execute(
            select(self.table).where(self._where(tenant), current(self.table))
        ).first()

    def state(self, tenant: Tenant) -> dict[str, Any]:
        with Session(self.engine) as session:
            row = self._row(session, tenant)
        installed = row is not None and row.active
        return {
            "name": self.name,
            "version": self.version,
            "requires": self.requires,
            "installed": installed,
            "installedVersion": row.version if installed else None,
        }

    def install(self, tenant: Tenant, installed: Mapping[str, str]) -> dict[str, Any]:
        """Install (or upgrade) in the tenant. ``installed`` is what the application already
        has there. Calling it again for the same version does nothing."""
        _check_dependencies(self.requires, installed)
        try:
            with Session(self.engine) as session, session.begin():
                row = self._row(session, tenant)
                if row is None or not row.active or row.version != self.version:
                    values = {"version": self.version, "active": True, "updated_at": _now()}
                    if row is None:
                        insert_version(
                            session,
                            self.table,
                            {
                                "customer_id": tenant.customer_id,
                                "tenant_id": tenant.id,
                                "installed_at": values["updated_at"],
                                **values,
                            },
                            by=current_user(),
                        )
                    else:
                        self._change(session, tenant, values)
                    if self.on_install is not None:
                        self.on_install(session, tenant, (row.version or None) if row else None)
        except IntegrityError as exc:
            raise Conflict("The installation changed meanwhile: try again") from exc
        return self.state(tenant)

    def uninstall(self, tenant: Tenant, *, purge: bool = False) -> None:
        """Turn the module off for the tenant; with ``purge`` also delete its data."""
        if purge and self.on_purge is None:
            raise Conflict(f"Module {self.name} cannot delete the data of a tenant")
        with Session(self.engine) as session, session.begin():
            row = self._row(session, tenant)
            if row is None and not self.open_until_uninstalled:
                return
            if row is None or row.active:
                values = {"active": False, "updated_at": _now()}
                if row is None:
                    insert_version(
                        session,
                        self.table,
                        {
                            "customer_id": tenant.customer_id,
                            "tenant_id": tenant.id,
                            "version": "",
                            "installed_at": values["updated_at"],
                            **values,
                        },
                        by=current_user(),
                    )
                else:
                    self._change(session, tenant, values)
                if self.on_uninstall is not None:
                    self.on_uninstall(session, tenant)
            if purge:
                self.on_purge(session, tenant)
                if self.open_until_uninstalled:  # keep the record, or the tenant would reopen
                    self._change(session, tenant, {"version": ""})
                else:
                    close(session, self.table, self._where(tenant), by=current_user())

    def _change(self, session: Session, tenant: Tenant, values: dict[str, Any]) -> None:
        if not revise(session, self.table, self._where(tenant), values, by=current_user()):
            raise Conflict("The installation changed meanwhile: try again")

    def require(self, tenant: TenantDep) -> None:
        """Route dependency: refuse calls for a tenant where the module is not installed (with
        ``open_until_uninstalled``, where it was uninstalled)."""
        with Session(self.engine) as session:
            row = self._row(session, tenant)
        if not (row.active if row is not None else self.open_until_uninstalled):
            raise Problem(
                409,
                "module-not-installed",
                "Module not installed",
                f"Module {self.name} is not installed for this tenant",
            )


class InstalledModule(BaseModel):
    name: str = Field(max_length=64)
    version: str = Field(max_length=64, pattern=r"^\d+\.\d+\.\d+([-+][0-9A-Za-z.+-]+)?$")


class InstallRequest(BaseModel):
    installed: list[InstalledModule] = Field(default_factory=list)


def installation_router(
    installation: ModuleInstallation, *, write_scope: str | None = None
) -> APIRouter:
    """The install and uninstall operations of a module. Include it with ``prefix="/v1"``.
    Installing needs ``write_scope`` (``<module>:write`` by default)."""
    router = APIRouter(prefix="/tenants/{tenantId}/installation", tags=["installation"])
    name = installation.name
    can_read = Annotated[Principal, Depends(require_scopes(f"{name}:read", customer=True))]
    can_write = Annotated[
        Principal, Depends(require_scopes(write_scope or f"{name}:write", customer=True))
    ]

    @router.get("", operation_id="getInstallation", summary="Get the installation state")
    def get_installation(principal: can_read, tenant: TenantDep) -> dict[str, Any]:
        return installation.state(tenant)

    @router.put("", operation_id="installModule", summary="Install or upgrade the module")
    def install_module(
        body: InstallRequest, principal: can_write, tenant: TenantDep
    ) -> dict[str, Any]:
        return installation.install(tenant, {m.name: m.version for m in body.installed})

    @router.delete(
        "", operation_id="uninstallModule", summary="Uninstall the module", status_code=204
    )
    def uninstall_module(
        principal: can_write,
        tenant: TenantDep,
        purge: Annotated[bool, Query(description="Also delete the tenant's data")] = False,
    ) -> Response:
        installation.uninstall(tenant, purge=purge)
        return Response(status_code=204)

    return router


# --- application side --------------------------------------------------------


class Modules(Protocol):
    """How an application reaches the modules it installs."""

    def describe(self, name: str, tenant: Tenant) -> dict[str, Any]: ...

    def install(
        self, name: str, tenant: Tenant, installed: Mapping[str, str]
    ) -> dict[str, Any]: ...

    def uninstall(self, name: str, tenant: Tenant, *, purge: bool) -> None: ...


class HttpModules:
    """Calls the installation operations of the modules over HTTP.

    ``url_for(name)`` is the module's base URL (None: unknown module).
    ``headers_for(name, customer_id)`` returns the ``Authorization`` header for that module.
    Its token **must** belong to that customer (the ``tid`` claim), otherwise the module
    would be installed in another customer's data. With one customer::

        headers_for=lambda name, customer_id: tokens.headers_for(name)  # a TokenSource
    """

    def __init__(
        self,
        *,
        url_for: Callable[[str], str | None],
        headers_for: Callable[[str, str], Mapping[str, str]],
        timeout: float = 30.0,
    ) -> None:
        self.url_for = url_for
        self.headers_for = headers_for
        self.timeout = timeout

    def describe(self, name: str, tenant: Tenant) -> dict[str, Any]:
        return self._call("GET", name, tenant)

    def install(self, name: str, tenant: Tenant, installed: Mapping[str, str]) -> dict[str, Any]:
        body = {"installed": [{"name": n, "version": v} for n, v in installed.items()]}
        return self._call("PUT", name, tenant, body=body)

    def uninstall(self, name: str, tenant: Tenant, *, purge: bool) -> None:
        self._call("DELETE", name, tenant, query="?purge=true" if purge else "")

    def _call(
        self,
        method: str,
        name: str,
        tenant: Tenant,
        *,
        body: dict[str, Any] | None = None,
        query: str = "",
    ) -> Any:
        base = self.url_for(name)
        if not base:
            raise NotFound(f"Module {name} is not available to this application")
        tenant_id = urllib.parse.quote(tenant.id, safe="")
        headers = {"User-Agent": USER_AGENT, **self.headers_for(name, tenant.customer_id)}
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(  # noqa: S310
            f"{base.rstrip('/')}/v1/tenants/{tenant_id}/installation{query}",
            data=None if body is None else json.dumps(body).encode(),
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:  # noqa: S310
                return None if response.status == 204 else json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                try:
                    problem = json.load(exc)
                except ValueError:
                    problem = {}
                extra = {"missing": problem["missing"]} if "missing" in problem else {}
                raise Conflict(problem.get("detail"), **extra) from None
            raise _module_error(name, f"answered {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise _module_error(name, "cannot be reached") from exc


def _module_error(name: str, what: str) -> Problem:
    return Problem(502, "module-error", "Module error", f"Module {name} {what}")


class RegistryTables:
    """What an application has installed in each tenant, on the application's metadata."""

    def __init__(self, metadata: MetaData) -> None:
        self.modules = Table(
            "installed_modules",
            metadata,
            primary_key("installed_modules"),
            Column("customer_id", String(64), nullable=False),
            Column("tenant_id", String(64), nullable=False),
            Column("name", String(64), nullable=False),
            Column("version", String(64), nullable=False),
            Column("requires", JSON, nullable=False),  # {name: version range}
            Column("installed_at", DateTime(timezone=True), nullable=False),
            Column("updated_at", DateTime(timezone=True), nullable=False),
            *history_columns(),
            current_index("installed_modules", "customer_id", "tenant_id", "name"),
        )


class ModuleRegistry:
    """The application's register. It never lets an installed module lose a dependency."""

    def __init__(self, engine: Engine, tables: RegistryTables, modules: Modules) -> None:
        self.engine = engine
        self.table = tables.modules
        self.modules = modules

    def _where(self, tenant: Tenant, name: str | None = None):
        t = self.table
        conditions = [t.c.customer_id == tenant.customer_id, t.c.tenant_id == tenant.id]
        if name is not None:
            conditions.append(t.c.name == name)
        return and_(*conditions)

    def installed(self, tenant: Tenant) -> list[Any]:
        query = (
            select(self.table)
            .where(self._where(tenant), current(self.table))
            .order_by(self.table.c.name)
        )
        with self.engine.connect() as connection:
            return list(connection.execute(query))

    def install(self, tenant: Tenant, name: str) -> dict[str, Any]:
        """Install a module, or upgrade it to the version that is running now."""
        described = self.modules.describe(name, tenant)
        rows = self.installed(tenant)
        others = {r.name: r.version for r in rows if r.name != name}
        _check_dependencies(described["requires"], others)
        broken = [
            r.name
            for r in rows
            if name in r.requires and not satisfies(described["version"], r.requires[name])
        ]
        if broken:
            raise Conflict(
                f"Version {described['version']} of {name} is not accepted by: "
                + ", ".join(broken),
                requiredBy=broken,
            )
        result = self.modules.install(name, tenant, others)
        values = {
            "version": result["installedVersion"],
            "requires": result["requires"],
            "updated_at": _now(),
        }
        try:
            with self.engine.begin() as connection:
                where = self._where(tenant, name)
                if not revise(connection, self.table, where, values, by=current_user()):
                    insert_version(
                        connection,
                        self.table,
                        {
                            "customer_id": tenant.customer_id,
                            "tenant_id": tenant.id,
                            "name": name,
                            "installed_at": values["updated_at"],
                            **values,
                        },
                        by=current_user(),
                    )
        except IntegrityError as exc:
            raise Conflict("The register changed meanwhile: try again") from exc
        return {"name": name, "version": values["version"]}

    def uninstall(self, tenant: Tenant, name: str, *, purge: bool = False) -> None:
        """Uninstall a module nothing else needs. Also reaches a module already uninstalled,
        so that its kept data can be purged later."""
        dependents = [r.name for r in self.installed(tenant) if name in r.requires]
        if dependents:
            raise Conflict(
                f"Module {name} is required by: {', '.join(dependents)}", requiredBy=dependents
            )
        self.modules.uninstall(name, tenant, purge=purge)
        with self.engine.begin() as connection:
            close(connection, self.table, self._where(tenant, name), by=current_user())


def registry_router(
    registry: ModuleRegistry, application: str, *, write_scope: str | None = None
) -> APIRouter:
    """The modules of an application tenant. Include it with ``prefix="/v1"``. Changing them
    needs ``write_scope`` (``<application>:write`` by default)."""
    router = APIRouter(prefix="/tenants/{tenantId}/modules", tags=["modules"])
    can_read = Annotated[Principal, Depends(require_scopes(f"{application}:read", customer=True))]
    can_write = Annotated[
        Principal, Depends(require_scopes(write_scope or f"{application}:write", customer=True))
    ]
    module_name = r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$"

    @router.get("", operation_id="listInstalledModules", summary="List the installed modules")
    def list_modules(principal: can_read, tenant: TenantDep) -> dict[str, Any]:
        return {
            "items": [
                {"name": r.name, "version": r.version, "requires": r.requires}
                for r in registry.installed(tenant)
            ]
        }

    @router.put(
        "/{name}", operation_id="addModule", summary="Install or upgrade a module in the tenant"
    )
    def add_module(name: str, principal: can_write, tenant: TenantDep) -> dict[str, Any]:
        if not _is_name(name, module_name):
            raise NotFound(f"Module {name} is not available to this application")
        return registry.install(tenant, name)

    @router.delete(
        "/{name}",
        operation_id="removeModule",
        summary="Uninstall a module from the tenant",
        status_code=204,
    )
    def remove_module(
        name: str,
        principal: can_write,
        tenant: TenantDep,
        purge: Annotated[bool, Query(description="Also delete the module's data")] = False,
    ) -> Response:
        if not _is_name(name, module_name):
            raise NotFound(f"Module {name} is not available to this application")
        registry.uninstall(tenant, name, purge=purge)
        return Response(status_code=204)

    return router


def _is_name(name: str, pattern: str) -> bool:
    return len(name) <= 40 and re.fullmatch(pattern, name) is not None
