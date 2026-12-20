"""CloudEvents 1.0 envelope, as required by the Necsora conventions."""

import re
from datetime import UTC, datetime
from typing import Any

from necsora_core import context
from necsora_core.ids import new_ulid

EVENT_TYPE = re.compile(
    r"^com\.necsora\.[a-z][a-z0-9-]*\.[a-z][a-z0-9-]*\.[a-z][a-z0-9-]*(\.v[0-9]+)?$"
)


def _traceparent() -> str | None:
    try:
        from opentelemetry import trace
    except ImportError:
        return None
    span_context = trace.get_current_span().get_span_context()
    if not span_context.is_valid:
        return None
    flags = int(span_context.trace_flags)
    return f"00-{span_context.trace_id:032x}-{span_context.span_id:016x}-{flags:02x}"


def make_event(
    component: str,
    event_type: str,
    data: dict[str, Any],
    *,
    subject: str | None = None,
    customer_id: str | None = None,
    tenant_id: str | None = None,
    correlation_id: str | None = None,
    include_tenant: bool = True,
) -> dict[str, Any]:
    """Build a CloudEvent. Customer tenant, application tenant and correlation id default to
    the current request context.

    ``customerid`` is the customer tenant (the ``tid`` claim) and ``tenantid`` the application
    tenant. ``include_tenant=False`` (single-tenant components) sets neither."""
    if not EVENT_TYPE.match(event_type):
        raise ValueError(f"Invalid event type '{event_type}'")
    if not event_type.startswith(f"com.necsora.{component}."):
        raise ValueError(f"Event type '{event_type}' must start with 'com.necsora.{component}.'")

    event: dict[str, Any] = {
        "specversion": "1.0",
        "id": new_ulid(),
        "source": f"/{component}",
        "type": event_type,
        "time": datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "datacontenttype": "application/json",
        "correlationid": correlation_id or context.correlation_id.get() or new_ulid(),
        "data": data,
    }
    if subject is not None:
        event["subject"] = subject
    customer = customer_id if customer_id is not None else context.customer_id.get()
    tenant = tenant_id if tenant_id is not None else context.tenant_id.get()
    if include_tenant and customer is not None:
        event["customerid"] = customer
    if include_tenant and tenant is not None:
        event["tenantid"] = tenant
    if (traceparent := _traceparent()) is not None:
        event["traceparent"] = traceparent
    return event
