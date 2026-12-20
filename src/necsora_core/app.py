"""Application factory that wires every convention into a FastAPI app."""

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from typing import Any

from fastapi import FastAPI

from necsora_core.auth import TokenVerifier
from necsora_core.errors import install_error_handlers
from necsora_core.health import ReadyCheck, health_router
from necsora_core.logging import configure_logging
from necsora_core.middleware import CorrelationIdMiddleware
from necsora_core.settings import ComponentSettings
from necsora_core.telemetry import setup_telemetry
from necsora_core.usage import UsageMeter, UsageMiddleware

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def create_app(
    *,
    name: str,
    version: str,
    settings: ComponentSettings,
    description: str = "",
    ready_checks: Mapping[str, ReadyCheck] | None = None,
    lifespan: Lifespan | None = None,
    mcp: bool = False,
    mcp_instructions: str | None = None,
    usage: UsageMeter | None = None,
    **fastapi_kwargs: Any,
) -> FastAPI:
    """Create a FastAPI app with JSON logging, correlation ids, Problem Details errors,
    OIDC auth, health endpoints, optional OpenTelemetry tracing and, with ``mcp=True``,
    an MCP server at ``/mcp`` exposing the versioned API operations as tools."""
    configure_logging(name, settings.log_level)
    state: dict[str, Any] = {}

    @asynccontextmanager
    async def combined_lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            if (manager := state.get("mcp")) is not None:
                await stack.enter_async_context(manager.run())
            if lifespan is not None:
                await stack.enter_async_context(lifespan(app))
            if usage is not None:
                await usage.start()
                try:
                    yield
                finally:
                    await usage.stop()
            else:
                yield

    app = FastAPI(
        title=name,
        version=version,
        description=description,
        lifespan=combined_lifespan,
        **fastapi_kwargs,
    )
    app.state.settings = settings
    if usage is not None and usage.retention_days is None:
        usage.retention_days = settings.usage_call_retention_days
    app.state.usage = usage
    app.state.component = name
    app.state.token_verifier = (
        TokenVerifier.from_settings(settings) if settings.auth_mode == "oidc" else None
    )

    install_error_handlers(app)
    app.add_middleware(UsageMiddleware)
    app.add_middleware(CorrelationIdMiddleware)
    app.include_router(health_router(name, version, settings.git_commit, ready_checks or {}))
    if mcp:
        from necsora_core.mcp_tools import mount_mcp

        state["mcp"] = mount_mcp(
            app, name=name, version=version, instructions=mcp_instructions or description
        )
    setup_telemetry(app, name, settings.otel_exporter_otlp_endpoint)
    return app
