"""Monotonic clock, cancellable sleeping and duration helpers."""

from __future__ import annotations

import threading
import time
from typing import Protocol

from tutorial_generator.exceptions import CancelledByUser

__all__ = [
    "Clock",
    "MonotonicClock",
    "FakeClock",
    "CancellationToken",
    "CANCELLATION",
    "format_seconds",
]


class CancellationToken:
    """Process-wide cancellation flag set by Ctrl+C handling or the emergency hotkey."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self.reason: str | None = None

    def cancel(self, reason: str = "cancelled") -> None:
        self.reason = reason
        self._event.set()

    def reset(self) -> None:
        self.reason = None
        self._event.clear()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise CancelledByUser(f"Run cancelled: {self.reason or 'user request'}")

    def wait(self, seconds: float) -> bool:
        """Wait up to ``seconds``; returns True when cancelled meanwhile."""
        return self._event.wait(max(0.0, seconds))


CANCELLATION = CancellationToken()


class Clock(Protocol):
    """Scheduling clock. Implementations must be monotonic."""

    def now(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...

    def sleep_until(self, deadline: float) -> None: ...


class MonotonicClock:
    """Real clock based on :func:`time.monotonic`, honouring cancellation.

    Long waits are performed in short slices so an emergency stop is noticed quickly;
    the final slice uses a short busy-wait for sub-millisecond precision.
    """

    def __init__(self, token: CancellationToken = CANCELLATION) -> None:
        self._token = token

    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        self.sleep_until(self.now() + seconds)

    def sleep_until(self, deadline: float) -> None:
        while True:
            self._token.raise_if_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if remaining > 0.004:
                if self._token.wait(min(remaining - 0.002, 0.05)):
                    self._token.raise_if_cancelled()
            else:
                time.sleep(0)


class FakeClock:
    """Deterministic clock for tests: sleeping advances time instantly."""

    def __init__(self, start: float = 1000.0) -> None:
        self._now = start
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds

    def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self.sleeps.append(seconds)
            self._now += seconds
        CANCELLATION.raise_if_cancelled()

    def sleep_until(self, deadline: float) -> None:
        self.sleep(deadline - self._now)


def format_seconds(seconds: float) -> str:
    """Format seconds as ``M:SS.mmm`` for human-readable logs."""
    sign = "-" if seconds < 0 else ""
    seconds = abs(seconds)
    minutes, rest = divmod(seconds, 60)
    return f"{sign}{int(minutes)}:{rest:06.3f}"
