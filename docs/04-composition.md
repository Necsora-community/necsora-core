# 4. Composition (`application.yaml`)

An application is described by a manifest that lists its components, resources and external exposure. The **composer** (a script, a CLI or an AI factory agent) reads the manifests and generates the deployment configuration: `docker-compose.yaml` for local development, configuration for Railway or other platforms in production, and the gateway routes.

Schema: [`schemas/application.schema.json`](../schemas/application.schema.json).

## Example

```yaml
apiVersion: necsora.com/v0
kind: Application
metadata:
  name: association-manager
  version: 0.1.0
  description: Membership, fees and events management for a non-profit association

resources:
  - name: db
    type: postgres
    provider: supabase
  - name: bus
    type: broker
    provider: nats

components:
  - name: identity
    version: ^0.1
  - name: notifications
    version: ^0.1
    bindings:
      db: db
      bus: bus
    config:
      NOTIFICATIONS_DEFAULT_SENDER: info@example.org
  - name: members
    source: ./components/members   # local, app-specific component

gateway:
  host: api.example.org
  routes:
    - component: identity
      path: /auth
    - component: members
      path: /members
```

## Deploying a component

`necsora-deploy component.yaml` deploys a component with everything it requires, directly or not. It needs no `application.yaml`:

- the root is built from its folder and served at `/`; the others under their `path`;
- a component required more than once runs once, and every range must accept its version;
- `resources` are the union of those the components require;
- the variables of the root that have no default come from `.env`;
- the rules below apply to the result.

`application.yaml` is still accepted while applications move to this form.

## Resolution rules

1. **Components**: for each one the composer fetches `component.yaml` (from the catalog, a repository, or the local `source`) and checks that it satisfies `version`.
2. **Dependencies**: every `requires.components` entry of every component must be present in the application with a compatible version.
3. **Resources**: every `requires.resources` entry is wired through `bindings` (name in the component → name in the application). If the binding is missing, a resource with the same name and type is used; otherwise, if the application has exactly one resource of that type, that one is used.
4. **Configuration**: `required` variables without a default must be set in `config` or provided as a secret at deploy time (`secretRef`).
5. **Events**: for every `consumes.events` entry with `required: true`, some component in the application must publish it.
6. **Gateway**: only components with a route in `gateway.routes` are reachable from outside; the others communicate on the internal network only.

## What the composer generates

| Output | Contents |
|---|---|
| `docker-compose.yaml` | One service per component + local resources (Postgres, NATS, OTel collector) |
| Gateway configuration | Routes; where the gateway supports it, JWT validation and rate limiting |
| `.env.example` | All required variables, with descriptions |
| `deploy/<platform>/` | Configuration for the chosen platform |
| `catalog.json` | Summary of the app's APIs, events and MCP tools, useful for agents |

The composer is a separate project: this specification only defines its input format and rules.
The reference one is [`necsora-deploy`](deployer.md),
which generates a `docker-compose.yaml` and a Caddy gateway; there, tokens are checked by the
components. [`application-template`](https://github.com/Necsora-community/application-template)
creates a new application repository ready for it.
