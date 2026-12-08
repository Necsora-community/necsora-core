"""MCP server generated from the component's own OpenAPI operations.

Every versioned operation (``/v1/...``) with an ``operationId`` becomes an MCP tool with the
same name. Tool hints come from the HTTP method; an operation that changes nothing although it
is not a ``GET`` (a search or a validation sent as ``POST``) declares
``x-necsora-read-only: true`` in its OpenAPI operation, e.g. in FastAPI
``@router.post(..., openapi_extra={"x-necsora-read-only": True})``.

Calling a tool performs the real HTTP request against the component, in-process, forwarding
the caller's bearer token: agents get exactly the same validation, scopes, tenant isolation
and errors as any other client. Requires the ``mcp`` extra.
"""

import json
import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from necsora_core.errors import PROBLEM_BASE_URL, PROBLEM_MEDIA_TYPE, Problem

try:
    import httpx2 as httpx
except ImportError:  # pragma: no cover
    import httpx  # type: ignore[no-redef]

VERSIONED_PATH = re.compile(r"^/v\d+/")
HTTP_METHODS = ("get", "post", "put", "patch", "delete")
FORWARDED_HEADERS = ("authorization", "x-correlation-id")
READ_ONLY_EXTENSION = "x-necsora-read-only"


@dataclass
class ToolOperation:
    name: str
    method: str
    path: str
    title: str
    description: str
    input_schema: dict[str, Any]
    path_params: list[str] = field(default_factory=list)
    query_params: list[str] = field(default_factory=list)
    has_body: bool = False
    read_only: bool = False

    @property
    def is_read_only(self) -> bool:
        return self.read_only or self.method == "GET"


def _resolve(node: Any, components: Mapping[str, Any], depth: int = 0) -> Any:
    """Inline local $refs so each tool schema is self-contained."""
    if depth > 25:
        return {}
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            target = components.get(ref.rsplit("/", 1)[-1], {})
            merged = {**_resolve(target, components, depth + 1)}
            merged.update({k: v for k, v in node.items() if k != "$ref"})
            return merged
        return {key: _resolve(value, components, depth + 1) for key, value in node.items()}
    if isinstance(node, list):
        return [_resolve(item, components, depth + 1) for item in node]
    return node


def operations_from_openapi(spec: Mapping[str, Any]) -> dict[str, ToolOperation]:
    components = spec.get("components", {}).get("schemas", {})
    operations: dict[str, ToolOperation] = {}
    for path, item in spec.get("paths", {}).items():
        if not VERSIONED_PATH.match(path):
            continue
        shared_params = item.get("parameters", [])
        for method in HTTP_METHODS:
            operation = item.get(method)
            if not operation or "operationId" not in operation:
                continue
            properties: dict[str, Any] = {}
            required: list[str] = []
            path_params: list[str] = []
            query_params: list[str] = []
            for param in [*shared_params, *operation.get("parameters", [])]:
                if param.get("in") not in ("path", "query"):
                    continue
                schema = _resolve(param.get("schema", {}), components)
                if param.get("description"):
                    schema = {**schema, "description": param["description"]}
                properties[param["name"]] = schema
                if param.get("required") or param["in"] == "path":
                    required.append(param["name"])
                (path_params if param["in"] == "path" else query_params).append(param["name"])
            body = operation.get("requestBody", {})
            body_schema = body.get("content", {}).get("application/json", {}).get("schema")
            if body_schema is not None:
                properties["body"] = _resolve(body_schema, components)
                if body.get("required"):
                    required.append("body")

            title = operation.get("summary") or operation["operationId"]
            description = "\n\n".join(
                part
                for part in (title, operation.get("description"), f"HTTP {method.upper()} {path}")
                if part
            )
            operations[operation["operationId"]] = ToolOperation(
                name=operation["operationId"],
                method=method.upper(),
                path=path,
                title=title,
                description=description,
                input_schema={
                    "type": "object",
                    "properties": properties,
                    "required": required,
                    "additionalProperties": False,
                },
                path_params=path_params,
                query_params=query_params,
                has_body=body_schema is not None,
                read_only=bool(operation.get(READ_ONLY_EXTENSION, False)),
            )
    return operations


