# Necsora Conventions

> Status: **draft v0** — anything may still change. `0.x` versions make no compatibility guarantees.

This repository defines the shared rules that allow Necsora components to be **composed** into applications, by people and by agents alike.

A component is a reusable building block (identity, notifications, agent execution, …) that:

- solves a problem **on its own** and starts with a single command;
- declares in a **manifest** (`component.yaml`) what it provides and what it requires;
- follows the **conventions** for APIs, events, identity, configuration and observability;
- can be exposed as a service, as a library and as an **MCP server**.

An application is itself a manifest (`application.yaml`) that lists its components and how they are wired together.

## Contents

| Path | What it contains |
|---|---|
| [`docs/01-principles.md`](docs/01-principles.md) | Guiding principles and glossary |
| [`docs/02-component-manifest.md`](docs/02-component-manifest.md) | `component.yaml` specification |
| [`docs/03-technical-conventions.md`](docs/03-technical-conventions.md) | APIs, events, identity, config, observability, versioning |
| [`docs/04-composition.md`](docs/04-composition.md) | `application.yaml` specification and how an app is composed |
| [`docs/05-component-repo-layout.md`](docs/05-component-repo-layout.md) | Standard layout of a component repository and compliance checklist |
| [`docs/06-development-standards.md`](docs/06-development-standards.md) | How code is written, verified and released, by people and agents |
| [`schemas/`](schemas/) | JSON Schemas for manifests and events |
| [`examples/`](examples/) | Example manifests (components and an application) |
| [`src/necsora_conventions/`](src/necsora_conventions/) | Validation rules as a Python package (`necsora-validate` CLI) |
| [`tools/validate.py`](tools/validate.py) | Validator usable from a source checkout |

## Starting a project

| To create | Use |
|---|---|
| A component | [`component-template`](https://github.com/Necsora-community/component-template) |
| An application | [`application-template`](https://github.com/Necsora-community/application-template) |
| The deployment files of an application | [`necsora-deployer`](https://github.com/Necsora-community/necsora-deployer) |

## Validating a manifest

The rules are packaged as `necsora-conventions`, used by the CLI, by CI and by the catalog service, so every tool applies the same checks.

```bash
pip install "necsora-conventions @ git+https://github.com/Necsora-community/necsora-conventions@v0.6.0"
necsora-validate examples/components/notifications/component.yaml --check-files
necsora-validate examples/applications/association-manager.yaml \
    --components examples/components
```

From a source checkout without installing: `python tools/validate.py ...` (requires `pyyaml` and `jsonschema`).

In Python:

```python
from necsora_conventions import check_component, check_application, best_version

errors = check_component(manifest, check_files=True, file_exists=lambda ref: ref in repo_files)
```

The validator checks the schema and, for applications, that referenced components exist, versions are compatible and dependencies are satisfied.

## License

This repository is licensed under the [GNU Affero General Public License v3.0](LICENSE) (`AGPL-3.0-only`), with an additional attribution requirement under Section 7(b): see [`NOTICE`](NOTICE). The Necsora name and logo are not covered by the license.

## Contributing

Changes to the spec start with a proposal (an issue labeled `rfc`) followed by a pull request that updates the document, schema and examples together.
