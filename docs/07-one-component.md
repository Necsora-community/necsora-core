# 7. One concept: the component (proposal)

Status: **proposal, not implemented**. It replaces the distinction between component, module and application.

## The idea

There is one thing: a **component**. It has a backend and a frontend, it starts on its own with one command, and it can require other components. What used to be called an application is just a component that requires others.

| Today | Proposed |
|---|---|
| `component.yaml` and `application.yaml` | `component.yaml` only |
| `kind: Component`, `kind: Application` | `kind: Component` |
| `component-template` and `application-template` | `component-template` |
| Module register, install and uninstall per tenant | Gone: what a component requires is there for every tenant |
| One frontend for the application | Each component serves its own frontend |

## The manifest

A required component takes, besides its version, how it is run here. These fields are those that `application.yaml` has today.

```yaml
apiVersion: necsora.com/v0
kind: Component
metadata:
  name: gym-manager
  version: 0.1.0
  description: Members, courses and fees of a gym
  license: AGPL-3.0-only

runtime:
  image: ghcr.io/example/gym-manager:0.1.0
  port: 8080

provides:
  api:
    openapi: ./api/openapi.yaml
  ui:
    title: Gym

requires:
  resources:
    - name: db
      type: postgres
  components:
    - name: necsora-identity
      version: ^0.17
      config:
        NECSORA_IDENTITY_CLERK_CUSTOMER: gym-manager
      secretRef: [NECSORA_IDENTITY_CLERK_SECRET_KEY]

gateway:
  host: gym.example.org
```

- `requires.components[]`: `name`, `version` or `source`, and optionally `path`, `config`, `secretRef`, `bindings`.
- `path` defaults to `/<name>`. The component being deployed is served at `/`.
- When a component appears more than once in the tree of dependencies, one instance runs: the ranges must be compatible, and only the root may set its `config`.
- `gateway.host` is read only on the root.

## Deploying

`necsora-deploy component.yaml` deploys the component together with everything it requires, directly or not. `make up` in any component does the same, so developing a component and running a product are one workflow.

## Frontends

Each component with `provides.ui` serves its frontend from its own image, under the path the gateway gives it. All are on the same host, so the sign-in is shared. Every frontend shows a menu with the `title` of the others, which the gateway publishes in `/components.json`.

Consequences: a frontend must work under any path, and `necsora-identity` today works only at the root.

## Tenants and permissions

Without the register nothing calls `installation`. A component declares its groups, permissions and roles in identity the first time it serves a tenant, idempotently. Removing a component from the manifest leaves its data in place.

## Order of work

Each step is released and usable on its own.

1. `necsora-identity`: the frontend works under a path.
2. `necsora-core`: the manifest, validator and deployer accept the new form, and still read `application.yaml`.
3. `component-template`: a frontend and `make up` with the required components.
4. Components declare themselves to identity without the register.
5. The B2C application becomes a component; its register and modules screen are removed.
6. `application-template` is archived and `kind: Application` is removed.

## Decisions to take

1. **Per-tenant activation.** The proposal drops it. It is needed only if different tenants of one installation must have different components enabled, for example modules sold separately.
2. **Frontends.** The proposal keeps them separate, linked by a menu. The alternative is one shell that loads the screens of every component: more uniform for users, much more to build and to keep compatible.
3. **Name.** The proposal keeps "component".
