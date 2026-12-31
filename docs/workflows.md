# Shared workflows

Reusable GitHub Actions workflows shared by [Necsora](https://necsora.com) repositories. A fix here reaches every component at once, without touching their repositories.

## `python-component.yaml`

CI for Python components generated from [`component-template`](https://github.com/necsora-community/component-template). It runs four parallel jobs:

| Job | What it checks |
|---|---|
| `lint` | `ruff check` and `ruff format --check` |
| `test` | `pytest` (no external services needed) |
| `manifest` | `component.yaml` against the [conventions](https://github.com/necsora-community/necsora-core/tree/main/docs) schema and rules, including referenced files |
| `docker` | The image builds (not pushed) |

### Usage

```yaml
# .github/workflows/ci.yaml in the component repository
name: ci

on:
  push:
  pull_request:

jobs:
  component:
    uses: necsora-community/necsora-core/.github/workflows/python-component.yaml@v0
    with:
      python-version: "3.12"
```

### Inputs

| Input | Default | Description |
|---|---|---|
| `python-version` | `3.12` | Python version for lint and tests |
| `conventions-ref` | `main` | Git ref of `necsora-community/necsora-core` used for manifest validation |
| `docker-build` | `true` | Build the Docker image |

## Versioning

The workflows are released with `necsora-core` (`vX.Y.Z`). The moving tag `v0` points to the latest compatible release: components reference `@v0`, so they receive fixes automatically; breaking changes go to `v1`. Moving it is part of every release:

```bash
git tag v0.10.0 && git tag -f v0 && git push origin v0.10.0 && git push -f origin v0
```
