"""Backend registry and discovery."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from coding_agent_mcp.backends.base import AgentBackend
from coding_agent_mcp.backends.claude_code import ClaudeCodeBackend
from coding_agent_mcp.backends.opencode import OpenCodeBackend

if TYPE_CHECKING:
    from coding_agent_mcp.config.models import ServerEntry

logger = logging.getLogger(__name__)

BACKEND_CLASSES: dict[str, type[AgentBackend]] = {
    "opencode": OpenCodeBackend,
    "claude_code": ClaudeCodeBackend,
}


class BackendRegistry:
    """Manages active backend instances, keyed by server ID."""

    def __init__(self) -> None:
        self._backends: dict[str, AgentBackend] = {}
        self._default_id: str | None = None

    def reload(
        self, servers: list[ServerEntry], default_server: str | None = None
    ) -> None:
        """Rebuild all backends from config. Called on startup and hot-reload."""
        # Close existing backends
        old = self._backends
        self._backends = {}
        self._default_id = None

        for entry in servers:
            if entry.status != "active":
                continue
            cls = BACKEND_CLASSES.get(entry.backend_type)
            if cls is None:
                logger.warning(
                    "Unknown backend_type %r for server %s — skipped",
                    entry.backend_type,
                    entry.id,
                )
                continue
            self._backends[entry.id] = cls.from_config(entry)
            logger.info("Registered backend %s (%s)", entry.id, entry.backend_type)

        if default_server and default_server in self._backends:
            self._default_id = default_server
        elif self._backends:
            self._default_id = next(iter(self._backends))

        # Close old clients that are no longer used
        for sid, backend in old.items():
            if sid not in self._backends:
                backend.close()

        logger.info(
            "Registry reloaded: %d backends, default=%s",
            len(self._backends),
            self._default_id,
        )

    def get(self, server_id: str | None = None) -> AgentBackend:
        """Get backend by ID, or the default."""
        sid = server_id or self._default_id
        if sid is None:
            raise ValueError("No backends registered")
        backend = self._backends.get(sid)
        if backend is None:
            raise ValueError(f"Backend not found: {sid}")
        return backend

    def list_all(self) -> list[dict]:
        """List all registered backends with metadata."""
        result = []
        for sid, backend in self._backends.items():
            info: dict = {
                "id": sid,
                "backend_type": backend.backend_type,
                "is_default": sid == self._default_id,
            }
            if hasattr(backend, "_base_url"):
                info["url"] = backend._base_url
            result.append(info)
        return result

    def close_all(self) -> None:
        """Close all backend clients."""
        for backend in self._backends.values():
            backend.close()
        self._backends.clear()
        self._default_id = None


__all__ = [
    "AgentBackend",
    "BackendRegistry",
    "BACKEND_CLASSES",
    "ClaudeCodeBackend",
    "OpenCodeBackend",
]
