"""Pydantic models for server configuration."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ServerEntry(BaseModel):
    """One backend server entry."""

    model_config = {"extra": "allow"}

    id: str
    backend_type: str = "opencode"
    title: str = ""
    url: str = ""              # required for http_rest backends (opencode); omit for stdio backends
    password: str | None = None
    status: str = "active"
    # stdio backends (claude_code)
    working_dir: str = ""      # working directory for subprocess-based agents
    model: str = ""            # model override for the agent


class ServersConfig(BaseModel):
    """Top-level config file schema."""

    version: str = "2.0"
    servers: list[ServerEntry] = Field(default_factory=list)
    default_server: str | None = None
