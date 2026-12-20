"""Structured JSON logging, one object per line on stdout."""

import json
import logging
import sys
from datetime import UTC, datetime

from necsora_core import context

_STANDARD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message"}


def _trace_ids() -> dict[str, str]:
    try:
        from opentelemetry import trace
    except ImportError:
        return {}
    span_context = trace.get_current_span().get_span_context()
    if not span_context.is_valid:
        return {}
    return {
        "traceId": f"{span_context.trace_id:032x}",
        "spanId": f"{span_context.span_id:016x}",
    }


class JsonFormatter(logging.Formatter):
    def __init__(self, component: str) -> None:
        super().__init__()
        self.component = component

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=UTC)
        entry: dict[str, object] = {
            "timestamp": timestamp.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname.lower(),
            "message": record.getMessage(),
            "component": self.component,
            "logger": record.name,
        }
        entry.update(_trace_ids())
        if (cid := context.correlation_id.get()) is not None:
            entry["correlationId"] = cid
        if (customer := context.customer_id.get()) is not None:
            entry["customerId"] = customer
        if (tid := context.tenant_id.get()) is not None:
            entry["tenantId"] = tid
        # Fields passed with logger.info("...", extra={...})
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def configure_logging(component: str, level: str = "info") -> None:
    """Route all logs (including uvicorn's) through the JSON formatter."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(component))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel("WARNING" if level.lower() == "warn" else level.upper())
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers[:] = []
        uvicorn_logger.propagate = True
