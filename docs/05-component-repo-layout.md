# 5. Component repository layout

The `component-template` repository generates this structure, already compliant.

```
<component-name>/
├── component.yaml          # manifest
├── README.md               # what it does, 1-minute quickstart, examples
├── LICENSE
├── NOTICE                  # Necsora attribution
├── CHANGELOG.md
├── api/
│   └── openapi.yaml
├── events/
│   ├── asyncapi.yaml
│   └── *.json              # payload JSON Schemas
├── src/                    # service code
├── migrations/
├── sdk/                    # client / in-process libraries (optional)
├── tests/
│   ├── unit/
│   ├── contract/           # checks the implementation against openapi/asyncapi
│   └── e2e/
├── docker-compose.yaml     # local startup with the required resources
├── Dockerfile
└── .github/workflows/
    ├── ci.yaml             # lint, tests, manifest and contract validation
    └── release.yaml        # image, packages, tag
```

## Compliance checklist

A component complies with spec `v0` if:

- [ ] `component.yaml` is valid (`tools/validate.py`)
- [ ] `docker compose up` starts the component and its resources with no manual steps
- [ ] the README contains: a one-sentence description, a quickstart, an example API call, the list of events
- [ ] `/health`, `/ready` and `/version` respond
- [ ] errors follow RFC 9457
- [ ] logs are JSON and include `traceId` and `correlationId`
- [ ] events are CloudEvents with a compliant `type`, and producers use an outbox
- [ ] consumers are idempotent (a test delivers the same event twice)
- [ ] contract tests run in CI
- [ ] if exposed via MCP, every tool maps to an `operationId`
- [ ] `LICENSE` and `NOTICE` are present
- [ ] every table has the primary key `id_<table name>`, filled by a sequence; natural and composite keys are unique constraints
- [ ] column names are in English, and foreign keys are named after the primary key they reference
- [ ] every table has `created_by` and `updated_by`
- [ ] fields with a finite set of values reference an `enum_<domain>` table, with no free text, `CHECK` list or `ENUM`

## Recommended README structure

1. One sentence: what it solves
2. GIF or screenshot
3. Quickstart (`docker compose up`, one `curl`)
4. Usage as a library
5. Usage from an agent (MCP)
6. APIs and events (links to the contracts)
7. Configuration (table generated from the manifest)
8. How to compose it into a Necsora application
