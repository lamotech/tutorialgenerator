"""Natural mouse movement: eased, slightly curved paths at a fixed sampling rate."""

from __future__ import annotations

import math
from typing import Callable

from tutorial_generator.automation.base import Highlighter, MouseDriver, NullHighlighter
from tutorial_generator.models import MouseSettings
from tutorial_generator.utils.timing import Clock

__all__ = ["EASINGS", "ease", "movement_path", "MouseController"]


def _linear(t: float) -> float:
    return t


def _ease_in(t: float) -> float:
    return t * t * t


def _ease_out(t: float) -> float:
    return 1 - (1 - t) ** 3


def _ease_in_out(t: float) -> float:
    return 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


EASINGS: dict[str, Callable[[float], float]] = {
    "linear": _linear,
    "ease_in": _ease_in,
    "ease_out": _ease_out,
    "ease_in_out": _ease_in_out,
}


def ease(style: str, t: float) -> float:
    return EASINGS[style](min(1.0, max(0.0, t)))


def movement_path(
    start: tuple[float, float],
    end: tuple[float, float],
    duration: float,
    *,
    style: str = "ease_in_out",
    curvature: float = 0.08,
    rate_hz: float = 120.0,
) -> list[tuple[float, int, int]]:
    """Return ``(time_offset, x, y)`` samples from start (exclusive) to end (inclusive).

    The path is a quadratic Bézier curve whose control point is offset
    perpendicular to the straight line by ``curvature × distance``; progress
    along the curve follows the easing function.
    """
    (x0, y0), (x1, y1) = start, end
    dx, dy = x1 - x0, y1 - y0
    distance = math.hypot(dx, dy)
    if distance < 1 or duration <= 0:
        return [(0.0, int(round(x1)), int(round(y1)))]
    # Perpendicular offset; always bend the same way relative to the direction of travel.
    nx, ny = -dy / distance, dx / distance
    bend = curvature * distance * (1 if dx >= 0 else -1)
    cx, cy = (x0 + x1) / 2 + nx * bend, (y0 + y1) / 2 + ny * bend
    samples = max(2, int(duration * rate_hz))
    points: list[tuple[float, int, int]] = []
    last: tuple[int, int] | None = None
    for i in range(1, samples + 1):
        t_time = i / samples
        p = ease(style, t_time)
        x = (1 - p) ** 2 * x0 + 2 * (1 - p) * p * cx + p**2 * x1
        y = (1 - p) ** 2 * y0 + 2 * (1 - p) * p * cy + p**2 * y1
        pixel = (int(round(x)), int(round(y)))
        if pixel != last or i == samples:
            points.append((t_time * duration, pixel[0], pixel[1]))
            last = pixel
    return points


class MouseController:
    """High-level mouse actions on top of a :class:`MouseDriver`."""

    def __init__(
        self,
        driver: MouseDriver,
        settings: MouseSettings,
        clock: Clock,
        highlighter: Highlighter | None = None,
    ) -> None:
        self.driver = driver
        self.settings = settings
        self.clock = clock
        self.highlighter = highlighter or NullHighlighter()
        self._pressed: set[str] = set()

    def position(self) -> tuple[int, int]:
        return self.driver.position()

    def move_to(self, x: float, y: float, duration: float | None = None, style: str | None = None) -> None:
        duration = self.settings.movement_duration if duration is None else duration
        path = movement_path(
            self.driver.position(), (x, y), duration,
            style=style or self.settings.movement_style, curvature=self.settings.curvature,
        )
        start = self.clock.now()
        for offset, px, py in path:
            self.clock.sleep_until(start + offset)
            self.driver.move_to(px, py)

    def _press(self, button: str) -> None:
        self.driver.button(button, True)
        self._pressed.add(button)

    def _release(self, button: str) -> None:
        self.driver.button(button, False)
        self._pressed.discard(button)

    def highlight(self) -> None:
        if self.settings.highlight_clicks:
            x, y = self.driver.position()
            self.highlighter.flash(x, y)

    def click(self, button: str = "left", count: int = 1) -> None:
        """Click at the current position (call ``ActionContext.wait_for_effect`` before)."""
        self.highlight()
        for i in range(count):
            self._press(button)
            self.clock.sleep(self.settings.click_hold)
            self._release(button)
            if i < count - 1:
                self.clock.sleep(self.settings.double_click_interval)

    def scroll(self, notches: float, *, horizontal: bool = False, duration: float = 0.4) -> None:
        """Smooth scrolling by splitting the wheel delta into small events."""
        steps = max(1, int(duration * 30))
        per_step = notches / steps
        start = self.clock.now()
        for i in range(steps):
            self.clock.sleep_until(start + i * duration / steps)
            self.driver.wheel(per_step, horizontal)

    def drag(self, x: float, y: float, *, duration: float | None = None, button: str = "left") -> None:
        self.highlight()
        self._press(button)
        try:
            self.clock.sleep(0.12)
            self.move_to(x, y, duration)
            self.clock.sleep(0.12)
        finally:
            self._release(button)

    def release_all(self) -> None:
        """Release buttons pressed by this controller (cleanup after failures)."""
        for button in list(self._pressed):
            try:
                self.driver.button(button, False)
            finally:
                self._pressed.discard(button)
