# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Removed
- Everything that talked to the Necsora catalog, which is retired: `TokenSource` and `TokenRequestError`, `necsora-deploy --catalog` (with `NECSORA_CATALOG_URL` and `NECSORA_CATALOG_TOKEN`) and the reusable workflow `report-deployment.yaml`

### Upgrade
Give `necsora-deploy` the manifests of the required components with `--components`, or require them with a local `source`. Remove the job or workflow that calls `report-deployment.yaml`. A program that used `TokenSource` must obtain its tokens from its identity provider.

## [0.13.0] - 2026-12-30

### Removed
- `kind: Application`: `necsora-validate` and `necsora-deploy` take components only
- `necsora-deploy --frontend`: each component serves its own

### Upgrade
Turn `application.yaml` into the `component.yaml` of the component with your logic: its `components` become `requires.components`, its `resources` `requires.resources`. `check_application` is still there for programs that call it.

## [0.12.0] - 2026-12-30

### Added
- `necsora-deploy component.yaml`: a component is deployed with what it requires, without an `application.yaml`
- Manifest: `provides.ui`, `gateway.host`, and required components with `source`, `path`, `config`, `secretRef`, `bindings`
- The gateway publishes `/components.json` and redirects a path with a frontend to `<path>/`
- `necsora_core.frontend.serve_frontend`: serves the frontend of a component

## [0.11.0] - 2026-12-30

### Added
- The former `necsora-deployer`: `necsora_core.deployer` and the `necsora-deploy` command

### Upgrade
Install `necsora-core` instead of `necsora-deployer`. The command, its arguments and the files it generates do not change.

## [0.10.0] - 2026-12-30

### Added
- The reusable workflows of the former `necsora-workflows` repository: `python-component` and `report-deployment`

### Upgrade
In `uses:`, replace `necsora-community/necsora-workflows/` with `necsora-community/necsora-core/`. The tag `v0` and the inputs do not change.

## [0.9.0] - 2026-12-30

### Added
- The former `necsora-conventions` repository: specification (`docs/`), schemas, examples, the validator as `necsora_core.conventions` and the `necsora-validate` command. New dependencies: `pyyaml`, `jsonschema`

### Upgrade
Replace the `necsora-conventions` dependency with `necsora-core` 0.9.0 and import from `necsora_core.conventions` instead of `necsora_conventions`. The command and its arguments do not change.

## [0.8.1] - 2026-12-27

### Fixed
- When the identity provider cannot be reached, requests are refused with 503 instead of failing with 500 (discovery) or 401 (keys)

## [0.8.0] - 2026-12-27

### Added
- `AGENTS.md` and `CLAUDE.md`: instructions for agents, following the Necsora development standards
- `necsora_core.tables.primary_key`: the primary key `id_<table>`, filled by the sequence `seq_<table>`

### Changed
- **Breaking:** every table of the library has the primary key `id_<table>` from a sequence. The former composite keys are now unique constraints. `outbox.id` is renamed to `event_id` and `usage_calls.id` to `call_id`
- **Breaking:** every table records `created_by` and `updated_by`. New in `necsora_core.tables`: `authorship_columns` and `current_user`. The API responses do not change

### Upgrade
Existing databases need a migration before running this version. Back up first and stop the component while it runs. On PostgreSQL, in the component's schema (primary keys must have the default name `<table>_pkey`):

