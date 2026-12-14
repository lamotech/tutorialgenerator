"""Narration playback for ``speech.mode: live``.

Uses the Windows ``winsound`` module (standard library, asynchronous WAV playback).
``NullPlayer`` is used in post-processing mode and in tests.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Protocol

from tutorial_generator.utils.logging import get_logger

__all__ = ["AudioPlayer", "NullPlayer", "WinsoundPlayer", "create_player"]

log = get_logger("speech.playback")


class AudioPlayer(Protocol):
    def play(self, wav_path: Path) -> None:
        """Start playback asynchronously."""

    def stop(self) -> None:
        """Stop any ongoing playback (must be safe to call at any time)."""


class NullPlayer:
    """Plays nothing; records requests (post-processing mode)."""

    def __init__(self) -> None:
        self.played: list[Path] = []

    def play(self, wav_path: Path) -> None:
        self.played.append(wav_path)

    def stop(self) -> None:
        pass


class WinsoundPlayer:
    def __init__(self) -> None:
        import winsound

        self._winsound = winsound

    def play(self, wav_path: Path) -> None:
        flags = self._winsound.SND_FILENAME | self._winsound.SND_ASYNC | self._winsound.SND_NODEFAULT
        self._winsound.PlaySound(str(wav_path), flags)

    def stop(self) -> None:
        try:
            self._winsound.PlaySound(None, self._winsound.SND_PURGE)
        except RuntimeError as exc:  # raised when nothing is playing on some systems
            log.debug("winsound stop: %s", exc)


def create_player(mode: str) -> AudioPlayer:
    if mode == "live":
        if sys.platform != "win32":
            raise RuntimeError("live narration playback is currently only implemented for Windows")
        return WinsoundPlayer()
    return NullPlayer()
