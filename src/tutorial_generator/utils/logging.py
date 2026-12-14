"""Logging setup with Rich console output, per-run log files and secret redaction."""

from __future__ import annotations

import logging
import os
import re
import threading
from pathlib import Path
from typing import Iterable

from rich.console import Console
from rich.logging import RichHandler

__all__ = [
    "LOGGER_NAME",
    "SecretRegistry",
    "SECRETS",
    "RedactingFilter",
    "get_logger",
    "configure_console_logging",
    "attach_run_log",
    "detach_run_log",
    "console",
]

LOGGER_NAME = "tutorial_generator"
REDACTED = "***"
DEFAULT_SECRET_PATTERNS = ("KEY", "PASSWORD", "SECRET", "TOKEN", "CREDENTIAL", "PASSWD", "PWD")

console = Console(stderr=True)


class SecretRegistry:
    """Thread-safe set of literal values that must never appear in logs or reports."""

    MIN_LENGTH = 3

    def __init__(self) -> None:
        self._values: set[str] = set()
        self._lock = threading.Lock()
        self._pattern: re.Pattern[str] | None = None

    def add(self, value: object) -> None:
        if value is None:
            return
        text = str(value)
        if len(text) < self.MIN_LENGTH:
            return
        with self._lock:
            if text not in self._values:
                self._values.add(text)
                self._pattern = None

    def add_environment(self, patterns: Iterable[str] = DEFAULT_SECRET_PATTERNS) -> None:
        """Register values of environment variables whose names look secret."""
        upper_patterns = [p.upper() for p in patterns]
        for name, value in os.environ.items():
            if any(p in name.upper() for p in upper_patterns):
                self.add(value)

    def clear(self) -> None:
        with self._lock:
            self._values.clear()
            self._pattern = None

    def redact(self, text: str) -> str:
        if not text:
            return text
        with self._lock:
            if not self._values:
                return text
            if self._pattern is None:
                ordered = sorted(self._values, key=len, reverse=True)
                self._pattern = re.compile("|".join(re.escape(v) for v in ordered))
            pattern = self._pattern
        return pattern.sub(REDACTED, text)

    def redact_obj(self, obj: object) -> object:
        """Recursively redact strings inside dicts/lists (for JSON reports)."""
        if isinstance(obj, str):
            return self.redact(obj)
        if isinstance(obj, dict):
            return {k: self.redact_obj(v) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self.redact_obj(v) for v in obj]
        return obj


SECRETS = SecretRegistry()


class RedactingFilter(logging.Filter):
    """Replaces registered secrets in the fully formatted message."""

    def __init__(self, registry: SecretRegistry = SECRETS) -> None:
        super().__init__()
        self._registry = registry

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = self._registry.redact(message)
        if redacted != message or record.args:
            record.msg = redacted
            record.args = None
        if record.exc_info and not record.exc_text:
            formatter = logging.Formatter()
            record.exc_text = formatter.formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self._registry.redact(record.exc_text)
        return True


def get_logger(name: str | None = None) -> logging.Logger:
    return logging.getLogger(LOGGER_NAME if not name else f"{LOGGER_NAME}.{name}")


def configure_console_logging(verbose: bool = False) -> None:
    root = logging.getLogger(LOGGER_NAME)
    root.setLevel(logging.DEBUG)
    for handler in list(root.handlers):
        if getattr(handler, "_tg_console", False):
            root.removeHandler(handler)
    handler = RichHandler(
        console=console,
        show_path=False,
        rich_tracebacks=False,
        markup=False,
        log_time_format="[%H:%M:%S]",
    )
    handler.setLevel(logging.DEBUG if verbose else logging.INFO)
    handler.addFilter(RedactingFilter())
    handler._tg_console = True  # type: ignore[attr-defined]
    root.addHandler(handler)
    root.propagate = False
    # Third-party libraries are noisy at INFO level.
    for noisy in ("websocket", "pywinauto", "comtypes", "PIL", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    # obsws-python logs full tracebacks before raising; TutorialGenerator reports those errors itself.
    logging.getLogger("obsws_python").setLevel(logging.CRITICAL + 1)


def attach_run_log(path: Path) -> logging.Handler:
    """Attach a DEBUG-level file handler writing the per-run ``tutorial.log``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(
        logging.Formatter("%(asctime)s.%(msecs)03d %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    )
    handler.addFilter(RedactingFilter())
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    return handler


def detach_run_log(handler: logging.Handler) -> None:
    logging.getLogger(LOGGER_NAME).removeHandler(handler)
    handler.close()
