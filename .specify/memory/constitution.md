# necsora-core Constitution

Shared runtime library of the Necsora components: logging, errors, auth, tenancy, health and telemetry. See `README.md`.

- Components and templates depend on its public API: a breaking change needs an `Upgrade` note in `CHANGELOG.md`.
- A lot of this code is authentication and tenant isolation: put changes to those on a branch with a pull request.
- Pushing a version tag is a release: do it only once tests and CI pass.

## Core Principles

### I. Contracts come first

The public contract of the project (API file, schemas, public functions, template answers) is what
others depend on. Code and contract MUST change together, and a breaking change MUST carry an
`Upgrade` note in the changelog.

### II. Tenant isolation and permissions

Multi-tenant code keeps data by customer tenant, taken from the token, and application tenant,
taken from the path. A caller MUST NOT be able to choose the customer tenant. Multi-tenant code
MUST have a tenant isolation test.

### III. Database tables

- The primary key of every table is `id_<table name>`, filled by a database sequence. Natural or
  composite keys are unique constraints.
- Column names are in English. A foreign key references the primary key of the other table and has
  its name.
- Every table records `created_by` and `updated_by`.
- A field with a finite set of values references a domain table `enum_<domain>` (`code`,
  `description`, `description_it`, `description_en`, `valid_from`, `valid_to`). Free text, `CHECK`
  lists and `ENUM` types are not used for them.

A migration MUST keep the existing data, and its upgrade note MUST say how to go back.

### IV. Verified before done

New behaviour MUST have tests. Tests, lint and format check MUST pass before work is called done;
a check that fails or cannot be run MUST be reported. Tests MUST NOT be weakened, skipped or
deleted to make them pass. Documentation and changelog are updated when users are affected.

### V. Simplicity and consistency

Choose the simplest solution and follow the style of the surrounding code. Code, comments, commits
and documentation are in English.

## Security Constraints

- Secrets are kept in a secret manager. Secrets and `.env` files MUST NOT be committed, and secrets
  and tokens MUST NOT be written to logs.
- Security controls MUST NOT be disabled to make something work.
- Production credentials and copies of production data MUST NOT be used.

## Development Workflow

- Feature specifications are in `specs/`. Conventional Commits, one coherent change per commit.
- Without asking: edit, add dependencies, run commands, branch, commit, push, open pull requests,
  and publish a release once tests and CI pass, then update what depends on it.
- Changes to authentication, permissions, tenant isolation, destructive migrations or security
  configuration go on a branch with a pull request. A person reviews and merges them.
- Ask first: deleting data, volumes or environments, rewriting published history, deploying to
  production, or when a task can only be completed by breaking a rule.
- When a detail is ambiguous, take the most reasonable option and state the assumption.

## Governance

`AGENTS.md`, the Necsora development standards and the technical conventions are binding; this
constitution restates them for Spec Kit. When they differ, they win and the constitution is
amended. Amendments are commits to this file, with a new version: major for a principle removed or
redefined, minor for a principle added, patch for wording. Every plan MUST include a Constitution
Check against these principles.

**Version**: 1.0.0 | **Ratified**: 2026-12-27 | **Last Amended**: 2026-12-27
