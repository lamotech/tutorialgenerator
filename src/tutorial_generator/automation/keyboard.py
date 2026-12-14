"""Realistic keyboard input with Unicode support (æ, ø, å, ...)."""

from __future__ import annotations

import random
from typing import Sequence

from tutorial_generator.automation.base import KeyboardDriver
from tutorial_generator.exceptions import AutomationError
from tutorial_generator.models import KeyboardSettings
from tutorial_generator.utils import win32
from tutorial_generator.utils.timing import Clock

__all__ = ["KEY_ALIASES", "parse_keys", "to_playwright_combo", "KeyboardController"]

KEY_ALIASES = {
    "control": "ctrl", "ctl": "ctrl", "cmd": "win", "command": "win", "meta": "win", "super": "win",
    "windows": "win", "option": "alt", "return": "enter", "escape": "esc", "del": "delete", "ins": "insert",
    "pgup": "pageup", "pgdn": "pagedown", "arrowup": "up", "arrowdown": "down", "arrowleft": "left",
    "arrowright": "right", "spacebar": "space", " ": "space", "plus": "+",
}

_PLAYWRIGHT_NAMES = {
    "ctrl": "Control", "shift": "Shift", "alt": "Alt", "win": "Meta", "enter": "Enter", "esc": "Escape",
    "tab": "Tab", "backspace": "Backspace", "delete": "Delete", "insert": "Insert", "space": "Space",
    "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft", "right": "ArrowRight", "home": "Home",
    "end": "End", "pageup": "PageUp", "pagedown": "PageDown", "+": "+",
    **{f"f{i}": f"F{i}" for i in range(1, 13)},
}


def parse_keys(keys: str | Sequence[str]) -> list[str]:
    """Normalize ``'Ctrl+S'`` or ``['control', 's']`` to ``['ctrl', 's']``."""
    if isinstance(keys, str):
        text = keys.strip()
        parts = [p for p in text.split("+") if p] if text != "+" else ["+"]
        if text.endswith("++"):
            parts.append("+")
    else:
        parts = list(keys)
    normalized = []
    for part in parts:
        key = part.strip()
        lowered = key.lower()
        key = KEY_ALIASES.get(lowered, lowered if len(key) > 1 else key)
        normalized.append(key)
    if not normalized:
        raise AutomationError("empty key combination")
    return normalized


def to_playwright_combo(keys: str | Sequence[str]) -> str:
    parts = parse_keys(keys)
    return "+".join(_PLAYWRIGHT_NAMES.get(p, p if len(p) == 1 else p.capitalize()) for p in parts)


class KeyboardController:
    def __init__(self, driver: KeyboardDriver, settings: KeyboardSettings, clock: Clock, seed: int | None = 7) -> None:
        self.driver = driver
        self.settings = settings
        self.clock = clock
        self._random = random.Random(seed)
        self._pressed: list[str] = []

    def _delay(self, delay_ms: int) -> float:
        base = delay_ms / 1000.0
        jitter = self.settings.jitter
        return max(0.0, base * (1 + self._random.uniform(-jitter, jitter)))

    def type_text(self, text: str, delay_ms: int | None = None) -> None:
        """Type ``text`` character by character with a human-like rhythm."""
        delay_ms = self.settings.typing_delay_ms if delay_ms is None else delay_ms
        clipboard = self.settings.unicode_method == "clipboard"
        saved: str | None = None
        if clipboard:
            saved = win32.clipboard_get_text()
        try:
            for index, char in enumerate(text):
                if char == "\n":
                    self.press(["enter"])
                elif char == "\t":
                    self.press(["tab"])
                elif clipboard:
                    win32.clipboard_set_text(char)
                    self.press(["ctrl", "v"])
                else:
                    self.driver.type_char(char)
                if index < len(text) - 1:
                    self.clock.sleep(self._delay(delay_ms))
        finally:
            if clipboard:
                win32.clipboard_set_text(saved)

    def press(self, keys: str | Sequence[str], presses: int = 1) -> None:
        combo = parse_keys(keys)
        for key in combo:
            if not self.driver.is_valid_key(key):
                raise AutomationError(f"unknown key '{key}'")
        for i in range(presses):
            try:
                for key in combo:
                    self.driver.key_down(key)
                    self._pressed.append(key)
                self.clock.sleep(0.03)
            finally:
                for key in reversed(combo):
                    if key in self._pressed:
                        self.driver.key_up(key)
                        self._pressed.remove(key)
            if i < presses - 1:
                self.clock.sleep(0.08)

    def release_all(self) -> None:
        for key in reversed(self._pressed):
            self.driver.key_up(key)
        self._pressed.clear()
