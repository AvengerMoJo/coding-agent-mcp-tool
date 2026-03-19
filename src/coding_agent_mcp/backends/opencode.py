"""OpenCode HTTP backend."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from coding_agent_mcp.backends.base import AgentBackend
from coding_agent_mcp.config.models import ServerEntry

logger = logging.getLogger(__name__)

# OpenCode can be slow for complex tasks
MESSAGE_TIMEOUT = 300.0
DEFAULT_TIMEOUT = 30.0


class OpenCodeBackendError(Exception):
    """Error from OpenCode backend with context about which server failed."""


class OpenCodeBackend(AgentBackend):
    """Wraps an OpenCode HTTP server."""

    backend_type = "opencode"

    def __init__(self, server_id: str, base_url: str, password: str | None) -> None:
        self._server_id = server_id
        self._base_url = base_url.rstrip("/")
        auth = httpx.BasicAuth("opencode", password or "")
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            auth=auth,
            timeout=DEFAULT_TIMEOUT,
        )

    @classmethod
    def from_config(cls, entry: ServerEntry) -> OpenCodeBackend:
        return cls(
            server_id=entry.id,
            base_url=entry.url,
            password=entry.password,
        )

    def _connection_error(self, action: str, cause: Exception) -> OpenCodeBackendError:
        """Wrap connection errors with helpful context."""
        if isinstance(cause, httpx.ConnectError):
            return OpenCodeBackendError(
                f"OpenCode backend '{self._server_id}' at {self._base_url} is not reachable "
                f"(action: {action}). Is the OpenCode server running? "
                f"Start the project first via MoJoAssistant opencode_project_start."
            )
        if isinstance(cause, httpx.HTTPStatusError):
            return OpenCodeBackendError(
                f"OpenCode backend '{self._server_id}' returned HTTP {cause.response.status_code} "
                f"for {action}: {cause.response.text[:200]}"
            )
        return OpenCodeBackendError(
            f"OpenCode backend '{self._server_id}' error during {action}: {cause}"
        )

    async def health(self) -> dict:
        try:
            resp = await self._client.get("/")
            resp.raise_for_status()
            return {
                "status": "ok",
                "backend_type": "opencode",
                "server_id": self._server_id,
                "url": self._base_url,
            }
        except Exception as e:
            raise self._connection_error("health", e) from e

    async def create_session(self, **kwargs: Any) -> dict:
        try:
            resp = await self._client.post("/session", json=kwargs or None)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            raise self._connection_error("create_session", e) from e

    async def list_sessions(self) -> list[dict]:
        try:
            resp = await self._client.get("/session")
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            raise self._connection_error("list_sessions", e) from e

    async def get_session(self, session_id: str) -> dict:
        try:
            resp = await self._client.get(f"/session/{session_id}")
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            raise self._connection_error(f"get_session({session_id})", e) from e

    async def delete_session(self, session_id: str) -> dict:
        try:
            resp = await self._client.delete(f"/session/{session_id}")
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            raise self._connection_error(f"delete_session({session_id})", e) from e

    async def send_message(self, session_id: str, content: str, **kwargs: Any) -> dict:
        try:
            payload: dict[str, Any] = {
                "parts": [{"type": "text", "text": content}],
                **kwargs,
            }
            resp = await self._client.post(
                f"/session/{session_id}/message",
                json=payload,
                timeout=MESSAGE_TIMEOUT,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            raise self._connection_error(f"send_message({session_id})", e) from e

    async def get_messages(self, session_id: str) -> list[dict]:
        try:
            resp = await self._client.get(f"/session/{session_id}/message")
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            raise self._connection_error(f"get_messages({session_id})", e) from e

    def close(self) -> None:
        # httpx.AsyncClient.aclose() is async; do best-effort sync close
        try:
            self._client._transport.close()  # type: ignore[union-attr]
        except Exception:
            pass