```sql
ALTER TABLE IF EXISTS outbox RENAME COLUMN id TO event_id;
ALTER TABLE IF EXISTS usage_calls RENAME COLUMN id TO call_id;
ALTER INDEX IF EXISTS ix_usage_calls_customer_id_id RENAME TO ix_usage_calls_customer_id_call_id;

DO $$
DECLARE r record;
BEGIN
  FOR r IN SELECT * FROM (VALUES
    ('outbox', 'event_id'),
    ('processed_events', 'event_id, consumer'),
    ('usage_hourly', 'customer_id, tenant_id, hour, operation'),
    ('usage_calls', 'call_id'),
    ('module_installations', 'customer_id, tenant_id'),
    ('installed_modules', 'customer_id, tenant_id, name')
  ) AS v(name, keys)
  LOOP
    CONTINUE WHEN to_regclass(r.name) IS NULL;
    EXECUTE format('CREATE SEQUENCE %I', 'seq_' || r.name);
    EXECUTE format('ALTER TABLE %I DROP CONSTRAINT %I', r.name, r.name || '_pkey');
    EXECUTE format('ALTER TABLE %I ADD COLUMN %I BIGINT NOT NULL DEFAULT nextval(%L)', r.name, 'id_' || r.name, 'seq_' || r.name);
    EXECUTE format('ALTER TABLE %I ALTER COLUMN %I DROP DEFAULT', r.name, 'id_' || r.name);
    EXECUTE format('ALTER SEQUENCE %I OWNED BY %I.%I', 'seq_' || r.name, r.name, 'id_' || r.name);
    EXECUTE format('ALTER TABLE %I ADD PRIMARY KEY (%I)', r.name, 'id_' || r.name);
    EXECUTE format('ALTER TABLE %I ADD COLUMN created_by VARCHAR(200) NOT NULL DEFAULT ''system:migration'', '
      'ADD COLUMN updated_by VARCHAR(200) NOT NULL DEFAULT ''system:migration''', r.name);
    EXECUTE format('ALTER TABLE %I ALTER COLUMN created_by DROP DEFAULT, ALTER COLUMN updated_by DROP DEFAULT', r.name);
    EXECUTE format('ALTER TABLE %I ADD CONSTRAINT %I UNIQUE (%s)', r.name, 'uq_' || r.name, r.keys);
  END LOOP;
END $$;
```

In a new migration that creates these tables, create the sequences too (`op.execute(CreateSequence(Sequence("seq_outbox")))`) and declare the key with `autoincrement=False`, or PostgreSQL also creates a `SERIAL`.

## [0.7.0] - 2026-12-23

### Added
- `necsora_core.modules`: install and uninstall modules in an application tenant. A module declares what it needs and serves `GET`/`PUT`/`DELETE /v1/tenants/{tenantId}/installation` (`ModuleInstallation`, `installation_router`); the application keeps the register and serves `GET /v1/tenants/{tenantId}/modules` with name and version of what is installed, plus `PUT` and `DELETE` on `/modules/{name}` (`ModuleRegistry`, `registry_router`, `HttpModules`). Uninstalling keeps the data; `purge=true` deletes it. `open_until_uninstalled=True` is for modules whose tenants already work without installing, `write_scope=` for modules without a `:write` scope

### Upgrade
Nothing changes unless you use it. A module adds the `module_installations` table (`ModuleTables`) to its migrations, an application the `installed_modules` table (`RegistryTables`).

## [0.6.0] - 2026-12-20

### Added
- Call log: every call to a `/vN/` operation is kept as a row of the new table `usage_calls` (declared by `UsageTables.calls`): time, customer, application tenant, user, agent token, method, operation, path, status, duration and correlation id. No body, no query string, no token. Rows are written in batches like the hourly counters and deleted after `USAGE_CALL_RETENTION_DAYS` (`usage_call_retention_days`, 90 by default). Calls without a valid token are logged with an empty customer and are never shown
- `GET /v1/calls` (`listCalls`, from `usage_router`): the calling customer's own calls, newest first, with filters and cursor paging
- `UsageMeter.record_call`, `calls`, `flush_calls`, `purge` and the `retention_days` and `max_pending_calls` arguments

