"""Liveness, readiness and version endpoints."""

import inspect
import logging
from collections.abc import Awaitable, Callable, Mapping

from fastapi import APIRouter
from fastapi.responses import JSONResponse

ReadyCheck = Callable[[], object] | Callable[[], Awaitable[object]]

logger = logging.getLogger("necsora.health")


def health_router(
    name: str, version: str, commit: str, ready_checks: Mapping[str, ReadyCheck]
) -> APIRouter:
    router = APIRouter(tags=["health"])

    @router.get("/health", summary="Liveness probe", operation_id="health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @router.get("/ready", summary="Readiness probe", operation_id="ready")
    async def ready() -> JSONResponse:
        results: dict[str, str] = {}
        for check_name, check in ready_checks.items():
            try:
                outcome = check()
                if inspect.isawaitable(outcome):
                    outcome = await outcome
                results[check_name] = "ok" if outcome is not False else "failed"
            except Exception as exc:  # noqa: BLE001 - any failure means not ready
                logger.warning("Readiness check failed", extra={"check": check_name})
                results[check_name] = f"failed: {type(exc).__name__}"
        ok = all(value == "ok" for value in results.values())
        return JSONResponse(
            {"status": "ready" if ok else "not-ready", "checks": results},
            status_code=200 if ok else 503,
        )

    @router.get("/version", summary="Component version", operation_id="version")
    async def version_info() -> dict[str, str]:
        return {"name": name, "version": version, "commit": commit}

    return router
