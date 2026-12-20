"""Request-scoped context shared by logging, errors and auth."""

from contextvars import ContextVar

correlation_id: ContextVar[str | None] = ContextVar("necsora_correlation_id", default=None)
customer_id: ContextVar[str | None] = ContextVar("necsora_customer_id", default=None)
"""Customer tenant: the ``tid`` claim of the token."""
tenant_id: ContextVar[str | None] = ContextVar("necsora_tenant_id", default=None)
"""Application tenant: the ``{tenantId}`` segment of the path."""
