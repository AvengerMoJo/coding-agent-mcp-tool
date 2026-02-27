"""Tests for config loading and v1.0 backward compatibility."""

from pathlib import Path

from coding_agent_mcp.config.loader import load_config
from coding_agent_mcp.config.models import ServerEntry, ServersConfig


def test_v1_config_compat(v1_config_file: Path) -> None:
    """v1.0 config without backend_type defaults to opencode."""
    cfg = load_config(v1_config_file)
    assert len(cfg.servers) == 1
    assert cfg.servers[0].backend_type == "opencode"
    assert cfg.servers[0].title == "Old Format"


def test_v2_config(v2_config_file: Path) -> None:
    cfg = load_config(v2_config_file)
    assert cfg.version == "2.0"
    assert cfg.servers[0].backend_type == "opencode"


def test_missing_config_returns_empty(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "nonexistent.json")
    assert cfg.servers == []
    assert cfg.default_server is None


def test_server_entry_extra_fields() -> None:
    """Extra fields in server entry are allowed (pass-through for backends)."""
    entry = ServerEntry(
        id="test",
        url="http://localhost:4100",
        git_url="git@github.com:user/repo.git",
        project_name="user-repo",
    )
    assert entry.id == "test"
    # Extra fields accessible via model_extra
    assert entry.model_extra["git_url"] == "git@github.com:user/repo.git"


def test_servers_config_defaults() -> None:
    cfg = ServersConfig()
    assert cfg.version == "2.0"
    assert cfg.servers == []
    assert cfg.default_server is None
