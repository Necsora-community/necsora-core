# 6. Development standards

> Status: **draft** for review.

How code is written, verified and released in Necsora repositories, by people and by agents alike. What a component must *do* is in [Technical conventions](03-technical-conventions.md); this document is about how we *work* on it.

The key words **MUST**, **SHOULD** and **MAY** are to be interpreted as described in RFC 2119.

A repository **MAY** add stricter rules in its own `AGENTS.md` or `docs/`. It **MUST NOT** relax these ones without writing down which rule and why.

## Code

- Python 3.12 or later. Ruff does both linting and formatting: line length 100, rules `E`, `F`, `I`, `UP`, `B`, `SIM`.
- Code, comments, commit messages, changelog and public documentation are written in English.
- Follow the style of the surrounding code.
- Prefer the simplest solution that meets the requirement. No abstractions without a present use.
- A new dependency **SHOULD** be added only when it brings a clear advantage; prefer mature, widely used libraries.
- Contracts come first: change `api/openapi.yaml` or `events/asyncapi.yaml` together with the code that implements them.

## Tests

- New behaviour **MUST** come with tests. A bug fix **SHOULD** start with a test that fails without it.
- Tests **MUST NOT** be weakened, skipped or deleted to make a change pass.
- Multi-tenant code **MUST** have a test showing that one tenant cannot read or change another's data.
- Event consumers **MUST** have a test that delivers the same event twice.

## Definition of done

A change is done only when:

1. lint, format check and tests pass locally;
2. the new behaviour is tested;
3. the documentation is updated, if visible behaviour changed;
4. the changelog is updated, if users of the repository are affected.

A check that fails, or that could not be run, **MUST** be reported as such.

## Git and releases

- Commits follow [Conventional Commits](https://www.conventionalcommits.org/): `feat:`, `fix:`, `docs:`, `test:`, `refactor:`, `chore:`; `!` marks a breaking change.
- One commit holds one coherent change. Unrelated fixes go in separate commits.
- Versions follow Semantic Versioning. The changelog follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), with an `Upgrade` section saying what users of the previous release have to do.
- Each release has a git tag `v<version>`.

## Security

- Secrets **MUST** be kept in a secret manager, never in the repository or in committed files. Only `.env.example` is committed.
- Secrets and tokens **MUST NOT** appear in logs or error responses.
- Input is validated at the boundary; SQL is never built by concatenating user input.
- Security controls (authentication, authorization, tenant isolation, CSP, rate limiting) **MUST NOT** be disabled to make something work.
- Production data **MUST NOT** be copied to other environments.

## Agents

Agents work autonomously: they carry a task through to the end without asking for confirmation at each step. An agent follows every rule above, and:

- **MUST** read the repository's `AGENTS.md` before changing anything;
- **MAY**, without asking, edit code and documentation, add dependencies, run commands, create branches, commit, push, open pull requests, and publish a release (version tag and images) once tests and CI pass, then update what depends on it;
- **SHOULD**, when a detail is ambiguous, take the most reasonable option and state the assumption in its report, instead of stopping;
- **MUST** ask before deleting data, volumes or environments, rewriting published history or deploying to production;
- **MUST** ask when a task can only be completed by breaking one of these rules;
- **MUST NOT** use production credentials.

Changes to authentication, permissions, tenant isolation, destructive migrations and security configuration **MUST** be reviewed by a person before they reach `main`: the agent puts them on a branch and opens a pull request, without merging it.

## Enforcement

| Rule | Checked by |
|---|---|
| Lint and format | CI |
| Tests | CI |
| Component manifest | CI |
| Docker image builds | CI |
| Everything else | Review |

The checks marked CI are those of the shared `python-component` workflow in `necsora-core` ([Shared workflows](workflows.md)). A repository that does not use it **SHOULD** run the same checks in its own workflow.
