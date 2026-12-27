# 3. Technical conventions

The key words **MUST**, **SHOULD** and **MAY** are to be interpreted as described in RFC 2119.

## Synchronous APIs

- The contract **MUST** be OpenAPI 3.1, stored in the repository as `api/openapi.yaml`.
- Resources use JSON with `camelCase` field names; paths are plural and kebab-case (`/v1/notification-templates`).
- The major version is part of the path (`/v1`). A breaking change leads to `/v2`; `v1` remains available for at least 6 months after deprecation.
- Errors **MUST** follow *Problem Details* (RFC 9457), `Content-Type: application/problem+json`:

  ```json
  {
    "type": "https://necsora.com/problems/validation-error",
    "title": "Invalid data",
    "status": 422,
    "detail": "The 'to' field is required",
    "instance": "/v1/notifications",
    "correlationId": "01JF3Q…"
  }
  ```

- Pagination is cursor-based: `?limit=50&cursor=…`, response `{ "items": [...], "nextCursor": "…" }`.
- `POST` operations that create resources or cause external side effects **MUST** accept the `Idempotency-Key` header.
- Dates and times in ISO 8601 UTC (`2026-12-03T08:00:00Z`); identifiers as ULIDs or UUIDv7 (time-sortable).

## Events

- The envelope **MUST** be **CloudEvents 1.0** in structured JSON mode ([schema](../schemas/event-envelope.schema.json)).
- The `type` follows the pattern `com.necsora.<component>.<entity>.<past-tense-action>`, e.g. `com.necsora.identity.user.created`.
- `source` is `/<component>` (e.g. `/identity`); `id` is a ULID.
- Required extensions: `customerid` and `tenantid` (when multi-tenant, see [Multi-tenancy](#multi-tenancy)) and `correlationid`. Tracing context goes in `traceparent` (Distributed Tracing extension).
- The event contract **SHOULD** be described in AsyncAPI (`events/asyncapi.yaml`) with a JSON Schema for each `data` payload.
- Delivery is **at-least-once**: consumers **MUST** be idempotent (deduplicate by `id`).
- Producers **MUST** use the *transactional outbox* pattern: the event is stored in the same transaction as the state change and published afterwards.
- An event describes a fact that has happened and is never modified. To change the shape of `data`, add an optional field; for incompatible changes publish a new `type` with a `.v2` suffix.
- The reference broker is NATS JetStream; the abstraction in components **MUST** allow replacing it. On NATS: all events go to the stream `NECSORA`; the subject is the event type without the `com.` prefix (`necsora.identity.user.created`); the message id (`Nats-Msg-Id`) is the event `id`, so JetStream drops duplicates; each consumer is a durable consumer named `<component>__<handler>`.
- Single-tenant components **MUST NOT** set `customerid` or `tenantid`.

## Identity and authorization

- Authentication via **OIDC**; calls carry `Authorization: Bearer <JWT>`.
- Claims used by components: `sub` (user or agent), `tid` (customer tenant, see [Multi-tenancy](#multi-tenancy)), `scope` (space-separated list), `act` (when an agent acts on behalf of a user, RFC 8693).
- Scopes have the form `<component>:<action>` (e.g. `notifications:send`).
- Agents authenticate as their own OIDC clients (client credentials) and receive only the scopes they need. Every agent action remains traceable through `sub` and `act`.
- Components do not handle passwords: that is the job of the `identity` component or an external OIDC-compatible provider.

## Multi-tenancy

There are two levels of tenant, and they are not the same thing:

| | Customer tenant | Application tenant |
|---|---|---|
| Who it is | The account of whoever uses the component (a member of the community, a company). Assigned by the issuer of the tokens when that party signs up | A customer of the application that uses the component (for example one gym in a gym-management app) |
| Who creates it | The token issuer, automatically | The application, which chooses the identifier |
| Where it travels | The `tid` claim of the token | The `{tenantId}` segment of the path |
| What it is for | Authentication boundary, usage metering and cost | Isolating the data of the application's own customers |

Rules for a component with `security.tenancy: multi`:

- Every operation lives under `/v1/tenants/{tenantId}/...`, for example `GET /v1/tenants/fit-point/members`. An operation that concerns the customer itself and no application tenant (its own settings, its usage) **MAY** live outside that prefix if it declares `x-necsora-account-level: true`.
- `tenantId` is an identifier chosen by the application. It is opaque to the component and is **not** a credential. It matches `^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$`. The component does not need to know it beforehand: an application tenant exists as soon as data is stored under it.
- The component **MUST** require a `tid` claim and **MUST** key every read and write by the pair (`tid`, `tenantId`). The same `tenantId` under two different `tid` values denotes two unrelated tenants. `tid` comes from the token and never from client-supplied parameters, so the application can invent any `tenantId` but cannot reach the data of another customer.
- The component **SHOULD** count its requests per `tid` and per (`tid`, `tenantId`), so that usage and cost ([`cost`](02-component-manifest.md#cost)) can be attributed to the customer and, if the customer wishes, passed on to its own customers.
- Events carry `customerid` (the `tid`) and `tenantid` (the application tenant); consumers propagate both. Logs include `customerId` and `tenantId`.
- With MCP the `tenantId` is an argument of every tool, because it is a path parameter.

A component with `tenancy: single` has no `/tenants/{tenantId}` prefix and does not set the two event extensions; it **MAY** still read `tid` to meter usage.

## Module installation

A component is installed per application tenant: a (`tid`, `tenantId`) pair.

- A component that can be installed **MUST** expose `GET`, `PUT` and `DELETE /v1/tenants/{tenantId}/installation`. `PUT` is called to install or upgrade it, `DELETE` to uninstall it. All three are idempotent.
- `GET` **MUST** return `name`, `version`, `requires` (component name → version range, the same as `requires.components` in the manifest), `installed` and `installedVersion`.
- `PUT` receives `{"installed": [{"name", "version"}]}`, what the application already has in the tenant, and **MUST** answer `409` with `missing` when a requirement is not met.
- `DELETE` **MUST NOT** delete the tenant's data. Only `?purge=true` does; a component that cannot do it answers `409`.
- An uninstalled component **MUST** refuse the tenant's calls with `409` (`module-not-installed`).
- Every application **MUST** expose `GET /v1/tenants/{tenantId}/modules`, returning `items` with the `name` and `version` of each installed component.
- An application **MUST NOT** install a component whose requirements are missing, or uninstall or change the version of one that another installed component needs.

`necsora-core` implements both sides (`necsora_core.modules`).

## Configuration

- Environment variables only (12-factor). No mandatory configuration files.
- Component-specific variables: `<COMPONENT_NAME>_` prefix.
- Standard variables provided by the composer:

| Variable | Meaning |
|---|---|
| `PORT` | HTTP port |
| `LOG_LEVEL` | `debug` · `info` · `warn` · `error` |
| `AUTH_MODE` | `oidc` (default) or `none`; `none` is for local development only |
| `OIDC_ISSUER_URL` | Issuer used to validate tokens |
| `OIDC_AUDIENCE` | Expected audience |
| `<RESOURCE>_URL` | URL of a required resource, from its `name` in `requires.resources` (e.g. `DB_URL`, `BUS_URL`) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | OpenTelemetry collector |
| `OTEL_SERVICE_NAME` | Component name |
| `GIT_COMMIT` | Commit the image was built from, reported by `/version` |

- Passwords, keys and tokens **MUST** be stored in a secret manager, never in the repository or in committed files. The component receives them as environment variables.
- Secrets never appear in logs or error responses.

## Health

- `GET /health` (liveness): `200` if the process is alive. Does not check dependencies.
- `GET /ready` (readiness): `200` if the component can serve requests (database reachable, migrations applied), otherwise `503`.
- `GET /version`: `{ "name": "...", "version": "...", "commit": "..." }`.

## Observability

- Tracing, metrics and logs via **OpenTelemetry** (OTLP).
- JSON logs on stdout, one object per line, with at least: `timestamp`, `level`, `message`, `component`, `traceId`, `spanId`, `correlationId`, `customerId` and `tenantId` (when present).
- The `correlationId` arrives in the `X-Correlation-Id` header (generated if missing) and is propagated to outgoing calls and events.
- Minimum metrics: requests per endpoint and status code, latency (histogram), events published and consumed, errors.

## Data

- Each component owns its own schema or database; migrations are versioned in the repository and applied at startup or by a dedicated command.
- The primary key of every table **MUST** be a column named `id_<table name>` (table `usage_calls` → `id_usage_calls`), filled by a database sequence. Natural or composite keys **MUST** be unique constraints.
- Column names **MUST** be in English.
- A foreign key **MUST** reference the primary key of the other table and have its name, `id_<table name>`.
- Every table **MUST** record who inserted the row (`created_by`) and who made the last change (`updated_by`).
- A field with a finite set of values **MUST** reference a domain table with a foreign key, not hold free text, a `CHECK` list or a database `ENUM`. The domain table is named `enum_<domain>` and has, besides the key and the authorship columns:
  - `code` (unique): what code and APIs use; the numeric key can differ between environments;
  - `description`, `description_it`, `description_en`;
  - `valid_from`, and `valid_to` (included; empty means still valid). A value past its dates stays readable on existing rows and **MUST NOT** be assigned to new ones.
- With a shared Postgres (e.g. Supabase), each component uses a dedicated **schema** named after the component, and a database user with access to that schema only.

## MCP (agents)

- If `provides.mcp.enabled`, the component exposes an MCP server via Streamable HTTP at `/mcp`.
- Each tool maps to an OpenAPI operation (`operationId` → tool name) and enforces the same scopes.
- Tool descriptions are written for an agent: what it does, when to use it, side effects.
- Operations with external side effects (sending email, payments) **SHOULD** be annotated accordingly (`destructiveHint` / `openWorldHint`).

## Versioning and releases

- Semantic Versioning for components, APIs and SDKs. In `0.x` any minor release may break compatibility.
- Changelog in *Keep a Changelog* format; commits follow *Conventional Commits*.
- Each release publishes: a git tag, the image `ghcr.io/necsora/<name>:<version>`, SDK packages and the updated manifest.
- A component becomes `1.0.0` / `stable` only after being used by at least two applications.
