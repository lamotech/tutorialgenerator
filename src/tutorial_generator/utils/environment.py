"""Environment handling: ``.env`` loading, ``${VAR}`` substitution, run locking,
emergency stop and output directory creation."""

from __future__ import annotations

import os
import re
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator, Mapping

from tutorial_generator.exceptions import ConcurrentRunError, MissingVariableError
from tutorial_generator.utils import win32
from tutorial_generator.utils.logging import SECRETS, get_logger
from tutorial_generator.utils.timing import CANCELLATION, CancellationToken

__all__ = [
    "load_environment",
    "VariableResolver",
    "SubstitutionProblem",
    "run_lock",
    "EmergencyStop",
    "create_run_directory",
    "slugify",
]

log = get_logger("environment")

_VAR_PATTERN = re.compile(r"\$\$\{|\$\{([A-Za-z_][A-Za-z0-9_.-]*)\}")


def load_environment(project_root: Path, env_file: Path | None = None) -> Path | None:
    """Load an untracked ``.env`` file (existing variables win) and register secrets."""
    from dotenv import load_dotenv

    path = env_file or project_root / ".env"
    loaded = None
    if path.is_file():
        load_dotenv(path, override=False, encoding="utf-8")
        loaded = path
    SECRETS.add_environment()
    return loaded


@dataclass
class SubstitutionProblem:
    path: str
    name: str


@dataclass
class VariableResolver:
    """Resolves ``${name}`` references.

    Lookup order: tutorial variables, built-in variables, then environment variables.
    ``$${`` produces a literal ``${``.
    """

    variables: Mapping[str, Any] = field(default_factory=dict)
    builtins: Mapping[str, str] = field(default_factory=dict)
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)

    def lookup(self, name: str) -> str | None:
        for source in (self.variables, self.builtins, self.environ):
            if name in source and source[name] is not None:
                value = source[name]
                if isinstance(value, bool):
                    return "true" if value else "false"
                return str(value)
        return None

    def substitute_text(self, text: str, *, path: str = "", problems: list[SubstitutionProblem] | None = None) -> str:
        def _replace(match: re.Match[str]) -> str:
            if match.group(0) == "$${":
                return "${"
            name = match.group(1)
            value = self.lookup(name)
            if value is None:
                if problems is None:
                    raise MissingVariableError(
                        f"Variable or environment variable '{name}' is not defined",
                        prop=path or None,
                        hint=f"Define '{name}' under 'variables:' or set it in the environment/.env file.",
                    )
                problems.append(SubstitutionProblem(path, name))
                return match.group(0)
            return value

        return _VAR_PATTERN.sub(_replace, text)

    def substitute(self, data: Any, *, path: str = "", problems: list[SubstitutionProblem] | None = None) -> Any:
        """Recursively substitute in strings of a YAML document (keys are left untouched)."""
        if isinstance(data, str):
            return self.substitute_text(data, path=path, problems=problems)
        if isinstance(data, dict):
            return {
                key: self.substitute(value, path=f"{path}.{key}" if path else str(key), problems=problems)
                for key, value in data.items()
            }
        if isinstance(data, list):
            return [self.substitute(item, path=f"{path}[{i}]", problems=problems) for i, item in enumerate(data)]
        return data


def find_references(text: str) -> list[str]:
    return [m.group(1) for m in _VAR_PATTERN.finditer(text) if m.group(1)]


@contextmanager
def run_lock(name: str = "TutorialGenerator.Run") -> Iterator[None]:
    """Prevent concurrent runs on the same interactive desktop session."""
    if win32.IS_WINDOWS:
        mutex = win32.SessionMutex(name)
        if not mutex.acquire():
            raise ConcurrentRunError(
                "Another TutorialGenerator run is already active on this desktop session.",
                hint="Wait for it to finish; tutorials share the physical mouse, keyboard and screen.",
            )
        try:
            yield
        finally:
            mutex.release()
        return

    import fcntl  # pragma: no cover - non-Windows

    lock_path = Path(tempfile.gettempdir()) / f"{name}.{os.getuid()}.lock"  # type: ignore[attr-defined]
    with open(lock_path, "w") as handle:  # pragma: no cover
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ConcurrentRunError("Another TutorialGenerator run is already active.") from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class EmergencyStop:
    """Watches a global hotkey (default Ctrl+Shift+F12) and cancels the run.

    Polls ``GetAsyncKeyState`` from a daemon thread, so it works while another
    application has keyboard focus. Cancellation is cooperative: the clock and
    action loop check :data:`CANCELLATION` and raise ``CancelledByUser``.
    """

    VK = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "f12": 0x7B, "f11": 0x7A, "pause": 0x13, "esc": 0x1B}

    def __init__(self, keys: tuple[str, ...] = ("ctrl", "shift", "f12"), token: CancellationToken = CANCELLATION):
        self.keys = keys
        self._codes = [self.VK[k] for k in keys]
        self._token = token
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def description(self) -> str:
        return "+".join(k.upper() if len(k) <= 3 else k.capitalize() for k in self.keys)

    def start(self) -> None:
        if not win32.IS_WINDOWS or self._thread:
            return
        self._thread = threading.Thread(target=self._run, name="emergency-stop", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(0.05):
            if all(win32.is_key_pressed(code) for code in self._codes):
                log.error("Emergency stop hotkey %s pressed - cancelling run", self.description)
                self._token.cancel(f"emergency stop ({self.description})")
                return

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
            self._thread = None


def slugify(value: str) -> str:
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip("-.")
    return value or "tutorial"


def create_run_directory(base: Path, tutorial_id: str, now: datetime | None = None) -> Path:
    """Create ``<base>/<tutorial-id>/<YYYY-MM-DD_HHMMSS>`` (suffixing on collision)."""
    stamp = (now or datetime.now()).strftime("%Y-%m-%d_%H%M%S")
    parent = base / slugify(tutorial_id)
    candidate = parent / stamp
    counter = 1
    while candidate.exists():
        counter += 1
        candidate = parent / f"{stamp}-{counter}"
    candidate.mkdir(parents=True)
    return candidate
