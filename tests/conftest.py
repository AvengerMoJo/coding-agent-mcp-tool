"""Shared test fixtures."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from coding_agent_mcp.config.models import ServerEntry, ServersConfig


@pytest.fixture
def sample_server_entry() -> ServerEntry:
    return ServerEntry(
        id="git@github.com:user/repo.git",
        backend_type="opencode",
        title="Test Repo",
        url="http://127.0.0.1:4100",
        password="test-pass",
        status="active",
    )


@pytest.fixture
def sample_config(sample_server_entry: ServerEntry) -> ServersConfig:
    return ServersConfig(
        version="2.0",
        servers=[sample_server_entry],
        default_server=sample_server_entry.id,
    )


@pytest.fixture
def v1_config_file(tmp_path: Path) -> Path:
    """A v1.0 config file with no backend_type fields."""
    data = {
        "version": "1.0",
        "servers": [
            {
                "id": "git@github.com:user/repo.git",
                "title": "Old Format",
                "url": "http://127.0.0.1:4100",
                "password": "pw",
                "status": "active",
            }
        ],
        "default_server": "git@github.com:user/repo.git",
    }
    p = tmp_path / "servers.json"
    p.write_text(json.dumps(data))
    return p


@pytest.fixture
def v2_config_file(tmp_path: Path) -> Path:
    """A v2.0 config file."""
    data = {
        "version": "2.0",
        "servers": [
            {
                "id": "git@github.com:user/repo.git",
                "backend_type": "opencode",
                "title": "New Format",
                "url": "http://127.0.0.1:4100",
                "password": "pw",
                "status": "active",
            }
        ],
        "default_server": "git@github.com:user/repo.git",
    }
    p = tmp_path / "servers.json"
    p.write_text(json.dumps(data))
    return p