class _AuthenticatedEndpoint:
    """Rejects MCP requests without a valid token (when auth is enabled)."""

    def __init__(self, app: FastAPI) -> None:
        self.app = app
        self.inner = None  # set while the MCP server is running

    async def _reject(self, send: Send, detail: str) -> None:
        body = json.dumps(
            {
                "type": PROBLEM_BASE_URL + "unauthorized",
                "title": "Authentication required",
                "status": 401,
                "detail": detail,
            }
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", PROBLEM_MEDIA_TYPE.encode()),
                    (b"www-authenticate", b"Bearer"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        verifier = self.app.state.token_verifier
        if verifier is not None:
            header = Headers(scope=scope).get("authorization", "")
            scheme, _, token = header.partition(" ")
            if scheme.lower() != "bearer" or not token:
                await self._reject(send, "Missing bearer token")
                return
            try:
                await run_in_threadpool(verifier.verify, token)
            except Problem as problem:
                await self._reject(send, problem.detail or problem.title)
                return
        if self.inner is None:
            raise RuntimeError("MCP server is not running (app lifespan not started)")
        await self.inner(scope, receive, send)


class McpServer:
    """Restartable wrapper: a fresh session manager for every app lifespan."""

    def __init__(self, server, endpoint: _AuthenticatedEndpoint) -> None:
        self.server = server
        self.endpoint = endpoint

    @asynccontextmanager
    async def run(self) -> AsyncIterator[None]:
        from mcp.server.streamable_http_manager import (
            StreamableHTTPASGIApp,
            StreamableHTTPSessionManager,
        )

        manager = StreamableHTTPSessionManager(app=self.server, stateless=True, json_response=True)
        async with manager.run():
            self.endpoint.inner = StreamableHTTPASGIApp(manager)
            try:
                yield
            finally:
                self.endpoint.inner = None


def mount_mcp(
    app: FastAPI,
    *,
    name: str,
    version: str,
    instructions: str | None = None,
    path: str = "/mcp",
) -> McpServer:
    """Expose the app's versioned operations as MCP tools at ``path`` (Streamable HTTP).

    Returns an ``McpServer`` whose ``run()`` context must be active while serving
    (``create_app(mcp=True)`` enters it in the app lifespan)."""
    from mcp import types
    from mcp.server.lowlevel import Server

    cache: dict[str, dict[str, ToolOperation]] = {}

    def operations() -> dict[str, ToolOperation]:
        if "ops" not in cache:
            cache["ops"] = operations_from_openapi(app.openapi())
        return cache["ops"]

    async def list_tools(ctx, params) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=op.name,
                    title=op.title,
                    description=op.description,
                    input_schema=op.input_schema,
                    annotations=types.ToolAnnotations(
                        title=op.title,
                        read_only_hint=op.is_read_only,
                        destructive_hint=op.method == "DELETE",
                        idempotent_hint=op.is_read_only or op.method in ("PUT", "DELETE"),
                        open_world_hint=False,
                    ),
                )
                for op in operations().values()
            ]
        )

    def error(text: str) -> types.CallToolResult:
        return types.CallToolResult(content=[types.TextContent(text=text)], is_error=True)

    async def call_tool(ctx, params) -> types.CallToolResult:
        op = operations().get(params.name)
        if op is None:
            return error(f"Unknown tool '{params.name}'")
        arguments = dict(params.arguments or {})

        url = op.path
        for name_ in op.path_params:
            if name_ not in arguments:
                return error(f"Missing required argument '{name_}'")
            url = url.replace("{" + name_ + "}", quote(str(arguments[name_]), safe=""))
        query = {k: arguments[k] for k in op.query_params if arguments.get(k) is not None}

        headers: dict[str, str] = {}
        request = getattr(ctx, "request", None)
        if request is not None:
            for header in FORWARDED_HEADERS:
                if value := request.headers.get(header):
                    headers[header] = value

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://component") as client:
            response = await client.request(
                op.method,
                url,
                params=query,
                json=arguments.get("body") if op.has_body else None,
                headers=headers,
            )

        text = response.text or f"HTTP {response.status_code}"
        structured = None
        if response.headers.get("content-type", "").split(";")[0].endswith("json"):
            parsed = response.json()
            structured = parsed if isinstance(parsed, dict) else {"result": parsed}
        return types.CallToolResult(
            content=[types.TextContent(text=text)],
            structured_content=structured,
            is_error=response.status_code >= 400,
        )

    server = Server(
        name,
        version=version,
        instructions=instructions,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )
    endpoint = _AuthenticatedEndpoint(app)
    app.router.routes.append(Route(path, endpoint=endpoint, methods=["GET", "POST", "DELETE"]))
    return McpServer(server, endpoint)
