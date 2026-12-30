# 1. Guiding principles

1. **Useful on its own.** Every component solves a concrete problem even outside the Necsora ecosystem. If it only works together with the others, it is not a component yet.
2. **Contract-first.** The contract (OpenAPI, AsyncAPI, manifest) comes before the code. The contract is the official documentation.
3. **Private data.** Each component owns its data. No other component accesses its database: access goes through APIs or events.
4. **Events for changes, APIs for reads.** State changes propagate through asynchronous events; synchronous calls are for reading data or triggering a specific action.
5. **Humans and agents on equal footing.** Every operation exposed through the API is also available as an MCP tool, with the same authorization.
6. **Convention over configuration.** Paths, headers, event names and variables follow fixed rules: composing must not require decisions.
7. **Observable by default.** Structured logs, metrics and tracing are present from the very first version.
8. **Extracted, not invented.** A component is born from a real application and becomes stable (`1.0`) only after serving at least two different applications.

## Glossary

| Term | Meaning |
|---|---|
| **Component** | Reusable, independently releasable unit, described by `component.yaml` |
| **Application** | Composition of components and resources, described by `application.yaml` |
| **Resource** | Infrastructure required by a component (Postgres, Redis, object storage, broker) |
| **Capability** | What a component provides: API, events, MCP tools, library |
| **Customer tenant** | The account of whoever uses a component, identified by the `tid` claim; the unit of authentication, metering and cost |
| **Application tenant** | A customer of an application built on components, identified by the `{tenantId}` path segment chosen by that application; the unit of data isolation |
| **Composer** | Tool (or agent) that reads manifests and generates deployment configuration |
