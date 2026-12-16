"""Automation session: dispatches actions to controllers and owns cleanup."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from tutorial_generator.automation.base import (
    Highlighter,
    KeyboardDriver,
    MouseDriver,
    NullHighlighter,
    capture_screen,
    run_hook,
)
from tutorial_generator.automation.image import ImageLocator
from tutorial_generator.automation.keyboard import KeyboardController
from tutorial_generator.automation.mouse import MouseController
from tutorial_generator.exceptions import AutomationError
from tutorial_generator.models import ActionBase, Settings
from tutorial_generator.timeline import ActionContext
from tutorial_generator.utils import win32
from tutorial_generator.utils.logging import get_logger
from tutorial_generator.utils.timing import Clock

__all__ = ["AutomationDrivers", "AutomationSession", "create_platform_drivers"]

log = get_logger("automation")


@dataclass
class AutomationDrivers:
    mouse: MouseDriver
    keyboard: KeyboardDriver
    highlighter: Highlighter


def create_platform_drivers(settings: Settings) -> AutomationDrivers:
    if not win32.IS_WINDOWS:
        raise AutomationError("desktop input automation is currently implemented for Windows only")
    from tutorial_generator.automation.base import Win32KeyboardDriver, Win32MouseDriver

    highlighter: Highlighter = NullHighlighter()
    if settings.mouse.highlight_clicks:
        from tutorial_generator.automation.overlay import Win32ClickHighlighter

        highlighter = Win32ClickHighlighter(
            settings.mouse.highlight_color, settings.mouse.highlight_radius, settings.mouse.highlight_duration
        )
    return AutomationDrivers(Win32MouseDriver(), Win32KeyboardDriver(), highlighter)


class AutomationSession:
    """Implements :class:`~tutorial_generator.timeline.ActionExecutor`."""

    def __init__(
        self,
        settings: Settings,
        *,
        drivers: AutomationDrivers,
        clock: Clock,
        resolve_path: Callable[[str], Path],
        run_dir: Path,
        diagnostics_dir: Path,
        hook_cwd: Path,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.resolve_path = resolve_path
        self.run_dir = run_dir
        self.diagnostics_dir = diagnostics_dir
        self.hook_cwd = hook_cwd
        self.highlighter = drivers.highlighter
        self.mouse = MouseController(drivers.mouse, settings.mouse, clock, drivers.highlighter)
        self.keyboard = KeyboardController(drivers.keyboard, settings.keyboard, clock)
        self.images = ImageLocator(clock, diagnostics_dir)
        self._browser: Any = None
        self._desktop: Any = None

    # ------------------------------------------------------------------ controllers (lazy)
    @property
    def browser(self) -> Any:
        if self._browser is None:
            from tutorial_generator.automation.browser import BrowserController

            self._browser = BrowserController(
                self.settings, mouse=self.mouse, keyboard=self.keyboard, clock=self.clock,
                screenshots_dir=self.run_dir / "screenshots",
            )
        return self._browser

    @property
    def desktop(self) -> Any:
        if self._desktop is None:
            from tutorial_generator.automation.desktop import DesktopController

            self._desktop = DesktopController(
                self.settings, mouse=self.mouse, keyboard=self.keyboard, images=self.images,
                clock=self.clock, resolve_path=self.resolve_path,
            )
        return self._desktop

    # ------------------------------------------------------------------ dispatch
    def execute(self, action: ActionBase, ctx: ActionContext) -> None:
        family, _, name = action.action.partition(".")
        if family == "browser":
            self.browser.execute(action, ctx)
        elif family == "desktop":
            self.desktop.execute(action, ctx)
        elif family == "mouse":
            self._mouse(name, action, ctx)
        elif family == "keyboard":
            ctx.wait_for_effect()
            if name == "type":
                self.keyboard.type_text(action.text, action.delay_ms)  # type: ignore[attr-defined]
            else:
                self.keyboard.press(action.keys, action.presses)  # type: ignore[attr-defined]
        elif family == "image":
            self._image(name, action, ctx)
        elif action.action == "wait":
            self.clock.sleep(action.seconds)  # type: ignore[attr-defined]
        elif action.action == "hook.run":
            cwd = self.resolve_path(action.cwd) if action.cwd else self.hook_cwd  # type: ignore[attr-defined]
            run_hook(action.command, cwd=cwd, env=action.env, timeout=ctx.timeout, check=action.check)  # type: ignore[attr-defined]
        else:  # pragma: no cover - models reject unknown actions
            raise AutomationError(f"no handler for action '{action.action}'")

    def _mouse(self, name: str, action: Any, ctx: ActionContext) -> None:
        if name == "move":
            self.mouse.move_to(action.x, action.y, action.duration, action.style)
            ctx.effect_time = self.clock.now()
        elif name in ("click", "double_click"):
            if action.x is not None:
                self.mouse.move_to(action.x, action.y)
            ctx.wait_for_effect()
            self.mouse.click(action.button, 2 if name == "double_click" else 1)
        elif name == "scroll":
            if action.x is not None and action.y is not None:
                self.mouse.move_to(action.x, action.y)
            ctx.wait_for_effect()
            self.mouse.scroll(action.amount, horizontal=action.horizontal, duration=action.duration)
        elif name == "drag":
            if action.from_x is not None and action.from_y is not None:
                self.mouse.move_to(action.from_x, action.from_y)
            ctx.wait_for_effect()
            self.mouse.drag(action.x, action.y, duration=action.duration, button=action.button)

    def _image_region(self, action: Any, ctx: ActionContext) -> tuple[int, int, int, int] | None:
        if action.region is not None:
            r = action.region
            return (r.left, r.top, r.width, r.height)
        if action.has_window():
            window = self.desktop.find_window(action, ctx.timeout)
            rect = window.rectangle()
            return (rect.left, rect.top, rect.width(), rect.height())
        return None

    def _image(self, name: str, action: Any, ctx: ActionContext) -> None:
        path = self.resolve_path(action.path)
        region = self._image_region(action, ctx)
        state = action.state if name == "wait_for" else "appear"
        match = self.images.wait(path, confidence=action.confidence, timeout=ctx.timeout, state=state,
                                 region=region, scales=action.scales, grayscale=action.grayscale)
        if name == "wait_for":
            ctx.effect_time = self.clock.now()
            return
        assert match is not None
        x, y = match.center
        self.mouse.move_to(x + action.dx, y + action.dy)
        ctx.wait_for_effect()
        if name == "click":
            self.mouse.click(action.button, 2 if action.double else 1)

    def checkpoint(self) -> None:
        """Called after each recorded step's actions."""
        if self._browser is not None and self._browser.is_open:
            self._browser.checkpoint()

    # ------------------------------------------------------------------ cleanup
    def release_inputs(self) -> None:
        for release in (self.keyboard.release_all, self.mouse.release_all):
            try:
                release()
            except Exception as exc:  # noqa: BLE001 - continue cleanup
                log.error("Failed to release input: %s", exc)

    def close_overlay(self) -> None:
        try:
            self.highlighter.close()
        except Exception as exc:  # noqa: BLE001
            log.error("Failed to close click overlay: %s", exc)

    def capture_diagnostic(self, label: str) -> Path | None:
        if not win32.IS_WINDOWS:
            return None
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        try:
            return capture_screen(self.diagnostics_dir / f"{label}-{stamp}.png")
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not capture diagnostic screenshot: %s", exc)
            return None

    def close_owned(self, *, include_desktop: bool = True) -> None:
        """Close the browser and desktop applications this run launched (not foreign ones)."""
        if self._browser is not None and self._browser.is_open:
            try:
                self._browser.close()
            except Exception as exc:  # noqa: BLE001
                log.error("Failed to close browser: %s", exc)
        if include_desktop and self._desktop is not None:
            try:
                self._desktop.close_owned()
            except Exception as exc:  # noqa: BLE001
                log.error("Failed to close owned desktop applications: %s", exc)
