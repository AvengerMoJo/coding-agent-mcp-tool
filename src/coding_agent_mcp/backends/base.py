"""Abstract base class for coding agent backends."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from coding_agent_mcp.config.models import ServerEntry


class AgentBackend(ABC):
    """Base class all backends must implement."""

    backend_type: str  # "opencode", "claude_code", etc.

    @classmethod
    @abstractmethod
    def from_config(cls, entry: ServerEntry) -> AgentBackend:
        """Construct a backend instance from a server config entry."""

    @abstractmethod
    async def health(self) -> dict:
        """Check backend health. Returns status dict."""

    @abstractmethod
    async def create_session(self, **kwargs: Any) -> dict:
        """Create a new coding session."""

    @abstractmethod
    async def list_sessions(self) -> list[dict]:
        """List all sessions."""

    @abstractmethod
    async def get_session(self, session_id: str) -> dict:
        """Get session details."""

    @abstractmethod
    async def delete_session(self, session_id: str) -> dict:
        """Delete a session."""

    @abstractmethod
    async def send_message(self, session_id: str, content: str, **kwargs: Any) -> dict:
        """Send a message to a session and return the response."""

    @abstractmethod
    async def get_messages(self, session_id: str) -> list[dict]:
        """Get all messages in a session."""

    def close(self) -> None:
        """Clean up resources. Override if needed."""
