"""Automation driver interfaces, platform implementations and test doubles.

Drivers are deliberately tiny (move cursor, press button, send a key); all
behaviour such as easing, typing rhythm and highlighting lives in the
controllers (``mouse.py``, ``keyboard.py``) so it is testable with the
recording doubles below.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from tutorial_generator.exceptions import AutomationError, CancelledByUser
from tutorial_generator.utils import win32
from tutorial_generator.utils.logging import get_logger
from tutorial_generator.utils.timing import CANCELLATION

__all__ = [
    "MouseDriver",
    "KeyboardDriver",
    "Highlighter",
    "Win32MouseDriver",
    "Win32KeyboardDriver",
    "RecordingMouseDriver",
    "RecordingKeyboardDriver",
    "NullHighlighter",
    "RecordingHighlighter",
    "capture_screen",
    "run_hook",
]

log = get_logger("automation")


class MouseDriver(Protocol):
    def position(self) -> tuple[int, int]: ...

    def move_to(self, x: int, y: int) -> None: ...

    def button(self, button: str, down: bool) -> None: ...

    def wheel(self, notches: float, horizontal: bool = False) -> None: ...


class KeyboardDriver(Protocol):
    def key_down(self, key: str) -> None: ...

    def key_up(self, key: str) -> None: ...

    def type_char(self, char: str) -> None: ...

    def is_valid_key(self, key: str) -> bool: ...


class Highlighter(Protocol):
    def flash(self, x: int, y: int) -> None: ...

    def close(self) -> None: ...


# --------------------------------------------------------------------------- Windows drivers


def _failsafe_check() -> None:
    """Keep PyAutoGUI's fail-safe: slamming the cursor into a primary-screen corner aborts."""
    import pyautogui

    try:
        pyautogui.failSafeCheck()
    except pyautogui.FailSafeException as exc:
        CANCELLATION.cancel("PyAutoGUI fail-safe (cursor moved to a screen corner)")
        raise CancelledByUser("PyAutoGUI fail-safe triggered (cursor in a screen corner)") from exc


class Win32MouseDriver:
    """Physical cursor control via SetCursorPos/SendInput.

    PyAutoGUI clamps coordinates to the primary monitor, so cursor positioning
    uses Win32 directly (multi-monitor and negative coordinates work); PyAutoGUI's
    fail-safe check is still applied before every movement and button event.
    """

    def __init__(self) -> None:
        import pyautogui

        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0

    def position(self) -> tuple[int, int]:
        return win32.get_cursor_pos()

    def move_to(self, x: int, y: int) -> None:
        _failsafe_check()
        win32.set_cursor_pos(x, y)

    def button(self, button: str, down: bool) -> None:
        _failsafe_check()
        win32.mouse_button(button, down)

    def wheel(self, notches: float, horizontal: bool = False) -> None:
        _failsafe_check()
        win32.mouse_wheel(notches, horizontal)


class Win32KeyboardDriver:
    """Named keys via PyAutoGUI; text characters via SendInput KEYEVENTF_UNICODE."""

    def __init__(self) -> None:
        import pyautogui

        self._pg = pyautogui
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0

    def key_down(self, key: str) -> None:
        _failsafe_check()
        self._pg.keyDown(key, _pause=False)

    def key_up(self, key: str) -> None:
        self._pg.keyUp(key, _pause=False)

    def type_char(self, char: str) -> None:
        _failsafe_check()
        win32.send_unicode_char(char)

    def is_valid_key(self, key: str) -> bool:
        return bool(self._pg.isValidKey(key))


# --------------------------------------------------------------------------- test doubles


@dataclass
class RecordingMouseDriver:
    x: int = 0
    y: int = 0
    events: list[tuple] = field(default_factory=list)  # type: ignore[type-arg]

    def position(self) -> tuple[int, int]:
        return self.x, self.y

    def move_to(self, x: int, y: int) -> None:
        self.x, self.y = int(x), int(y)
        self.events.append(("move", self.x, self.y))

    def button(self, button: str, down: bool) -> None:
        self.events.append(("down" if down else "up", button, self.x, self.y))

    def wheel(self, notches: float, horizontal: bool = False) -> None:
        self.events.append(("wheel", round(notches, 4), horizontal))

    @property
    def moves(self) -> list[tuple[int, int]]:
        return [(e[1], e[2]) for e in self.events if e[0] == "move"]


@dataclass
class RecordingKeyboardDriver:
    events: list[tuple[str, str]] = field(default_factory=list)
    valid_keys: frozenset[str] = frozenset(
        {"ctrl", "shift", "alt", "win", "enter", "tab", "esc", "backspace", "delete", "space", "up", "down",
         "left", "right", "home", "end", "pageup", "pagedown", *"abcdefghijklmnopqrstuvwxyz0123456789",
         *(f"f{i}" for i in range(1, 13))}
    )

    def key_down(self, key: str) -> None:
        self.events.append(("down", key))

    def key_up(self, key: str) -> None:
        self.events.append(("up", key))

    def type_char(self, char: str) -> None:
        self.events.append(("char", char))

    def is_valid_key(self, key: str) -> bool:
        return key in self.valid_keys

    @property
    def typed(self) -> str:
        return "".join(c for kind, c in self.events if kind == "char")


class NullHighlighter:
    def flash(self, x: int, y: int) -> None:
        pass

    def close(self) -> None:
        pass


@dataclass
class RecordingHighlighter:
    flashes: list[tuple[int, int]] = field(default_factory=list)
    closed: bool = False

    def flash(self, x: int, y: int) -> None:
        self.flashes.append((x, y))

    def close(self) -> None:
        self.closed = True


# --------------------------------------------------------------------------- utilities


def capture_screen(path: Path) -> Path:
    """Save a PNG of the complete virtual screen (all monitors)."""
    import mss
    import mss.tools

    path.parent.mkdir(parents=True, exist_ok=True)
    with mss.mss() as screen:
        shot = screen.grab(screen.monitors[0])
        mss.tools.to_png(shot.rgb, shot.size, output=str(path))
    return path


def run_hook(command: list[str], *, cwd: Path, env: dict[str, str], timeout: float, check: bool) -> int:
    """Run a setup/teardown hook without a shell; output goes to the run log."""
    import os

    log.info("Hook: running %s", command[0])
    try:
        process = subprocess.run(
            command, cwd=str(cwd), env={**os.environ, **env}, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, check=False,
        )
    except FileNotFoundError as exc:
        raise AutomationError(f"hook command not found: {command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise AutomationError(f"hook timed out after {timeout:.0f}s: {command[0]}") from exc
    for line in (process.stdout or "").splitlines():
        log.debug("hook stdout: %s", line)
    for line in (process.stderr or "").splitlines():
        log.debug("hook stderr: %s", line)
    if check and process.returncode != 0:
        raise AutomationError(f"hook {command[0]} exited with code {process.returncode}")
    return process.returncode
