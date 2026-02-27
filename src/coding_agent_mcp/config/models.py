"""Pydantic models for server configuration."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ServerEntry(BaseModel):
    """One backend server entry."""

    model_config = {"extra": "allow"}

    id: str
    backend_type: str = "opencode"
    title: str = ""
    url: str
    password: str | None = None
    status: str = "active"


class ServersConfig(BaseModel):
    """Top-level config file schema."""

    version: str = "2.0"
    servers: list[ServerEntry] = Field(default_factory=list)
    default_server: str | None = None
