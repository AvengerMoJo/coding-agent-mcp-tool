"""OpenCode v2 HTTP backend (`opencode serve`, REST under /api).

v2 replaced the v1 API: sessions live at /api/session, a prompt is queued and returns the user
message immediately (the turn runs in the background), and results are read back from the message
list. This class adapts that to the blocking `send_message` contract the executors use.

Failure policy: a turn that ends in error (provider rejected the request, no model, ...) raises
OpenCodeV2Error with the server's message. Nothing here invents an answer.
"""

from __future__ import annotations

from typing import Any

import httpx

from coding_agent_mcp.backends.base import AgentBackend
from coding_agent_mcp.config.models import ServerEntry

MESSAGE_TIMEOUT = 1800.0
DEFAULT_TIMEOUT = 30.0
_PERMISSION_DECISIONS = ("once", "always", "reject")


class OpenCodeV2Error(Exception):
    """Error from an OpenCode v2 server, with which server and action failed."""


class OpenCodeV2Backend(AgentBackend):
    """Wraps an OpenCode v2 server."""

    backend_type = "opencode_v2"

    def __init__(self, server_id: str, base_url: str, password: str | None) -> None:
        self._server_id = server_id
        self._base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            auth=httpx.BasicAuth("opencode", password or ""),
            timeout=DEFAULT_TIMEOUT,
        )

    @classmethod
    def from_config(cls, entry: ServerEntry) -> OpenCodeV2Backend:
        return cls(server_id=entry.id, base_url=entry.url, password=entry.password)

    def _error(self, action: str, cause: Exception) -> OpenCodeV2Error:
        if isinstance(cause, OpenCodeV2Error):
            return cause
        if isinstance(cause, httpx.ConnectError):
            return OpenCodeV2Error(
                f"OpenCode v2 backend '{self._server_id}' at {self._base_url} is not reachable "
                f"(action: {action}). Is the OpenCode server running?"
            )
        if isinstance(cause, httpx.HTTPStatusError):
            return OpenCodeV2Error(
                f"OpenCode v2 backend '{self._server_id}' returned HTTP {cause.response.status_code} "
                f"for {action}: {cause.response.text[:300]}"
            )
        return OpenCodeV2Error(f"OpenCode v2 backend '{self._server_id}' error during {action}: {cause!r}")

    async def _json(self, method: str, path: str, action: str, **kw: Any) -> Any:
        try:
            resp = await self._client.request(method, path, **kw)
            resp.raise_for_status()
            if not resp.content:
                return None
            body = resp.json()
        except Exception as e:
            raise self._error(action, e) from e
        return body["data"] if isinstance(body, dict) and "data" in body else body

    async def health(self) -> dict:
        await self._json("GET", "/api/session/active", "health")  # authenticated, so also proves the password
        return {"status": "ok", "backend_type": self.backend_type, "server_id": self._server_id, "url": self._base_url}

    async def create_session(self, **kwargs: Any) -> dict:
        return await self._json("POST", "/api/session", "create_session", json=kwargs or {})

    async def list_sessions(self) -> list[dict]:
        return await self._json("GET", "/api/session", "list_sessions")

    async def get_session(self, session_id: str) -> dict:
        return await self._json("GET", f"/api/session/{session_id}", f"get_session({session_id})")

    async def delete_session(self, session_id: str) -> dict:
        await self._json("DELETE", f"/api/session/{session_id}", f"delete_session({session_id})")
        return {"ok": True}

    async def _is_running(self, session_id: str) -> bool:
        active = await self._json("GET", "/api/session/active", "active")
        if isinstance(active, dict):
            return session_id in active
        if isinstance(active, list):
            return any(isinstance(a, dict) and a.get("sessionID", a.get("id")) == session_id for a in active)
        raise OpenCodeV2Error(f"unexpected /api/session/active shape from '{self._server_id}': {type(active).__name__}")

    async def send_message(self, session_id: str, content: str, **kwargs: Any) -> dict:
        """Run one turn to completion and return {"parts":[{"type":"text","text":...}]}.

        If the session is already running a turn (the executor cancels this call to answer a
        permission and then calls again), wait for that turn instead of queuing the prompt twice.
        """
        model = kwargs.pop("model", None)
        if kwargs:
            raise OpenCodeV2Error(f"send_message: unsupported options for OpenCode v2: {sorted(kwargs)}")
        action = f"send_message({session_id})"
        if not await self._is_running(session_id):
            if model:
                await self._json(
                    "POST", f"/api/session/{session_id}/model", action + " model",
                    json={"model": {"id": model["modelID"], "providerID": model["providerID"]}},
                )
            user = await self._json("POST", f"/api/session/{session_id}/prompt", action, json={"text": content})
            since = (user or {}).get("time", {}).get("created", 0)
        else:
            since = 0
        await self._json("POST", f"/api/experimental/session/{session_id}/wait", action + " wait", timeout=MESSAGE_TIMEOUT)
        return self._turn_result(await self.get_messages(session_id), since, action)

    def _turn_result(self, messages: list[dict], since: float, action: str) -> dict:
        ordered = sorted(messages, key=lambda m: m.get("time", {}).get("created", 0))
        idle = next((m for m in reversed(ordered) if m.get("type") == "idle"), None)
        assistants = [m for m in ordered if m.get("type") == "assistant" and m.get("time", {}).get("created", 0) >= since]
        if not assistants:
            raise OpenCodeV2Error(f"{action}: the turn produced no assistant message (idle={idle})")
        last = assistants[-1]
        if last.get("finish") == "error" or (idle or {}).get("outcome") == "failed":
            err = last.get("error") or {}
            raise OpenCodeV2Error(
                f"{action}: the turn failed on model {last.get('model')}: {err.get('type', 'error')}: {err.get('message', idle)}"
            )
        text = "".join(p.get("text", "") for m in assistants for p in m.get("content", []) if p.get("type") == "text")
        if not text.strip():
            raise OpenCodeV2Error(f"{action}: the turn finished ({last.get('finish')}) without any text answer")
        return {"parts": [{"type": "text", "text": text}]}

    async def get_messages(self, session_id: str) -> list[dict]:
        return await self._json("GET", f"/api/session/{session_id}/message", f"get_messages({session_id})", params={"limit": 200})

    async def list_permissions(self, session_id: str) -> list[dict]:
        """Pending permission requests, in the shape the executors read (requestID/title/patterns/directory)."""
        raw = await self._json("GET", f"/api/session/{session_id}/permission", f"list_permissions({session_id})")
        out = []
        for p in raw or []:
            resources = p.get("resources") or []
            meta = p.get("metadata") or {}
            out.append({
                **p,
                "requestID": p["id"],
                "title": p.get("action"),
                "permission": p.get("action"),
                "patterns": resources,
                "directory": meta.get("directory") or meta.get("path") or (resources[0] if resources else ""),
            })
        return out

    async def respond_to_permission(self, session_id: str, permission_id: str, response: str, directory: str = "") -> dict:
        if response not in _PERMISSION_DECISIONS:
            raise ValueError(f"Invalid permission response '{response}': must be once|always|reject")
        await self._json(
            "POST", f"/api/session/{session_id}/permission/{permission_id}/reply",
            f"respond_to_permission({permission_id})", json={"decision": response},
        )
        return {"ok": True}

    async def list_questions(self, session_id: str) -> list[dict]:
        forms = await self._json("GET", f"/api/session/{session_id}/form", f"list_questions({session_id})")
        return forms or []

    async def reply_to_question(self, question_id: str, answer: str) -> bool:
        raise NotImplementedError("OpenCode v2 questions are forms; the answer schema has not been verified, so replying is not implemented")

    async def reject_question(self, question_id: str) -> bool:
        raise NotImplementedError("OpenCode v2 question rejection is not implemented")

    async def subscribe_permissions(self, session_id: str):
        raise NotImplementedError("OpenCode v2 uses the /api/event stream; subscribe_permissions is not implemented")

    def close(self) -> None:
        try:
            self._client._transport.close()  # type: ignore[union-attr]
        except Exception:
            pass