### Upgrade
Add the `usage_calls` table to your migrations (the template's `0004_usage_calls` shows it) before running 0.6.0; without it the call rows cannot be written, which is logged but does not fail requests.

## [0.5.0] - 2026-12-20

### Added
- `necsora_core.client.TokenSource` (also `TokenRequestError`): exchanges the catalog token (`ncat_...`) for the short-lived token of each component, caches it per component and scope, renews it a minute before it expires, and shares one request between concurrent callers (threads and, with `atoken_for`, tasks). See the README, *Calling other components*.

## [0.4.1] - 2026-12-20

### Fixed
- OIDC discovery and JWKS downloads now send a `necsora-core` `User-Agent`. Behind Cloudflare the default `Python-urllib` one gets a 403, so modules could not fetch the issuer's keys through its public address.

## [0.4.0] - 2026-12-20

Two levels of tenant, as in `necsora-conventions` 0.5.0: the **customer tenant** (the `tid` claim, which the caller cannot choose) and the **application tenant** (`{tenantId}` in the path, chosen by the calling application).

### Added
- `necsora_core.tenancy`: `TenantDep` / `current_tenant` for routes under `/tenants/{tenantId}`. It checks the token carries a customer tenant, validates the identifier (`TENANT_ID_PATTERN`) and returns a `Tenant` whose `key` is the (customer, tenant) pair to key data by. The path parameter shows up in OpenAPI and, with MCP, as an argument of every tool
- `necsora_core.usage`: hourly metering. `UsageTables` (table `usage_hourly`: customer, tenant, hour, operation, requests, errors, duration), `UsageMeter` (counters in memory, written every few seconds; several instances add up), `create_app(usage=meter)` and `usage_router(component)` for `GET /v1/usage`, the caller's own usage (an account-level operation). Only authenticated calls to `/vN/` operations are counted, never health checks
- Events carry `customerid` (the customer tenant) next to `tenantid` (the application tenant); consumers see both in `context.customer_id` and `context.tenant_id`. Logs include `customerId` and `tenantId`

### Changed
- **Breaking:** `Principal.tenant_id` is now `Principal.customer_id` (the `tid` claim), `require_scopes(..., tenant=True)` is `require_scopes(..., customer=True)`, and `LocalIssuer.token/headers(tenant=...)` is `customer=...`
- **Breaking:** `context.tenant_id` now holds the application tenant (path); the `tid` claim is `context.customer_id`. `make_event` and `EventBus.publish` take `customer_id` and `tenant_id`

### Upgrade
- Rename `principal.tenant_id`, `tenant=` and `context.tenant_id` as above. Single-tenant components only need the renames; for events they still carry no tenant extensions
- A new `usage_hourly` table needs a migration in each component that meters usage (`UsageTables(Base.metadata)`)

## [0.3.0] - 2026-12-05

### Added
- `x-necsora-read-only: true` on an OpenAPI operation marks its MCP tool as read-only (and idempotent), for queries sent as `POST`

## [0.2.0] - 2026-12-03

### Added
- `necsora_core.events`: CloudEvents envelope, `EventTables` (outbox, processed events), `EventBus` with transactional publishing, outbox relay and idempotent consumers
- Brokers: `InMemoryBroker` and `NatsBroker` (JetStream, `nats` extra), selected with `broker_from_url`
- `create_app(mcp=True)`: MCP server at `/mcp` generated from the versioned OpenAPI operations (`mcp` extra)
- `create_app(lifespan=...)` is composed with the MCP session manager lifecycle

### Changed
- Token verification runs in a thread pool, so JWKS fetches never block the event loop
- `sqlalchemy` is now a dependency (used by the event tables)

## [0.1.0] - 2026-12-03

### Added
- `create_app` factory wiring logging, correlation ids, errors, auth, health and telemetry
- JSON logging with correlation, tenant and trace ids
- Problem Details (RFC 9457) error handling
- OIDC bearer-token verification with scopes, tenant and actor claims
- `/health`, `/ready`, `/version` endpoints
- Optional OpenTelemetry tracing (`otel` extra)
- `LocalIssuer` test helper
