"""Persistent session store for coding agent sessions.

Owned by the coding-agent layer, not MoJo. Keyed by role_id::server_id so a
role always resumes the same session for the same project across MoJo tasks.

Storage: $MEMORY_PATH/coding-agent-sessions.json
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_STORE_FILENAME = "coding-agent-sessions.json"


def _store_path() -> Path:
    base = os.getenv("MEMORY_PATH", str(Path.home() / ".memory"))
    return Path(base) / _STORE_FILENAME


def _session_key(role_id: str, server_id: str) -> str:
    return f"{role_id}::{server_id}"


class SessionStore:
    """File-backed session registry.

    Each entry:
        {
            "session_id":          str,
            "backend_type":        str,
            "created_at":          ISO str,
            "last_used":           ISO str,
            "pending_permission":  dict | null,
        }
    """

    def __init__(self, path: Path | None = None) -> None:
        self._path = path or _store_path()
        self._data: dict[str, dict] = {}
        self._load()

    # ------------------------------------------------------------------ #
    #  Session CRUD                                                        #
    # ------------------------------------------------------------------ #

    def get_session_id(self, role_id: str, server_id: str) -> str | None:
        entry = self._data.get(_session_key(role_id, server_id))
        return entry["session_id"] if entry else None

    def put_session(
        self,
        role_id: str,
        server_id: str,
        session_id: str,
        backend_type: str = "",
    ) -> None:
        from datetime import datetime, timezone

        key = _session_key(role_id, server_id)
        now = datetime.now(timezone.utc).isoformat()
        existing = self._data.get(key, {})
        self._data[key] = {
            "session_id": session_id,
            "backend_type": backend_type,
            "created_at": existing.get("created_at", now),
            "last_used": now,
            "pending_permission": existing.get("pending_permission"),
        }
        self._save()

    def touch(self, role_id: str, server_id: str) -> None:
        """Update last_used timestamp."""
        from datetime import datetime, timezone

        key = _session_key(role_id, server_id)
        if key in self._data:
            self._data[key]["last_used"] = datetime.now(timezone.utc).isoformat()
            self._save()

    def delete(self, role_id: str, server_id: str) -> None:
        key = _session_key(role_id, server_id)
        if key in self._data:
            del self._data[key]
            self._save()

    # ------------------------------------------------------------------ #
    #  Permission state                                                    #
    # ------------------------------------------------------------------ #

    def get_pending_permission(self, role_id: str, server_id: str) -> dict | None:
        entry = self._data.get(_session_key(role_id, server_id))
        return entry.get("pending_permission") if entry else None

    def set_pending_permission(
        self, role_id: str, server_id: str, perm: dict
    ) -> None:
        key = _session_key(role_id, server_id)
        if key not in self._data:
            logger.warning(
                "set_pending_permission: no session entry for %s — creating stub", key
            )
            self._data[key] = {
                "session_id": "",
                "backend_type": "",
                "created_at": "",
                "last_used": "",
                "pending_permission": None,
            }
        self._data[key]["pending_permission"] = perm
        self._save()

    def pop_pending_permission(self, role_id: str, server_id: str) -> dict | None:
        key = _session_key(role_id, server_id)
        entry = self._data.get(key)
        if not entry:
            return None
        perm = entry.get("pending_permission")
        if perm:
            entry["pending_permission"] = None
            self._save()
        return perm

    # ------------------------------------------------------------------ #
    #  Persistence                                                         #
    # ------------------------------------------------------------------ #

    def _load(self) -> None:
        if not self._path.exists():
            self._data = {}
            return
        try:
            raw = json.loads(self._path.read_text())
            self._data = raw if isinstance(raw, dict) else {}
        except Exception as exc:
            logger.warning("SessionStore: could not load %s — %s", self._path, exc)
            self._data = {}

    def _save(self) -> None:
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(json.dumps(self._data, indent=2))
        except Exception as exc:
            logger.warning("SessionStore: could not save %s — %s", self._path, exc)

    # ------------------------------------------------------------------ #
    #  Introspection                                                       #
    # ------------------------------------------------------------------ #

    def list_all(self) -> list[dict[str, Any]]:
        return [{"key": k, **v} for k, v in self._data.items()]
