"""Problem Details (RFC 9457) for every error response."""

import logging
import re
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from necsora_core import context

PROBLEM_BASE_URL = "https://necsora.com/problems/"
PROBLEM_MEDIA_TYPE = "application/problem+json"

logger = logging.getLogger("necsora.errors")


class Problem(Exception):
    """Raise from anywhere in a request to return a Problem Details response."""

    def __init__(
        self,
        status: int,
        slug: str,
        title: str,
        detail: str | None = None,
        *,
        headers: dict[str, str] | None = None,
        **extensions: Any,
    ) -> None:
        super().__init__(detail or title)
        self.status = status
        self.slug = slug
        self.title = title
        self.detail = detail
        self.headers = headers or {}
        self.extensions = extensions


class BadRequest(Problem):
    def __init__(self, detail: str | None = None, **extensions: Any) -> None:
        super().__init__(400, "bad-request", "Bad request", detail, **extensions)


class Unauthorized(Problem):
    def __init__(self, detail: str | None = None) -> None:
        super().__init__(
            401,
            "unauthorized",
            "Authentication required",
            detail,
            headers={"WWW-Authenticate": "Bearer"},
        )


class Forbidden(Problem):
    def __init__(self, detail: str | None = None, **extensions: Any) -> None:
        super().__init__(403, "forbidden", "Not allowed", detail, **extensions)


class NotFound(Problem):
    def __init__(self, detail: str | None = None) -> None:
        super().__init__(404, "not-found", "Resource not found", detail)


class Conflict(Problem):
    def __init__(self, detail: str | None = None, **extensions: Any) -> None:
        super().__init__(409, "conflict", "Conflict", detail, **extensions)


class ServiceUnavailable(Problem):
    def __init__(self, detail: str | None = None) -> None:
        super().__init__(503, "service-unavailable", "Service unavailable", detail)


def _correlation_id(request: Request) -> str | None:
    return getattr(request.state, "correlation_id", None) or context.correlation_id.get()


def problem_response(
    request: Request,
    status: int,
    slug: str,
    title: str,
    detail: str | None = None,
    headers: dict[str, str] | None = None,
    **extensions: Any,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": PROBLEM_BASE_URL + slug,
        "title": title,
        "status": status,
        "instance": request.url.path,
    }
    if detail:
        body["detail"] = detail
    if (cid := _correlation_id(request)) is not None:
        body["correlationId"] = cid
    body.update(extensions)
    return JSONResponse(body, status_code=status, headers=headers, media_type=PROBLEM_MEDIA_TYPE)


def _slug(status: int) -> tuple[str, str]:
    try:
        phrase = HTTPStatus(status).phrase
    except ValueError:
        phrase = "Error"
    return phrase.lower().replace(" ", "-").replace("'", ""), phrase


_HTTP_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}


def _template_regex(template: str) -> re.Pattern[str]:
    parts = re.split(r"(\{[^}]+\})", template)
    pattern = "".join("[^/]+" if part.startswith("{") else re.escape(part) for part in parts)
    return re.compile(f"^{pattern}$")


def _allowed_methods(request: Request) -> set[str]:
    """All methods served at the request path. Starlette only reports the methods of the
    first matching route, so we combine plain routes with the app's OpenAPI paths."""
    path = request.scope.get("path", "")
    allowed: set[str] = set()
    for route in request.app.router.routes:
        regex, methods = getattr(route, "path_regex", None), getattr(route, "methods", None)
        if regex is not None and methods and regex.match(path):
            allowed |= set(methods)
    for template, item in request.app.openapi().get("paths", {}).items():
        if _template_regex(template).match(path):
            allowed |= {method.upper() for method in item if method in _HTTP_METHODS}
    return allowed


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(Problem)
    async def _problem(request: Request, exc: Problem) -> JSONResponse:
        return problem_response(
            request, exc.status, exc.slug, exc.title, exc.detail, exc.headers, **exc.extensions
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        slug, title = _slug(exc.status_code)
        detail = exc.detail if isinstance(exc.detail, str) and exc.detail != title else None
        headers = dict(exc.headers or {})
        if exc.status_code == 405 and (allowed := _allowed_methods(request)):
            headers["Allow"] = ", ".join(sorted(allowed))
        return problem_response(request, exc.status_code, slug, title, detail, headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {
                "location": ".".join(str(part) for part in err["loc"]),
                "message": err["msg"],
            }
            for err in exc.errors()
        ]
        return problem_response(
            request,
            422,
            "validation-error",
            "Invalid data",
            "The request contains invalid fields",
            errors=errors,
        )

    @app.exception_handler(Exception)
    async def _unexpected(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error")
        return problem_response(request, 500, "internal-error", "Internal error")
