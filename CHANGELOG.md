# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.3.0] - 2026-12-05

### Added
- `x-necsora-read-only: true` on an OpenAPI operation marks its MCP tool as read-only (and idempotent), for queries sent as `POST`

## [0.2.0] - 2026-12-03

### Added
- `necsora_core.events`: CloudEvents envelope, `EventTables` (outbox, processed events), `EventBus` with transactional publishing, outbox relay and idempotent consumers
- Brokers: `InMemoryBroker` and `NatsBroker` (JetStream, `nats` extra), selected with `broker_from_url`
- `create_app(mcp=True)`: MCP server at `/mcp` generated from the versioned OpenAPI operations (`mcp` extra)
- `create_app(lifespan=...)` is composed with the MCP session manager lifecycle

### Changed
- Token verification runs in a thread pool, so JWKS fetches never block the event loop
- `sqlalchemy` is now a dependency (used by the event tables)

## [0.1.0] - 2026-12-03

### Added
- `create_app` factory wiring logging, correlation ids, errors, auth, health and telemetry
- JSON logging with correlation, tenant and trace ids
- Problem Details (RFC 9457) error handling
- OIDC bearer-token verification with scopes, tenant and actor claims
- `/health`, `/ready`, `/version` endpoints
- Optional OpenTelemetry tracing (`otel` extra)
- `LocalIssuer` test helper
