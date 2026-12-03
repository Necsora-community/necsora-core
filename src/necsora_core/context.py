"""Request-scoped context shared by logging, errors and auth."""

from contextvars import ContextVar

correlation_id: ContextVar[str | None] = ContextVar("necsora_correlation_id", default=None)
tenant_id: ContextVar[str | None] = ContextVar("necsora_tenant_id", default=None)
