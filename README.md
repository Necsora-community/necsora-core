[![Copier](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/copier-org/copier/master/img/badge/badge-grayscale-inverted-border-purple.json)](https://github.com/copier-org/copier)
[![Gitpod ready-to-code](https://img.shields.io/badge/Gitpod-ready--to--code-blue?logo=gitpod)](https://gitpod.io/#https://github.com/copier-org/copier)
[![codecov](https://codecov.io/gh/copier-org/copier/branch/master/graph/badge.svg)](https://codecov.io/gh/copier-org/copier)
[![CI](https://github.com/copier-org/copier/workflows/CI/badge.svg)](https://github.com/copier-org/copier/actions?query=branch%3Amaster)
[![Checked with mypy](http://www.mypy-lang.org/static/mypy_badge.svg)](http://mypy-lang.org/)
![Python](https://img.shields.io/pypi/pyversions/copier?logo=python&logoColor=%23959DA5)
[![PyPI](https://img.shields.io/pypi/v/copier?logo=pypi&logoColor=%23959DA5)](https://pypi.org/project/copier/)
[![Code style: black](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/psf/black)
[![Documentation Status](https://img.shields.io/readthedocs/copier/latest?logo=readthedocs)](https://copier.readthedocs.io/en/latest)
[![Gurubase](https://img.shields.io/badge/Gurubase-Ask%20Copier%20Guru-006BFF)](https://gurubase.io/g/copier)
# ![Necsora](https://pbs.twimg.com/profile_images/2121696323283910656/AOvYIPN2_normal.jpg)Necsora Core

Shared runtime for [Necsora](https://necsora.com) components. One call gives a FastAPI app that follows the [Necsora conventions](docs/README.md):

- **Structured JSON logs** with `correlationId`, `customerId`, `tenantId`, `traceId`
- **`X-Correlation-Id`** read, generated when missing, and returned in every response
- **Problem Details (RFC 9457)** for every error, including validation errors, 404s and unexpected failures (internal details are never leaked)
- **OIDC authentication**: JWT validation against the issuer's JWKS, scopes, customer tenant (`tid`), agents acting on behalf of users (`act`)
- **Multi-tenancy**: the application tenant in the path (`/v1/tenants/{tenantId}/...`) next to the customer tenant of the token, and **hourly usage metering** per customer and tenant
- **`/health`, `/ready`, `/version`** with pluggable readiness checks
- **OpenTelemetry tracing**, enabled when the `otel` extra is installed and `OTEL_EXPORTER_OTLP_ENDPOINT` is set
- **Modules**: install and uninstall per application tenant, with dependencies and a register of installed versions
- **Events**: CloudEvents envelope, transactional outbox, relay to NATS JetStream (or in-memory), idempotent consumers
- **MCP server** generated from the API: every `/v1` operation becomes a tool for agents, with the same auth, scopes and errors
- **Test helpers**: a local issuer that signs tokens, so tests need no external identity provider

Components are normally generated from [`component-template`](https://github.com/necsora-community/component-template), which already uses this library.

## Conventions

The rules that let components be composed into applications live here too: the [specification](docs/README.md), the [schemas](schemas/) and the [examples](examples/). The package checks them:

```bash
necsora-validate component.yaml --check-files
necsora-validate application.yaml --components manifests
```

## Deployer

`necsora-deploy` turns an `application.yaml` into the deployment files: see [docs/deployer.md](docs/deployer.md).

## Shared workflows

The reusable GitHub Actions workflows of the components are in `.github/workflows/`: see [docs/workflows.md](docs/workflows.md).

## Install

```bash
pip install "necsora-core @ git+https://github.com/necsora-community/necsora-core@v0.11.0"
# extras: otel (tracing), nats (JetStream broker), mcp (MCP server)
pip install "necsora-core[otel,nats,mcp] @ git+https://github.com/necsora-community/necsora-core@v0.11.0"
```

## Usage

```python
from typing import Annotated

from fastapi import Depends
from necsora_core import ComponentSettings, NotFound, Principal, create_app, require_scopes

settings = ComponentSettings()  # reads standard env variables
app = create_app(name="notes", version="0.1.0", settings=settings)

CanRead = Annotated[Principal, Depends(require_scopes("notes:read", customer=True))]


@app.get("/v1/notes/{note_id}")
async def get_note(note_id: str, principal: CanRead):
    raise NotFound(f"Note {note_id} does not exist")
```

The response is:

```json
{
  "type": "https://necsora.com/problems/not-found",
  "title": "Resource not found",
  "status": 404,
  "instance": "/v1/notes/42",
  "detail": "Note 42 does not exist",
  "correlationId": "01JF3Q7Z8K2M4N6P8R0T2V4X6Z"
}
```

## Multi-tenancy and usage

```python
from fastapi import APIRouter
from necsora_core import TenantDep, UsageMeter, UsageTables, usage_router

# tables usage_hourly and usage_calls, in your migrations
meter = UsageMeter(engine, UsageTables(Base.metadata))
app = create_app(name="notes", version="0.1.0", settings=settings, usage=meter)

router = APIRouter(prefix="/tenants/{tenantId}")  # included with prefix="/v1"


@router.get("/notes")
def list_notes(principal: CanRead, tenant: TenantDep):
    # tenant.customer_id comes from the token, tenant.id from the path: key data by both
    return notes.where(Note.customer_id == tenant.customer_id, Note.tenant_id == tenant.id)


app.include_router(router, prefix="/v1")
# GET /v1/usage and GET /v1/calls: the caller's own
app.include_router(usage_router("notes"), prefix="/v1")
```

The customer tenant (`tid`) is who uses the component and who the usage is billed to; the application tenant is a customer of that application, chosen by it and opaque to the component. The same `tenantId` under two customers is two unrelated tenants. Every authenticated `/vN/` call is counted per hour, customer, tenant and operation (`GET /v1/tenants/{tenantId}/notes`), never by identifier.

**Call log.** Every call to a `/vN/` operation is also kept as one row of `usage_calls`: when, customer, application tenant, the user (`sub`) and, for an agent, its token (`act.sub`), the operation and the real path, the status, the duration and the correlation id. Never the body, the query string or the token. Calls without a valid token are kept too, with an empty customer: they belong to nobody and no endpoint shows them. `GET /v1/calls` (operationId `listCalls`, scope `<component>:read`) lists the caller's customer's calls, newest first, with filters `tenantId`, `operation`, `status`, `errorsOnly`, `from`, `to` and paging by `limit` and `cursor` (`nextCursor` of the previous page). Rows older than `USAGE_CALL_RETENTION_DAYS` (90 by default) are deleted every hour; the hourly counters are kept. If the database is down the rows stay in memory (at most 50 000, the oldest are dropped).

## Installing modules

A module is installed per application tenant. It declares the modules it needs, and the application cannot install it until they are there.

```python
# In the module
installation = ModuleInstallation(
    engine,
    ModuleTables(Base.metadata),  # table module_installations, in your migrations
    name="members",
    version="0.2.0",
    requires={"identity": "^0.1"},  # the same as requires.components in component.yaml
    on_install=seed_tenant,  # fn(session, tenant, previous_version)
    on_uninstall=stop_jobs,  # fn(session, tenant): must not delete data
    on_purge=delete_tenant_data,  # fn(session, tenant)
)
app.include_router(installation_router(installation), prefix="/v1")


@app.get("/v1/tenants/{tenantId}/members", dependencies=[Depends(installation.require)])
def list_members(): ...


# In the application
modules = HttpModules(url_for=urls.get, headers_for=lambda name, customer: tokens.headers_for(name))
registry = ModuleRegistry(engine, RegistryTables(Base.metadata), modules)  # table installed_modules
app.include_router(registry_router(registry, "gym-manager"), prefix="/v1")
```

| Operation | Served by | Scope | Does |
|---|---|---|---|
| `GET /v1/tenants/{tenantId}/modules` | application | `<app>:read` | Installed modules and their versions |
| `PUT /v1/tenants/{tenantId}/modules/{name}` | application | `<app>:write` | Installs or upgrades: checks dependencies, calls the module |
| `DELETE /v1/tenants/{tenantId}/modules/{name}` | application | `<app>:write` | Uninstalls, unless another module needs it |
| `GET /v1/tenants/{tenantId}/installation` | module | `<module>:read` | Version, requirements, installed or not |
| `PUT /v1/tenants/{tenantId}/installation` | module | `<module>:write` | Called on install and upgrade |
| `DELETE /v1/tenants/{tenantId}/installation` | module | `<module>:write` | Called on uninstall |

- Add `dependencies=[Depends(installation.require)]` to the module's routes: without it they keep answering after an uninstall.
- A module whose tenants already work without installing passes `open_until_uninstalled=True`: only an uninstalled tenant is refused.
- A module without a `:write` scope passes `write_scope=` to `installation_router`.
- Uninstalling keeps the data, and installing again finds it. `?purge=true` deletes it; a module without `on_purge` refuses.
- The register holds the version that was installed in the tenant. After deploying a new version of a module, `PUT` it again to upgrade.
- The token `headers_for` returns must belong to the customer it is asked for. The one-line lambda above is right only for an application with a single customer.

## Tables

Every table has the primary key `id_<table>` from a sequence and records `created_by` and `updated_by`. Declare your own tables with `primary_key` and `authorship_columns` from `necsora_core.tables`.

## Calling other components

An agent or application holds one catalog token (`ncat_...`). To call a component it needs a token the catalog signed for that component, valid for an hour. `TokenSource` asks for it once per component, keeps it until a minute before it expires and renews it, so you do not have to:

```python
from necsora_core import TokenRequestError, TokenSource

tokens = TokenSource("https://catalog.example.com", agent_token)

httpx.get(
    "https://identity.example.com/v1/tenants/fit-point/users",
    headers=tokens.headers_for("necsora-identity"),
)
```

- `token_for(audience, scope=None)`, `headers_for(...)` and, for async code, `await atoken_for(...)`. Ask for fewer scopes with `scope="necsora-identity:read"`.
- It is safe to share between threads and tasks: callers that need the same token wait for one request.
- If a component answers 401 to a token that has not expired, call `tokens.invalidate("necsora-identity")`, ask again and retry once.
- `TokenRequestError.error` is the OAuth code: `invalid_target` (the person has not turned the component on), `invalid_grant` (the catalog token is revoked or expired), `invalid_scope`, `temporarily_unavailable` (the catalog is unreachable; tokens already held keep working until they expire).
- The catalog is only involved when a token is obtained, never in a call to a component.

## Events

```python
from necsora_core.events import EventBus, EventTables, broker_from_url

tables = EventTables(Base.metadata)  # outbox + processed_events, created by your migrations
bus = EventBus(component="notes", engine=engine, tables=tables, broker=broker_from_url(BUS_URL))

# Producer: the event is written to the outbox in the same transaction as the change
with Session(engine) as session:
    session.add(note)
    bus.publish(session, "com.necsora.notes.note.created", {"noteId": note.id}, subject=note.id)
    session.commit()  # rollback -> no event


# Consumer: runs at most once per event id, in a transaction that also records the event
@bus.handler("com.necsora.identity.user.created")
def on_user_created(session, event): ...


await bus.start()  # app lifespan: connects, subscribes, starts the outbox relay
await bus.stop()
```

- `BUS_URL=nats://...` uses NATS JetStream (stream `NECSORA`, subjects `necsora.>`, durable consumers, redelivery on failure, deduplication by event id). Without `BUS_URL` events stay in-process: fine for tests and local development, not durable.
- Delivery is **at-least-once**; consumers are idempotent by construction.
- Tenant and correlation ids flow from the request into the event and from the event into the consumer's logs.

## MCP

```python
app = create_app(name="notes", version="0.3.0", settings=settings, mcp=True)
```

`/mcp` (Streamable HTTP, stateless) lists one tool per versioned operation, named after its `operationId`, with an input schema built from path, query and body parameters and hints derived from the HTTP method (`GET` read-only, `DELETE` destructive). A `POST` that changes nothing, such as a search or a validation, declares `openapi_extra={"x-necsora-read-only": True}` and its tool is marked read-only too. A tool call performs the real HTTP request in-process, forwarding the agent's bearer token: scopes, tenant isolation, validation and Problem Details errors are exactly those of the API. The endpoint itself requires a valid token when `AUTH_MODE=oidc`.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8080` | HTTP port |
| `LOG_LEVEL` | `info` | `debug` · `info` · `warn` · `error` |
| `AUTH_MODE` | `oidc` | `oidc`, or `none` for local development only |
| `OIDC_ISSUER_URL` | — | Required with `AUTH_MODE=oidc` |
| `OIDC_AUDIENCE` | — | Required with `AUTH_MODE=oidc` |
| `OIDC_JWKS_URL` | discovered | Overrides OIDC discovery |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | — | Enables tracing (with the `otel` extra) |
| `GIT_COMMIT` | `unknown` | Reported by `/version` |

With `AUTH_MODE=none` every request is treated as an anonymous caller with all scopes in tenant `default`. Never use it in production.

## Testing your component

```python
from fastapi.testclient import TestClient
from necsora_core.testing import LocalIssuer

issuer = LocalIssuer(audience="notes")
issuer.install(app)
client = TestClient(app)
client.get("/v1/notes/1", headers=issuer.headers(scopes=["notes:read"], tenant="t-1"))
```

## Development

```bash
pip install -e ".[dev]"
pytest
ruff check . && ruff format --check .
```

## License

[GNU AGPL-3.0](LICENSE), with the attribution requirement in [`NOTICE`](NOTICE).
