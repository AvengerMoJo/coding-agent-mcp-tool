"""
Claude Code CLI backend.

Wraps the `claude -p` (non-interactive print mode) subprocess to implement
the AgentBackend interface.

Protocol:  stdio
Session model:  stateful_volatile (session lives with the subprocess; can
                resume via `--resume <session_id>` across separate invocations)
Permission model: bypassPermissions (--dangerously-skip-permissions default)

Session lifecycle:
  create_session() → generates an internal UUID, records working_dir mapping
  send_message()   → runs `claude -p "<content>"`, stores returned claude
                     session_id for `--resume` on subsequent calls
  get_messages()   → returns in-memory message log
  delete_session() → removes in-memory state (no server-side cleanup needed)
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import uuid
from typing import Any

from coding_agent_mcp.backends.base import AgentBackend
from coding_agent_mcp.config.models import ServerEntry

logger = logging.getLogger(__name__)

# Timeout for a single claude -p invocation (seconds)
DEFAULT_SEND_TIMEOUT = 300.0


class ClaudeCodeBackend(AgentBackend):
    """Wraps the Claude Code CLI (`claude -p`) as a coding agent backend."""

    backend_type = "claude_code"

    def __init__(
        self,
        server_id: str,
        working_dir: str,
        model: str = "",
        claude_bin: str = "",
    ) -> None:
        self._server_id = server_id
        self._working_dir = os.path.expanduser(working_dir) if working_dir else ""
        self._model = model or "claude-sonnet-4-6"
        self._claude_bin = claude_bin or os.getenv("CLAUDE_BIN") or shutil.which("claude") or ""

        # In-memory session state: { our_session_id → session_dict }
        self._sessions: dict[str, dict] = {}

    @classmethod
    def from_config(cls, entry: ServerEntry) -> ClaudeCodeBackend:
        return cls(
            server_id=entry.id,
            working_dir=entry.working_dir,
            model=entry.model,
        )

    # ------------------------------------------------------------------ #
    #  Health                                                              #
    # ------------------------------------------------------------------ #

    async def health(self) -> dict:
        if not self._claude_bin:
            raise RuntimeError(
                f"Claude Code backend '{self._server_id}': 'claude' binary not found. "
                "Install Claude Code CLI or set CLAUDE_BIN."
            )
        if self._working_dir and not os.path.isdir(self._working_dir):
            raise RuntimeError(
                f"Claude Code backend '{self._server_id}': "
                f"working_dir does not exist: {self._working_dir}"
            )
        return {
            "status": "ok",
            "backend_type": "claude_code",
            "server_id": self._server_id,
            "claude_bin": self._claude_bin,
            "working_dir": self._working_dir,
            "model": self._model,
        }

    # ------------------------------------------------------------------ #
    #  Session management (in-memory)                                     #
    # ------------------------------------------------------------------ #

    async def create_session(self, **kwargs: Any) -> dict:
        """Create a new logical session. No subprocess is started yet."""
        session_id = str(uuid.uuid4())
        working_dir = kwargs.get("working_dir") or self._working_dir
        self._sessions[session_id] = {
            "id": session_id,
            "working_dir": working_dir,
            "claude_session_id": None,   # set on first send_message
            "messages": [],
            "status": "active",
        }
        logger.info(
            "ClaudeCodeBackend '%s': created session %s (working_dir=%s)",
            self._server_id, session_id, working_dir,
        )
        return {"id": session_id, "working_dir": working_dir}

    async def list_sessions(self) -> list[dict]:
        return [
            {"id": sid, "working_dir": s["working_dir"], "status": s["status"]}
            for sid, s in self._sessions.items()
        ]

    async def get_session(self, session_id: str) -> dict:
        session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"Session not found: {session_id}")
        return {
            "id": session["id"],
            "working_dir": session["working_dir"],
            "claude_session_id": session["claude_session_id"],
            "status": session["status"],
        }

    async def delete_session(self, session_id: str) -> dict:
        self._sessions.pop(session_id, None)
        return {"ok": True}

    # ------------------------------------------------------------------ #
    #  Messaging                                                           #
    # ------------------------------------------------------------------ #

    async def send_message(self, session_id: str, content: str, **kwargs: Any) -> dict:
        """
        Run `claude -p <content>` in the session's working_dir.

        On subsequent calls for the same session, passes `--resume <claude_session_id>`
        so Claude Code continues from the same conversation context.

        Returns an OpenCode-compatible dict:
            {"parts": [{"type": "text", "text": "<assistant response>"}]}
        """
        session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"Session not found: {session_id}")

        if not self._claude_bin:
            raise RuntimeError("claude binary not found")

        working_dir = session["working_dir"] or None
        if working_dir and not os.path.isdir(working_dir):
            raise RuntimeError(f"working_dir does not exist: {working_dir}")

        timeout = float(kwargs.get("timeout", DEFAULT_SEND_TIMEOUT))

        cmd = [
            self._claude_bin,
            "-p", content,
            "--output-format", "json",
            "--dangerously-skip-permissions",
            "--model", self._model,
        ]

        # Resume prior session if we have a claude session ID
        prior_claude_session = session.get("claude_session_id")
        if prior_claude_session:
            cmd.extend(["--resume", prior_claude_session])

        logger.debug(
            "ClaudeCodeBackend '%s': send_message session=%s resume=%s",
            self._server_id, session_id, prior_claude_session,
        )

        process = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=working_dir,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                process.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError:
            process.kill()
            await process.communicate()
            raise RuntimeError(
                f"claude -p timed out after {timeout}s "
                f"(session={session_id}, server={self._server_id})"
            )

        stdout_text = stdout_bytes.decode("utf-8", errors="replace").strip()
        stderr_text = stderr_bytes.decode("utf-8", errors="replace").strip()

        # Parse the single JSON result object
        try:
            data = json.loads(stdout_text)
        except (json.JSONDecodeError, ValueError):
            # Not JSON — treat raw stdout as the result
            if process.returncode != 0:
                raise RuntimeError(
                    f"claude exited with rc={process.returncode}: "
                    f"{stderr_text or stdout_text or 'unknown error'}"
                )
            data = {"result": stdout_text, "subtype": "success"}

        if data.get("is_error") or data.get("subtype") == "error":
            error_text = data.get("result") or stderr_text or "Claude Code returned an error"
            raise RuntimeError(f"Claude Code error (session={session_id}): {error_text}")

        result_text = data.get("result", "")
        new_claude_session_id = data.get("session_id")

        # Persist claude session_id for resume on next call
        if new_claude_session_id:
            session["claude_session_id"] = new_claude_session_id

        # Record in message log
        session["messages"].append({"role": "user", "content": content})
        session["messages"].append({"role": "assistant", "content": result_text})

        # Return in OpenCode-compatible format so CodingAgentExecutor can parse it
        return {
            "parts": [{"type": "text", "text": result_text}],
            "claude_session_id": new_claude_session_id,
            "cost_usd": data.get("total_cost_usd"),
            "usage": data.get("usage", {}),
        }

    async def get_messages(self, session_id: str) -> list[dict]:
        session = self._sessions.get(session_id)
        if session is None:
            raise ValueError(f"Session not found: {session_id}")
        return list(session["messages"])

    # ------------------------------------------------------------------ #
    #  Permissions — inline_sync model, no queue                          #
    # ------------------------------------------------------------------ #

    async def list_permissions(self, session_id: str) -> list[dict]:
        """Claude Code uses inline permissions (--dangerously-skip-permissions).
        No permission queue exists — always returns empty list."""
        return []

    async def respond_to_permission(
        self, session_id: str, permission_id: str, response: str, **kwargs: Any
    ) -> dict:
        """Not applicable for Claude Code (no async permission queue)."""
        return {"ok": True, "note": "Claude Code has no async permission queue"}

    def close(self) -> None:
        self._sessions.clear()
