# Instructions for agents

These rules are binding. The full text is in the [Necsora development standards](https://github.com/Necsora-community/necsora-core/blob/main/docs/06-development-standards.md); the behaviour of components is in the [technical conventions](https://github.com/Necsora-community/necsora-core/blob/main/docs/03-technical-conventions.md).

## Commands

| What | Command |
|---|---|
| Install | `pip install -e ".[dev,otel,nats,mcp]"` |
| Tests | `pytest` |
| Lint and format check | `ruff check . && ruff format --check .` |
| Format | `ruff check --fix . && ruff format .` |

## Before saying "done"

1. Tests, lint and format check pass. If one fails or cannot be run, say so.
2. New behaviour has tests; multi-tenant code has a tenant isolation test.
3. Documentation and changelog are updated if users are affected.

## Always

- Write code, comments, commits and documentation in English.
- Follow the style of the surrounding code and choose the simplest solution.
- Use Conventional Commits, one coherent change per commit.

## Work autonomously

Carry the task through to the end. You do not need to ask before editing, adding dependencies, running commands, creating branches, committing, pushing, opening pull requests or publishing a release (version tag and images) once tests and CI pass, then updating what depends on it. If a detail is ambiguous, take the most reasonable option and say what you assumed.

Changes to authentication, permissions, tenant isolation, destructive migrations or security configuration go on a branch with a pull request: do not merge them, a person reviews them.

## Ask first

- Deleting data, volumes or environments; rewriting published history.
- Deploying to production.
- When the task can only be completed by breaking a rule.

## Never

- Weaken, skip or delete tests to make them pass.
- Commit secrets or `.env` files, or write secrets and tokens to logs.
- Disable security controls to make something work.
- Use production credentials or copy production data.

## Database tables

- The primary key of every table is `id_<table name>`, filled by a database sequence: use `necsora_core.tables.primary_key`. Natural or composite keys become unique constraints.
- Every table records who inserted and who last modified each row (`created_by`, `updated_by`): use `authorship_columns`.
- Column names are in English. A foreign key references the primary key of the other table and has its name, `id_<table name>`.

## About this project

Shared runtime library of the Necsora components: logging, errors, auth, tenancy, health and telemetry. See `README.md`.

- Components and templates depend on its public API: a breaking change needs an `Upgrade` note in `CHANGELOG.md`.
- A lot of this code is authentication and tenant isolation: put changes to those on a branch with a pull request.
- What the deployer (`necsora_core.deployer`) generates decides whether authentication is on: treat that as security configuration.
- Pushing a version tag is a release: do it only once tests and CI pass.
- The workflows in `.github/workflows/` with `workflow_call` are used by every component through the moving tag `v0`: move it at each release, see `docs/workflows.md`.
