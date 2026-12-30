# 4. Composition

A component says in its `component.yaml` what it needs to run: resources and other components. Deploying it deploys all of that. There is no separate application manifest: what used to be an application is a component that requires others.

## Example

```yaml
requires:
  resources:
    - name: db
      type: postgres
    - name: bus
      type: broker
  components:
    - name: necsora-identity
      version: ^0.18
      config:
        NECSORA_IDENTITY_CLERK_CUSTOMER: association
    - name: members
      source: ../members      # a component in a local folder
      path: /members

gateway:
  host: api.example.org
```

## Deploying a component

`necsora-deploy component.yaml` deploys a component with everything it requires, directly or not:

- the root is built from its folder and served at `/`; the others under their `path` (default `/<name>`);
- a component required more than once runs once, and every range must accept its version;
- only the direct requirements of the root can set `config`, `secretRef`, `bindings` and `path`;
- `resources` are the union of those the components require;
- the variables of the root that have no default come from `.env`.

## Rules

1. **Components**: the manifest of each one comes from a local `source`, from a folder of manifests or from the catalog, and satisfies `version`.
2. **Resources**: each `requires.resources` entry is wired through `bindings` (name in the component → name in the deployment), else to the resource with the same name and type, else to the only one of that type.
3. **Configuration**: `required` variables without a default are set in `config` or provided as a secret at deploy time (`secretRef`).
4. **Events**: for every `consumes.events` entry with `required: true`, some deployed component publishes it.
5. **Gateway**: components with an API or a frontend are reachable under their path; the gateway lists those with a frontend in `/components.json`, which their menus link.

The reference tool is [`necsora-deploy`](deployer.md), which generates a `docker-compose.yaml` and a Caddy gateway; tokens are checked by the components. [`component-template`](https://github.com/Necsora-community/component-template) creates a component ready for it.
