"""Screen recorder interface plus null and mock implementations."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from tutorial_generator.exceptions import RecordingError

__all__ = ["Recorder", "RecorderCheck", "NullRecorder", "MockRecorder"]


@dataclass
class RecorderCheck:
    ok: bool
    details: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class Recorder(Protocol):
    name: str

    def check(self) -> RecorderCheck:
        """Validate connectivity and configuration before recording."""

    def start(self) -> float:
        """Start recording; returns the monotonic time corresponding to t=0 of the file."""

    def stop(self) -> Path:
        """Stop a recording started by this instance; returns the recorded file."""

    def pause(self) -> None: ...

    def resume(self) -> None: ...

    @property
    def owns_recording(self) -> bool:
        """True while a recording started by this instance is active."""

    def close(self) -> None: ...


class NullRecorder:
    """Used by preview mode: nothing is recorded."""

    name = "none"

    def check(self) -> RecorderCheck:
        return RecorderCheck(ok=True, details=["recording disabled"])

    def start(self) -> float:
        return time.monotonic()

    def stop(self) -> Path:
        raise RecordingError("the null recorder does not produce files")

    def pause(self) -> None:
        pass

    def resume(self) -> None:
        pass

    @property
    def owns_recording(self) -> bool:
        return False

    def close(self) -> None:
        pass


class MockRecorder:
    """Test double that records calls and returns a preset file."""

    name = "mock"

    def __init__(self, output: Path | None = None, already_recording: bool = False) -> None:
        self.output = output or Path("raw.mkv")
        self.already_recording = already_recording
        self.calls: list[str] = []
        self._active = False

    def check(self) -> RecorderCheck:
        self.calls.append("check")
        if self.already_recording:
            return RecorderCheck(ok=False, errors=["already recording"])
        return RecorderCheck(ok=True)

    def start(self) -> float:
        self.calls.append("start")
        if self.already_recording:
            raise RecordingError("OBS is already recording")
        self._active = True
        return time.monotonic()

    def stop(self) -> Path:
        self.calls.append("stop")
        if not self._active:
            raise RecordingError("not recording")
        self._active = False
        return self.output

    def pause(self) -> None:
        self.calls.append("pause")

    def resume(self) -> None:
        self.calls.append("resume")

    @property
    def owns_recording(self) -> bool:
        return self._active

    def close(self) -> None:
        self.calls.append("close")
