"""Watch config file for changes and trigger hot-reload."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable

from watchdog.events import FileModifiedEvent, FileSystemEventHandler
from watchdog.observers import Observer

logger = logging.getLogger(__name__)

DEBOUNCE_SECONDS = 1.0


class _ConfigHandler(FileSystemEventHandler):
    def __init__(self, config_path: Path, callback: Callable[[], None]) -> None:
        self._config_path = config_path
        self._callback = callback
        self._last_trigger = 0.0
        self._lock = threading.Lock()

    def on_modified(self, event: FileModifiedEvent) -> None:  # type: ignore[override]
        if Path(event.src_path).resolve() != self._config_path.resolve():
            return
        with self._lock:
            now = time.monotonic()
            if now - self._last_trigger < DEBOUNCE_SECONDS:
                return
            self._last_trigger = now
        logger.info("Config file changed, triggering reload")
        try:
            self._callback()
        except Exception:
            logger.exception("Error during config reload callback")


class ConfigWatcher:
    """Watches a config file and calls *on_reload* when it changes."""

    def __init__(self, config_path: Path, on_reload: Callable[[], None]) -> None:
        self._config_path = config_path.resolve()
        self._observer = Observer()
        self._observer.daemon = True
        handler = _ConfigHandler(self._config_path, on_reload)
        self._observer.schedule(handler, str(self._config_path.parent), recursive=False)

    def start(self) -> None:
        self._observer.start()
        logger.info("Config watcher started for %s", self._config_path)

    def stop(self) -> None:
        self._observer.stop()
        self._observer.join(timeout=5)
        logger.info("Config watcher stopped")
