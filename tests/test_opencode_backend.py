"""Tests for OpenCode backend using respx to mock HTTP calls."""

from __future__ import annotations

import pytest
import respx
from httpx import Response

from coding_agent_mcp.backends.opencode import OpenCodeBackend
from coding_agent_mcp.config.models import ServerEntry


@pytest.fixture
def backend() -> OpenCodeBackend:
    return OpenCodeBackend(
        server_id="test-server",
        base_url="http://127.0.0.1:4100",
        password="test-pass",
    )


@pytest.fixture
def entry() -> ServerEntry:
    return ServerEntry(
        id="test-server",
        backend_type="opencode",
        url="http://127.0.0.1:4100",
        password="test-pass",
    )


def test_from_config(entry: ServerEntry) -> None:
    b = OpenCodeBackend.from_config(entry)
    assert b.backend_type == "opencode"
    assert b._server_id == "test-server"


@respx.mock
@pytest.mark.asyncio
async def test_health(backend: OpenCodeBackend) -> None:
    respx.get("http://127.0.0.1:4100/").mock(
        return_value=Response(200, text="ok")
    )
    result = await backend.health()
    assert result["status"] == "ok"
    assert result["server_id"] == "test-server"


@respx.mock
@pytest.mark.asyncio
async def test_create_session(backend: OpenCodeBackend) -> None:
    respx.post("http://127.0.0.1:4100/api/session").mock(
        return_value=Response(200, json={"id": "sess-1"})
    )
    result = await backend.create_session()
    assert result["id"] == "sess-1"


@respx.mock
@pytest.mark.asyncio
async def test_list_sessions(backend: OpenCodeBackend) -> None:
    respx.get("http://127.0.0.1:4100/api/session").mock(
        return_value=Response(200, json=[{"id": "sess-1"}])
    )
    result = await backend.list_sessions()
    assert len(result) == 1


@respx.mock
@pytest.mark.asyncio
async def test_get_session(backend: OpenCodeBackend) -> None:
    respx.get("http://127.0.0.1:4100/api/session/sess-1").mock(
        return_value=Response(200, json={"id": "sess-1", "status": "active"})
    )
    result = await backend.get_session("sess-1")
    assert result["id"] == "sess-1"


@respx.mock
@pytest.mark.asyncio
async def test_delete_session(backend: OpenCodeBackend) -> None:
    respx.delete("http://127.0.0.1:4100/api/session/sess-1").mock(
        return_value=Response(200, json={"deleted": True})
    )
    result = await backend.delete_session("sess-1")
    assert result["deleted"] is True


@respx.mock
@pytest.mark.asyncio
async def test_send_message(backend: OpenCodeBackend) -> None:
    respx.post("http://127.0.0.1:4100/api/session/sess-1/message").mock(
        return_value=Response(200, json={"content": "Hello back"})
    )
    result = await backend.send_message("sess-1", "Hello")
    assert result["content"] == "Hello back"


@respx.mock
@pytest.mark.asyncio
async def test_get_messages(backend: OpenCodeBackend) -> None:
    respx.get("http://127.0.0.1:4100/api/session/sess-1/messages").mock(
        return_value=Response(200, json=[{"role": "user", "content": "Hi"}])
    )
    result = await backend.get_messages("sess-1")
    assert len(result) == 1
    assert result[0]["role"] == "user"
