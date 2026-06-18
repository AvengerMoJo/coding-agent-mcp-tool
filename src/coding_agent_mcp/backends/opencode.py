"""OpenCode HTTP backend."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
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

    async def list_permissions(self, session_id: str) -> list[dict]:
        """Return all pending permission requests for a session.

        Correct endpoint: GET /permission (global list, filtered by sessionID).
        """
        try:
            resp = await self._client.get("/permission")
            resp.raise_for_status()
            if not resp.content or not resp.content.strip():
                return []
            try:
                all_perms = resp.json()
            except Exception:
                return []
            if not isinstance(all_perms, list):
                return []
            return [p for p in all_perms if p.get("sessionID") == session_id]
        except Exception as e:
            raise self._connection_error(f"list_permissions({session_id})", e) from e

    async def respond_to_permission(
        self, session_id: str, permission_id: str, response: str, directory: str = ""
    ) -> dict:
        """Respond to a pending permission request.

        Correct endpoint: POST /permission/{id}/reply
        Payload: {"requestID": "...", "directory": "...", "reply": "once|always|reject"}

        response: "once" | "always" | "reject"
        session_id is kept for API compatibility but is not used in the request path.
        """
        if response not in ("once", "always", "reject"):
            raise ValueError(f"Invalid permission response '{response}': must be once|always|reject")
        try:
            resp = await self._client.post(
                f"/permission/{permission_id}/reply",
                json={"requestID": permission_id, "directory": directory, "reply": response},
            )
            resp.raise_for_status()
            if not resp.content or not resp.content.strip():
                return {"ok": True}
            try:
                return resp.json()
            except Exception:
                return {"ok": True}
        except Exception as e:
            raise self._connection_error(
                f"respond_to_permission({permission_id})", e
            ) from e

    async def list_questions(self, session_id: str) -> list[dict]:
        """Return pending Question.Request objects for this session (GET /question)."""
        try:
            resp = await self._client.get("/question")
            resp.raise_for_status()
            if not resp.content or not resp.content.strip():
                return []
            all_questions = resp.json()
            if not isinstance(all_questions, list):
                return []
            return [q for q in all_questions if q.get("sessionID") == session_id]
        except Exception as e:
            raise self._connection_error(f"list_questions({session_id})", e) from e

    async def reply_to_question(self, question_id: str, answer: str) -> bool:
        """Reply to a pending question (POST /question/{id}/reply).

        answer: free-text string or one of the question's option labels.
        Returns True on success.
        """
        try:
            resp = await self._client.post(
                f"/question/{question_id}/reply",
                json={"answers": [[answer]]},
            )
            resp.raise_for_status()
            return True
        except Exception as e:
            raise self._connection_error(f"reply_to_question({question_id})", e) from e

    async def reject_question(self, question_id: str) -> bool:
        """Reject a pending question (POST /question/{id}/reject)."""
        try:
            resp = await self._client.post(f"/question/{question_id}/reject")
            resp.raise_for_status()
            return True
        except Exception as e:
            raise self._connection_error(f"reject_question({question_id})", e) from e

    async def subscribe_permissions(
        self, session_id: str
    ) -> AsyncIterator[dict]:
        """Stream permission and question events from the SSE /session/:id/event endpoint.

        Yields dicts for both 'permission.asked' and 'question.asked' events.
        The caller can distinguish by checking event.get("type"):
          - "permission.asked" → handle as file/bash permission gate
          - "question.asked"   → handle as free-form question HITL

        IMPORTANT: subscribe BEFORE calling send_message to avoid missing events.
        The stream runs until the connection is closed or an error occurs.
        """
        _HITL_EVENTS = {"permission.asked", "question.asked"}
        try:
            async with self._client.stream(
                "GET", f"/session/{session_id}/event", timeout=None
            ) as resp:
                resp.raise_for_status()
                async for line in resp.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw:
                        continue
                    try:
                        event = json.loads(raw)
                    except json.JSONDecodeError:
                        logger.warning(
                            "OpenCode SSE: could not parse event line: %r", raw
                        )
                        continue
                    if event.get("type") in _HITL_EVENTS:
                        yield event
        except Exception as e:
            raise self._connection_error(f"subscribe_permissions({session_id})", e) from e

    def close(self) -> None:
        # httpx.AsyncClient.aclose() is async; do best-effort sync close
        try:
            self._client._transport.close()  # type: ignore[union-attr]
        except Exception:
            pass
