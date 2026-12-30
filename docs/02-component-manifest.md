# 2. Component manifest (`component.yaml`)

Every component repository has a `component.yaml` file at its root. The formal schema is in [`schemas/component.schema.json`](../schemas/component.schema.json).

## Minimal example

```yaml
apiVersion: necsora.com/v0
kind: Component
metadata:
  name: notifications
  version: 0.1.0
  description: Sends notifications via email, push and webhook
  license: AGPL-3.0-only
  repository: https://github.com/necsora/notifications
runtime:
  image: ghcr.io/necsora/notifications:0.1.0
  port: 8080
```

## Sections

### `metadata` (required)

| Field | Type | Notes |
|---|---|---|
| `name` | string | kebab-case, unique within the organization. Used as prefix for variables, events and paths |
| `version` | semver | Version of the component (not of its API) |
| `description` | string | One sentence: what it does. Agents also read it to choose the component |
| `license` | SPDX id | E.g. `AGPL-3.0-only` |
| `repository` | URL | |
| `maintainers` | list | `{ name, email }` |
| `tags` | list | Keywords for the catalog |
| `maturity` | enum | `experimental` · `beta` · `stable` · `deprecated` |

### `runtime` (required for service components)

| Field | Notes |
|---|---|
| `image` | OCI image |
| `port` | Internal HTTP port |
| `health.liveness` | Default `/health` |
| `health.readiness` | Default `/ready` |

### `provides`

```yaml
provides:
  api:
    openapi: ./api/openapi.yaml
    basePath: /v1
  events:
    - type: com.necsora.notifications.notification.sent
      schema: ./events/notification.sent.json
  mcp:
    enabled: true
    path: /mcp
  library:
    - language: python
      package: necsora-notifications
```

- `api`: OpenAPI 3.1 contract. The gateway exposes the component under `/<name>/v<major>/…`.
- `ui`: `{ title }`. The component serves its frontend at `/` from its own image, with relative addresses, and the gateway lists it in `/components.json` so that frontends can link each other.
- `events`: published events. The `type` follows [the naming convention](03-technical-conventions.md#events).
- `mcp`: if `enabled`, the component exposes an MCP server (Streamable HTTP) whose tools mirror the API operations.
- `library`: packages for using the component in-process.

### `consumes`

```yaml
consumes:
  events:
    - type: com.necsora.identity.user.created
      required: false
  apis:
    - component: identity
      version: ^0
```

Events with `required: false` enrich the behavior, but the component works without them.

### `requires`

```yaml
requires:
  resources:
    - name: db
      type: postgres
    - name: bus
      type: broker
  components:
    - name: identity
      version: ^0
```

A required component says its `version`, or a local `source`, and optionally how it runs when this component is deployed: `path` (default `/<name>`), `config`, `secretRef`, `bindings`. These are applied only by the component being deployed, the root; see [Composition](04-composition.md#deploying-a-component). `gateway: { host }`, also read only on the root, is the public host name.

Allowed resource types: `postgres`, `redis`, `object-storage`, `broker`, `smtp`, `llm`.
For each resource the component receives the standard environment variables (see [configuration](03-technical-conventions.md#configuration)).

### `config`

```yaml
config:
  - name: NOTIFICATIONS_DEFAULT_SENDER
    description: Default sender for emails
    required: true
  - name: NOTIFICATIONS_PUSH_KEY
    description: Key for the push service
    secret: true
```

Every component-specific variable starts with the component name in upper case (`-` → `_`).

### `security`

```yaml
security:
  auth: oidc        # oidc | api-key | none
  scopes:
    - notifications:send
    - notifications:read
  tenancy: multi    # single | multi
```

`multi` means the component keeps data per application tenant: its operations live under `/v1/tenants/{tenantId}/...` and every record is keyed by the customer tenant (`tid` claim) and that `tenantId`. See [Multi-tenancy](03-technical-conventions.md#multi-tenancy). `necsora-validate --check-files` checks the paths of the OpenAPI file.

### `cost`

Optional. The cost policy of using the component, so that people and agents can weigh it before composing an application.

```yaml
cost:
  model: usage         # free | flat | usage
  currency: EUR        # ISO 4217, required unless model is free
  unit: run            # usage: what the price is charged per
  price: 0.02          # usage: per unit; flat: per period
  freeQuota: 100       # units per month at no charge
  maxMonthlyCost: 500  # spending cap per month, in currency
  notes: Model tokens are billed by the provider
```

- `free`: no `price` or `freeQuota`.
- `flat`: `currency`, `price` and `period` (`month` or `year`).
- `usage`: `currency`, `price` and `unit`.

The policy belongs to a version: a change of price is a new release.

### `agent`

Guidance for agents that compose applications or use the component.

```yaml
agent:
  summary: >
    Use this component when an application needs to notify users or
    external systems about an event. It does not manage user preferences.
  examples:
    - "Send a welcome email when a user signs up"
```

## Validity rules

1. `metadata.name` must match the repository name.
2. Every referenced file (OpenAPI, event schemas) must exist in the repository.
3. Every event in `provides.events` must start with `com.necsora.<name>.`.
4. Every variable in `config` must start with `<NAME>_`.
5. Every scope in `security.scopes` must start with `<name>:`.
6. If `mcp.enabled` is true, `api` must be present too.
