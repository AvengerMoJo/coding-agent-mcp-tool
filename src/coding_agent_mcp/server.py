"""FastMCP server with tool registration."""

from __future__ import annotations

import json
import logging
from typing import Any

import os

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from coding_agent_mcp.backends import BackendRegistry

logger = logging.getLogger(__name__)

registry = BackendRegistry()


def _build_transport_security() -> TransportSecuritySettings:
    """Build transport security from ALLOWED_HOSTS env var."""
    raw = os.getenv("ALLOWED_HOSTS", "")
    hosts = [h.strip() for h in raw.split(",") if h.strip()] if raw else []
    if hosts:
        return TransportSecuritySettings(allowed_hosts=hosts)
    # Disable DNS rebinding protection if no hosts configured
    return TransportSecuritySettings(enable_dns_rebinding_protection=False)


mcp = FastMCP("coding-agent-mcp", transport_security=_build_transport_security())


def _ok(data: Any) -> str:
    return json.dumps(data, default=str)


def _err(msg: str) -> str:
    return json.dumps({"error": msg})


def _log_call(tool_name: str, **kwargs: Any) -> None:
    """Log tool invocation at DEBUG level."""
    args = ", ".join(f"{k}={v!r}" for k, v in kwargs.items() if v is not None)
    logger.debug("TOOL CALL: %s(%s)", tool_name, args)


def _log_result(tool_name: str, result: str) -> None:
    """Log tool result at DEBUG level (truncated for large responses)."""
    preview = result[:500] + "..." if len(result) > 500 else result
    logger.debug("TOOL RESULT: %s -> %s", tool_name, preview)


def _log_error(tool_name: str, error: Exception) -> None:
    """Log tool error."""
    logger.error("TOOL ERROR: %s -> %s: %s", tool_name, type(error).__name__, error)


# --- Tools ---


@mcp.tool()
async def agent_health(server_id: str | None = None) -> str:
    """Check health of a coding agent backend."""
    _log_call("agent_health", server_id=server_id)
    try:
        backend = registry.get(server_id)
        result = await backend.health()
        out = _ok(result)
        _log_result("agent_health", out)
        return out
    except Exception as e:
        _log_error("agent_health", e)
        return _err(str(e))


@mcp.tool()
async def agent_servers_list() -> str:
    """List all registered coding agent backends."""
    _log_call("agent_servers_list")
    try:
        out = _ok(registry.list_all())
        _log_result("agent_servers_list", out)
        return out
    except Exception as e:
        _log_error("agent_servers_list", e)
        return _err(str(e))


@mcp.tool()
async def agent_session_create(server_id: str | None = None) -> str:
    """Create a new coding session on a backend."""
    _log_call("agent_session_create", server_id=server_id)
    try:
        backend = registry.get(server_id)
        result = await backend.create_session()
        out = _ok(result)
        _log_result("agent_session_create", out)
        return out
    except Exception as e:
        _log_error("agent_session_create", e)
        return _err(str(e))


@mcp.tool()
async def agent_session_list(server_id: str | None = None) -> str:
    """List all sessions on a backend."""
    _log_call("agent_session_list", server_id=server_id)
    try:
        backend = registry.get(server_id)
        result = await backend.list_sessions()
        out = _ok(result)
        _log_result("agent_session_list", out)
        return out
    except Exception as e:
        _log_error("agent_session_list", e)
        return _err(str(e))


@mcp.tool()
async def agent_session_get(session_id: str, server_id: str | None = None) -> str:
    """Get details of a specific session."""
    _log_call("agent_session_get", session_id=session_id, server_id=server_id)
    try:
        backend = registry.get(server_id)
        result = await backend.get_session(session_id)
        out = _ok(result)
        _log_result("agent_session_get", out)
        return out
    except Exception as e:
        _log_error("agent_session_get", e)
        return _err(str(e))


@mcp.tool()
async def agent_session_delete(session_id: str, server_id: str | None = None) -> str:
    """Delete a session."""
    _log_call("agent_session_delete", session_id=session_id, server_id=server_id)
    try:
        backend = registry.get(server_id)
        result = await backend.delete_session(session_id)
        out = _ok(result)
        _log_result("agent_session_delete", out)
        return out
    except Exception as e:
        _log_error("agent_session_delete", e)
        return _err(str(e))


@mcp.tool()
async def agent_session_message(
    session_id: str, content: str, server_id: str | None = None
) -> str:
    """Send a message to a session and get the response."""
    _log_call("agent_session_message", session_id=session_id, content=content[:100], server_id=server_id)
    try:
        backend = registry.get(server_id)
        result = await backend.send_message(session_id, content)
        out = _ok(result)
        _log_result("agent_session_message", out)
        return out
    except Exception as e:
        _log_error("agent_session_message", e)
        return _err(str(e))


@mcp.tool()
async def agent_session_messages(
    session_id: str, server_id: str | None = None
) -> str:
    """Get all messages in a session."""
    _log_call("agent_session_messages", session_id=session_id, server_id=server_id)
    try:
        backend = registry.get(server_id)
        result = await backend.get_messages(session_id)
        out = _ok(result)
        _log_result("agent_session_messages", out)
        return out
    except Exception as e:
        _log_error("agent_session_messages", e)
        return _err(str(e))
