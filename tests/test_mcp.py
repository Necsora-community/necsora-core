"""MCP tools generated from OpenAPI, exercised with the official MCP client over HTTP."""

import asyncio
import socket
import threading
import time
from typing import Annotated

import pytest
import uvicorn
from fastapi import Depends, Response
from pydantic import BaseModel

from necsora_core import ComponentSettings, NotFound, Principal, create_app, require_scopes
from necsora_core.mcp_tools import operations_from_openapi
from necsora_core.testing import LocalIssuer

pytest.importorskip("mcp")
import httpx2  # noqa: E402  (installed with mcp)
from mcp import Client  # noqa: E402
from mcp.client.streamable_http import streamable_http_client  # noqa: E402

CanRead = Annotated[Principal, Depends(require_scopes("notes:read", customer=True))]
CanWrite = Annotated[Principal, Depends(require_scopes("notes:write", customer=True))]


class NoteIn(BaseModel):
    text: str


def build_app(issuer: LocalIssuer):
    settings = ComponentSettings(
        auth_mode="oidc", oidc_issuer_url=issuer.issuer, oidc_audience="notes", _env_file=None
    )
    app = create_app(name="notes", version="0.2.0", settings=settings, mcp=True)
    issuer.install(app)
    notes: dict[tuple[str, str], str] = {}

    @app.post("/v1/notes", status_code=201, operation_id="createNote", summary="Create a note")
    async def create_note(body: NoteIn, principal: CanWrite):
        note_id = str(len(notes) + 1)
        notes[(principal.customer_id, note_id)] = body.text
        return {"id": note_id, "text": body.text}

    @app.get("/v1/notes/{note_id}", operation_id="getNote", summary="Get a note")
    async def get_note(note_id: str, principal: CanRead, verbose: bool = False):
        if (principal.customer_id, note_id) not in notes:
            raise NotFound(f"Note {note_id} does not exist")
        return {"id": note_id, "text": notes[(principal.customer_id, note_id)], "verbose": verbose}

    @app.post(
        "/v1/notes/searches",
        operation_id="searchNotes",
        summary="Search notes",
        openapi_extra={"x-necsora-read-only": True},
    )
    async def search_notes(body: NoteIn, principal: CanRead):
        return {"items": [t for (tid, _), t in notes.items() if tid == principal.customer_id]}

    @app.delete(
        "/v1/notes/{note_id}", status_code=204, operation_id="deleteNote", summary="Delete a note"
    )
    async def delete_note(note_id: str, principal: CanWrite):
        notes.pop((principal.customer_id, note_id), None)
        return Response(status_code=204)

    return app


@pytest.fixture(scope="module")
def server():
    issuer = LocalIssuer(audience="notes")
    app = build_app(issuer)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    uv = uvicorn.Server(config)
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not uv.started and time.time() < deadline:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}", issuer, app
    uv.should_exit = True
    thread.join(5)


def run_with_client(url: str, headers: dict[str, str], scenario):
    async def main():
        async with (
            httpx2.AsyncClient(headers=headers) as http,
            Client(streamable_http_client(f"{url}/mcp", http_client=http)) as client,
        ):
            return await scenario(client)

    return asyncio.run(main())


def test_operations_from_openapi_builds_schemas(server):
    _, _, app = server
    ops = operations_from_openapi(app.openapi())
    assert set(ops) == {"createNote", "getNote", "deleteNote", "searchNotes"}
    get_note = ops["getNote"].input_schema
    assert get_note["required"] == ["note_id"]
    assert set(get_note["properties"]) == {"note_id", "verbose"}
    create = ops["createNote"].input_schema
    assert create["properties"]["body"]["properties"]["text"]["type"] == "string"
    assert "$ref" not in str(create)


def test_tools_are_listed_with_hints(server):
    url, issuer, _ = server
    headers = issuer.headers(scopes=["notes:read"])

    async def scenario(client):
        return {tool.name: tool for tool in (await client.list_tools()).tools}

    tools = run_with_client(url, headers, scenario)
    assert set(tools) == {"createNote", "getNote", "deleteNote", "searchNotes"}
    assert tools["getNote"].annotations.read_only_hint is True
    assert tools["searchNotes"].annotations.read_only_hint is True  # POST marked read-only
    assert tools["createNote"].annotations.read_only_hint is False
    assert tools["deleteNote"].annotations.destructive_hint is True
    assert "HTTP GET /v1/notes/{note_id}" in tools["getNote"].description


def test_tool_calls_go_through_the_real_api(server):
    url, issuer, _ = server
    headers = issuer.headers("agent-1", scopes=["notes:read", "notes:write"], customer="t1")

    async def scenario(client):
        created = await client.call_tool("createNote", {"body": {"text": "hello"}})
        note_id = created.structured_content["id"]
        fetched = await client.call_tool("getNote", {"note_id": note_id, "verbose": True})
        missing = await client.call_tool("getNote", {"note_id": "999"})
        deleted = await client.call_tool("deleteNote", {"note_id": note_id})
        return created, fetched, missing, deleted

    created, fetched, missing, deleted = run_with_client(url, headers, scenario)
    assert created.is_error is False
    assert fetched.structured_content == {"id": "1", "text": "hello", "verbose": True}
    assert missing.is_error is True
    assert missing.structured_content["type"] == "https://necsora.com/problems/not-found"
    assert deleted.is_error is False


def test_scopes_and_tenants_apply_to_agents(server):
    url, issuer, _ = server
    writer = issuer.headers("agent-1", scopes=["notes:read", "notes:write"], customer="t-a")
    reader_other_tenant = issuer.headers("agent-2", scopes=["notes:read"], customer="t-b")

    async def create(client):
        return (
            await client.call_tool("createNote", {"body": {"text": "secret"}})
        ).structured_content

    note = run_with_client(url, writer, create)

    async def read_and_write(client):
        read = await client.call_tool("getNote", {"note_id": note["id"]})
        write = await client.call_tool("createNote", {"body": {"text": "x"}})
        return read, write

    read, write = run_with_client(url, reader_other_tenant, read_and_write)
    assert read.is_error and read.structured_content["status"] == 404
    assert write.is_error and write.structured_content["status"] == 403


def test_mcp_endpoint_requires_a_token(server):
    url, _, _ = server
    response = httpx2.post(
        f"{url}/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        headers={"Accept": "application/json, text/event-stream"},
    )
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_mcp_route_is_not_in_openapi(server):
    _, _, app = server
    assert "/mcp" not in app.openapi()["paths"]


def test_mcp_survives_repeated_lifespans():
    from fastapi.testclient import TestClient

    issuer = LocalIssuer(audience="notes")
    app = build_app(issuer)
    for _ in range(2):
        with TestClient(app) as client:
            response = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers={"Accept": "application/json, text/event-stream"},
            )
            assert response.status_code == 401  # reached the endpoint, auth still enforced
