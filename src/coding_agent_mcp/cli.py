"""CLI entry point for coding-agent-mcp."""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path

from coding_agent_mcp.config.loader import DEFAULT_CONFIG_PATH

DEFAULT_LOG_DIR = (
    Path(os.getenv("MEMORY_PATH", str(Path.home() / ".memory"))) / "opencode-logs"
)

logger = logging.getLogger(__name__)


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="coding-agent-mcp",
        description="Unified MCP server for coding agent backends",
    )
    p.add_argument(
        "--transport",
        choices=["http", "stdio"],
        default="http",
        help="Transport mode (default: http)",
    )
    p.add_argument("--port", type=int, default=3005, help="HTTP port (default: 3005)")
    p.add_argument(
        "--host", default="127.0.0.1", help="HTTP host (default: 127.0.0.1)"
    )
    p.add_argument(
        "--servers-config",
        type=Path,
        default=None,
        help=f"Path to servers JSON config (default: {DEFAULT_CONFIG_PATH})",
    )
    p.add_argument(
        "--bearer-token",
        default=None,
        help="Bearer token for HTTP auth (or MCP_BEARER_TOKEN env var)",
    )
    p.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help=f"Log file path (default: {DEFAULT_LOG_DIR}/coding-agent-mcp.log)",
    )
    p.add_argument(
        "--log-level",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        default="INFO",
        help="Log level (default: INFO)",
    )
    return p.parse_args()


def _setup_logging(log_file: Path | None, log_level: str) -> Path:
    """Configure logging to both console and file. Returns the log file path."""
    level = getattr(logging, log_level)
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"

    # Resolve log file path
    if log_file is None:
        DEFAULT_LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_file = DEFAULT_LOG_DIR / "coding-agent-mcp.log"

    log_file.parent.mkdir(parents=True, exist_ok=True)

    # Root logger: file + console
    root = logging.getLogger()
    root.setLevel(level)

    # Console handler
    console = logging.StreamHandler()
    console.setLevel(level)
    console.setFormatter(logging.Formatter(fmt))
    root.addHandler(console)

    # File handler (append mode so logs persist across restarts)
    file_handler = logging.FileHandler(log_file, mode="a", encoding="utf-8")
    file_handler.setLevel(level)
    file_handler.setFormatter(logging.Formatter(fmt))
    root.addHandler(file_handler)

    return log_file


def _load_and_register(config_path: Path | None) -> None:
    """Load config and populate the global registry."""
    from coding_agent_mcp.config.loader import load_config
    from coding_agent_mcp.server import registry

    cfg = load_config(config_path)
    registry.reload(cfg.servers, cfg.default_server)


def _run_stdio() -> None:
    from coding_agent_mcp.server import mcp

    mcp.run(transport="stdio")


def _run_http(
    host: str,
    port: int,
    bearer_token: str | None,
    config_path: Path | None,
    log_file: Path,
) -> None:
    import uvicorn
    from starlette.requests import Request
    from starlette.responses import JSONResponse, PlainTextResponse

    from coding_agent_mcp.server import mcp

    # --- Auth middleware ---
    class BearerAuthMiddleware:
        def __init__(self, app, token: str | None) -> None:
            self.app = app
            self.token = token

        async def __call__(self, scope, receive, send) -> None:
            if scope["type"] != "http":
                await self.app(scope, receive, send)
                return

            path = scope.get("path", "")
            if path == "/health":
                await self.app(scope, receive, send)
                return

            if self.token:
                headers = dict(scope.get("headers", []))
                auth = headers.get(b"authorization", b"").decode()
                if auth != f"Bearer {self.token}":
                    logger.warning("Rejected request: invalid bearer token from %s", path)
                    resp = JSONResponse({"error": "unauthorized"}, status_code=401)
                    await resp(scope, receive, send)
                    return

            await self.app(scope, receive, send)

    # --- Health endpoint ---
    async def health_endpoint(request: Request) -> PlainTextResponse:
        return PlainTextResponse("ok")

    # --- Config watcher ---
    from coding_agent_mcp.config.watcher import ConfigWatcher

    watcher: ConfigWatcher | None = None
    watch_path = (config_path or DEFAULT_CONFIG_PATH).resolve()

    if watch_path.exists():
        watcher = ConfigWatcher(
            watch_path,
            on_reload=lambda: _load_and_register(config_path),
        )

    # --- Build app ---
    mcp.custom_route("/health", methods=["GET"])(health_endpoint)
    app = mcp.streamable_http_app()

    # Hook config watcher into the existing lifespan
    original_lifespan = app.router.lifespan_context

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def combined_lifespan(app_instance):
        if watcher:
            watcher.start()
        async with original_lifespan(app_instance):
            yield
        if watcher:
            watcher.stop()
        from coding_agent_mcp.server import registry
        registry.close_all()

    app.router.lifespan_context = combined_lifespan

    # Wrap with bearer token auth
    app = BearerAuthMiddleware(app, bearer_token)

    logger.info("Starting HTTP server on %s:%d", host, port)
    print(f"\n{'=' * 60}")
    print(f"  coding-agent-mcp server running")
    print(f"  Endpoint:  http://{host}:{port}/mcp")
    print(f"  Health:    http://{host}:{port}/health")
    print(f"  Log file:  {log_file}")
    if bearer_token:
        print(f"  Auth:      Bearer token required")
        token_display = f"{bearer_token[:8]}...{bearer_token[-4:]}" if len(bearer_token) > 16 else bearer_token
        print(f"  Token:     {token_display}")
    else:
        print(f"  Auth:      None (no bearer token set)")
    print(f"{'=' * 60}\n")
    uvicorn.run(app, host=host, port=port, log_level="info")


def main() -> None:
    args = _parse_args()
    log_file = _setup_logging(args.log_file, args.log_level)

    logger.info("coding-agent-mcp starting (log_level=%s, log_file=%s)", args.log_level, log_file)

    bearer_token = args.bearer_token or os.getenv("MCP_BEARER_TOKEN")
    config_path = args.servers_config

    _load_and_register(config_path)

    if args.transport == "stdio":
        _run_stdio()
    else:
        _run_http(args.host, args.port, bearer_token, config_path, log_file)
