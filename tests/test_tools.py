"""Tests for MCP tools and backend registry."""

from __future__ import annotations

import json

import pytest

from coding_agent_mcp.backends import BackendRegistry
from coding_agent_mcp.config.models import ServerEntry
from coding_agent_mcp.server import (
    agent_health,
    agent_servers_list,
    agent_session_create,
    agent_session_delete,
    agent_session_get,
    agent_session_list,
    agent_session_message,
    agent_session_messages,
    registry,
)


@pytest.fixture
def two_servers() -> list[ServerEntry]:
    return [
        ServerEntry(
            id="server-a",
            backend_type="opencode",
            url="http://127.0.0.1:4100",
            password="pw-a",
            status="active",
        ),
        ServerEntry(
            id="server-b",
            backend_type="opencode",
            url="http://127.0.0.1:4101",
            password="pw-b",
            status="active",
        ),
    ]


# --- Registry tests ---


def test_registry_reload(two_servers: list[ServerEntry]) -> None:
    reg = BackendRegistry()
    reg.reload(two_servers, default_server="server-b")
    assert len(reg.list_all()) == 2
    default = reg.get()
    assert default._server_id == "server-b"


def test_registry_get_specific(two_servers: list[ServerEntry]) -> None:
    reg = BackendRegistry()
    reg.reload(two_servers)
    b = reg.get("server-a")
    assert b._server_id == "server-a"


def test_registry_unknown_raises() -> None:
    reg = BackendRegistry()
    reg.reload([])
    with pytest.raises(ValueError, match="No backends"):
        reg.get()


def test_registry_skips_inactive() -> None:
    entry = ServerEntry(
        id="inactive",
        backend_type="opencode",
        url="http://localhost:4100",
        status="inactive",
    )
    reg = BackendRegistry()
    reg.reload([entry])
    assert len(reg.list_all()) == 0


def test_registry_skips_unknown_backend_type() -> None:
    entry = ServerEntry(
        id="unknown",
        backend_type="future_backend",
        url="http://localhost:4100",
        status="active",
    )
    reg = BackendRegistry()
    reg.reload([entry])
    assert len(reg.list_all()) == 0


# --- Tool error tests (no backend registered) ---


@pytest.mark.asyncio
async def test_tool_error_no_backends() -> None:
    registry.reload([])
    result = json.loads(await agent_health())
    assert "error" in result


@pytest.mark.asyncio
async def test_servers_list_empty() -> None:
    registry.reload([])
    result = json.loads(await agent_servers_list())
    assert result == []
