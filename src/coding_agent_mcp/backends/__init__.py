"""Backend registry and discovery."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from coding_agent_mcp.backends.base import AgentBackend
from coding_agent_mcp.backends.claude_code import ClaudeCodeBackend
from coding_agent_mcp.backends.opencode import OpenCodeBackend
from coding_agent_mcp.backends.opencode_v2 import OpenCodeV2Backend
from coding_agent_mcp.session_store import SessionStore

if TYPE_CHECKING:
    from coding_agent_mcp.config.models import ServerEntry

logger = logging.getLogger(__name__)

BACKEND_CLASSES: dict[str, type[AgentBackend]] = {
    "opencode": OpenCodeBackend,
    "opencode_v2": OpenCodeV2Backend,
    "claude_code": ClaudeCodeBackend,
}


class BackendRegistry:
    """Manages active backend instances, keyed by server ID.

    Also owns session and permission state via SessionStore — MoJo never
    stores session IDs or permission handles in TaskConfig.
    """

    def __init__(self) -> None:
        self._backends: dict[str, AgentBackend] = {}
        self._default_id: str | None = None
        self._sessions = SessionStore()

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

    # ------------------------------------------------------------------ #
    #  Session management (owned here, not in MoJo TaskConfig)            #
    # ------------------------------------------------------------------ #

    async def get_or_create_session(
        self, role_id: str, server_id: str
    ) -> str:
        """Return an existing session for this role+server, or create a new one.

        The session persists across MoJo tasks — a role always resumes
        the same coding agent session for the same project.
        """
        existing = self._sessions.get_session_id(role_id, server_id)
        if existing:
            self._sessions.touch(role_id, server_id)
            logger.info("Resuming session %s for %s::%s", existing, role_id, server_id)
            return existing

        backend = self.get(server_id)
        session_data = await backend.create_session()
        session_id = session_data.get("id") or session_data.get("sessionID")
        if not session_id:
            raise ValueError(
                f"Backend {server_id} create_session returned no ID: {session_data}"
            )
        self._sessions.put_session(
            role_id, server_id, session_id, backend_type=backend.backend_type
        )
        logger.info("Created session %s for %s::%s", session_id, role_id, server_id)
        return session_id

    def get_pending_permission(self, role_id: str, server_id: str) -> dict | None:
        """Return the stored pending permission for this role+server, if any."""
        return self._sessions.get_pending_permission(role_id, server_id)

    def set_pending_permission(
        self, role_id: str, server_id: str, perm: dict
    ) -> None:
        """Store a pending permission that requires user approval."""
        self._sessions.set_pending_permission(role_id, server_id, perm)

    def pop_pending_permission(self, role_id: str, server_id: str) -> dict | None:
        """Consume and return the pending permission (clears it from the store)."""
        return self._sessions.pop_pending_permission(role_id, server_id)

    def forget_session(self, role_id: str, server_id: str) -> None:
        """Remove a stored session (e.g. after a backend restart)."""
        self._sessions.delete(role_id, server_id)

    def list_sessions(self) -> list[dict]:
        """List all known role::server sessions."""
        return self._sessions.list_all()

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
    "SessionStore",
]
