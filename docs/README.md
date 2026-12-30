# Necsora Conventions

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
| [`01-principles.md`](01-principles.md) | Guiding principles and glossary |
| [`02-component-manifest.md`](02-component-manifest.md) | `component.yaml` specification |
| [`03-technical-conventions.md`](03-technical-conventions.md) | APIs, events, identity, config, observability, versioning |
| [`04-composition.md`](04-composition.md) | `application.yaml` specification and how an app is composed |
| [`05-component-repo-layout.md`](05-component-repo-layout.md) | Standard layout of a component repository and compliance checklist |
| [`06-development-standards.md`](06-development-standards.md) | How code is written, verified and released, by people and agents |
| [`07-one-component.md`](07-one-component.md) | Proposal: component and application become one concept |
| [`workflows.md`](workflows.md) | Reusable GitHub Actions workflows: CI of a component, deployment report |
| [`deployer.md`](deployer.md) | `necsora-deploy`: from `application.yaml` to the deployment files |
| [`schemas/`](../schemas/) | JSON Schemas for manifests and events |
| [`examples/`](../examples/) | Example manifests (components and an application) |
| [`src/necsora_core/conventions/`](../src/necsora_core/conventions/) | Validation rules (`necsora_core.conventions`, `necsora-validate` CLI) |

## Starting a project

| To create | Use |
|---|---|
| A component | [`component-template`](https://github.com/Necsora-community/component-template) |
| An application | [`application-template`](https://github.com/Necsora-community/application-template) |
| The deployment files of an application | [`necsora-deploy`](deployer.md) |

## Validating a manifest

The rules are part of `necsora-core`, used by the CLI, by CI and by the catalog service, so every tool applies the same checks.

```bash
pip install "necsora-core @ git+https://github.com/Necsora-community/necsora-core@v0.11.0"
necsora-validate examples/components/notifications/component.yaml --check-files
necsora-validate examples/applications/association-manager.yaml \
    --components examples/components
```

In Python:

```python
from necsora_core.conventions import check_component, check_application, best_version

errors = check_component(manifest, check_files=True, file_exists=lambda ref: ref in repo_files)
```

The validator checks the schema and, for applications, that referenced components exist, versions are compatible and dependencies are satisfied.

## License

This repository is licensed under the [GNU Affero General Public License v3.0](LICENSE) (`AGPL-3.0-only`), with an additional attribution requirement under Section 7(b): see [`NOTICE`](../NOTICE). The Necsora name and logo are not covered by the license.

## Contributing

Changes to the spec start with a proposal (an issue labeled `rfc`) followed by a pull request that updates the document, schema and examples together.
