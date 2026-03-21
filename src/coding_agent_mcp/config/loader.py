"""JSON config file reader with v1.0 backward compatibility."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from coding_agent_mcp.config.models import ServersConfig

logger = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = (
    Path(os.getenv("MEMORY_PATH", str(Path.home() / ".memory")))
    / "coding-agent-mcp-tool-servers.json"
)


def load_config(path: Path | str | None = None) -> ServersConfig:
    """Load and validate servers config from JSON file.

    v1.0 compat: entries missing ``backend_type`` default to ``"opencode"``.
    """
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH

    if not config_path.exists():
        logger.warning("Config file not found: %s — using empty config", config_path)
        return ServersConfig()

    raw = json.loads(config_path.read_text())

    # v1.0 compat: ensure every server entry has backend_type
    for entry in raw.get("servers", []):
        entry.setdefault("backend_type", "opencode")

    config = ServersConfig.model_validate(raw)
    logger.info(
        "Loaded config v%s: %d servers from %s",
        config.version,
        len(config.servers),
        config_path,
    )
    return config
