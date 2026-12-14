"""Windows desktop automation with pywinauto (UI Automation preferred).

Controls are located through UI Automation properties; image matching and
absolute/window-relative coordinates are fallbacks for controls that UIA does
not expose (e.g. canvas-rendered editors). Clicks always move the physical
cursor so they are visible in the recording.

Euro-Office Desktop (and its CEF-based editors) may expose a Chromium DevTools
endpoint when started with ``--remote-debugging-port``; this is optional and can
be used with ``browser.connect``. It is not required for desktop automation.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Callable

from tutorial_generator.automation.image import ImageLocator
from tutorial_generator.automation.keyboard import KeyboardController
from tutorial_generator.automation.mouse import MouseController
from tutorial_generator.exceptions import AssertionFailed, AutomationError, TargetNotFoundError
from tutorial_generator.models import ActionBase, DesktopTarget, Settings, WindowSpec
from tutorial_generator.timeline import ActionContext
from tutorial_generator.utils.logging import get_logger
from tutorial_generator.utils.timing import Clock

__all__ = ["DesktopController"]

log = get_logger("automation.desktop")


class DesktopController:
    def __init__(
        self,
        settings: Settings,
        *,
        mouse: MouseController,
        keyboard: KeyboardController,
        images: ImageLocator,
        clock: Clock,
        resolve_path: Callable[[str], Path],
    ) -> None:
        self.settings = settings
        self.mouse = mouse
        self.keyboard = keyboard
        self.images = images
        self.clock = clock
        self.resolve_path = resolve_path
        self.current: Any = None  # pywinauto wrapper of the current top-level window
        self.owned_processes: list[subprocess.Popen[bytes]] = []
        self.owned_windows: list[int] = []
        self._handlers: dict[str, Callable[[Any, ActionContext], None]] = {
            name: getattr(self, f"do_{name}") for name in (
                "launch", "connect", "activate", "maximize", "click", "double_click", "type", "press",
                "wait_for", "assert", "close",
            )
        }

    def execute(self, action: ActionBase, ctx: ActionContext) -> None:
        from pywinauto.findwindows import ElementAmbiguousError, ElementNotFoundError
        from pywinauto.timings import TimeoutError as PwaTimeout

        name = action.action.split(".", 1)[1]
        try:
            self._handlers[name](action, ctx)
        except (PwaTimeout, ElementNotFoundError) as exc:
            raise TargetNotFoundError(f"{action.summary()}: not found within {ctx.timeout:g}s ({exc})") from exc
        except ElementAmbiguousError as exc:
            raise AutomationError(f"{action.summary()}: several elements match - add found_index ({exc})") from exc

    # ------------------------------------------------------------------ pywinauto helpers
    def _desktop(self) -> Any:
        from pywinauto import Desktop

        return Desktop(backend=self.settings.desktop.backend)

    def _window_criteria(self, spec: WindowSpec) -> dict[str, Any]:
        criteria: dict[str, Any] = {}
        if spec.window_title is not None:
            criteria["title"] = spec.window_title
        if spec.window_title_regex is not None:
            criteria["title_re"] = spec.window_title_regex
        if spec.process_id is not None:
            criteria["process"] = spec.process_id
        return criteria

    def find_window(self, spec: WindowSpec, timeout: float, *, require: bool = True) -> Any:
        """Resolve a top-level window (or the current window when ``spec`` is empty)."""
        if not spec.has_window():
            if self.current is not None and self._alive(self.current):
                return self.current
            if require:
                raise AutomationError("no current desktop window - use desktop.launch/connect or give a window")
            return None
        criteria = self._window_criteria(spec)
        deadline = self.clock.now() + timeout
        while True:
            windows = [w for w in self._desktop().windows(visible_only=True, **criteria)]
            if windows:
                if len(windows) > 1:
                    log.debug("%d windows match %s; using the first", len(windows), spec.window_description())
                self.current = windows[0]
                return self.current
            if self.clock.now() >= deadline:
                if require:
                    raise TargetNotFoundError(f"window {spec.window_description()} not found within {timeout:g}s")
                return None
            self.clock.sleep(0.25)

    @staticmethod
    def _alive(wrapper: Any) -> bool:
        try:
            return bool(wrapper.is_visible())
        except Exception:  # noqa: BLE001 - window vanished
            return False

    def _control_spec(self, window: Any, target: DesktopTarget) -> Any:
        criteria: dict[str, Any] = {}
        if target.automation_id is not None:
            criteria["auto_id"] = target.automation_id
        if target.control_type is not None:
            criteria["control_type"] = target.control_type
        if target.name is not None:
            criteria["title"] = target.name
        if target.name_regex is not None:
            criteria["title_re"] = target.name_regex
        if target.class_name is not None:
            criteria["class_name"] = target.class_name
        if target.found_index is not None:
            criteria["found_index"] = target.found_index
        parent = self._desktop().window(handle=window.handle)
        return parent.child_window(**criteria)

    def find_control(self, window: Any, target: DesktopTarget, timeout: float, state: str = "exists visible") -> Any:
        spec = self._control_spec(window, target)
        spec.wait(state, timeout=timeout)
        return spec.wrapper_object()

    def _point(self, spec: WindowSpec, target: DesktopTarget, ctx: ActionContext) -> tuple[int, int]:
        kind = target.kind
        if kind == "absolute":
            return int(target.x), int(target.y)  # type: ignore[arg-type]
        window = self.find_window(spec, ctx.timeout, require=kind in ("uia", "relative"))
        if kind == "relative":
            rect = window.rectangle()
            return rect.left + int(target.rel_x), rect.top + int(target.rel_y)  # type: ignore[arg-type]
        if kind == "image":
            region = None
            if window is not None:
                r = window.rectangle()
                region = (r.left, r.top, r.width(), r.height())
            match = self.images.wait(self.resolve_path(target.image), confidence=target.confidence,
                                     timeout=ctx.timeout, region=region)
            assert match is not None
            return match.center
        control = self.find_control(window, target, ctx.timeout, "exists visible enabled")
        rect = control.rectangle()
        if rect.width() <= 0 or rect.height() <= 0:
            raise TargetNotFoundError(f"control {target.describe()} has an empty bounding rectangle")
        center = rect.mid_point()
        return int(center.x), int(center.y)

    def _activate(self, window: Any) -> None:
        try:
            if window.is_minimized():
                window.restore()
            window.set_focus()
        except Exception as exc:  # noqa: BLE001
            raise AutomationError(f"could not activate window '{window.window_text()}': {exc}") from exc

    def _click(self, action: Any, ctx: ActionContext, count: int) -> None:
        x, y = self._point(action, action.target, ctx)
        if self.current is not None and action.target.kind != "absolute":
            self._activate(self.current)
        self.mouse.move_to(x, y)
        ctx.wait_for_effect()
        self.mouse.click(action.button, count)

    # ------------------------------------------------------------------ actions
    def do_launch(self, action: Any, ctx: ActionContext) -> None:
        command = [action.executable, *action.args]
        cwd = action.cwd or None
        try:
            process = subprocess.Popen(command, cwd=cwd)  # noqa: S603 - argument list, no shell
        except OSError as exc:
            raise AutomationError(f"could not start {action.executable}: {exc}") from exc
        self.owned_processes.append(process)
        log.info("Launched %s (pid %d)", Path(action.executable).name, process.pid)
        if action.wait_for_window:
            spec = action if action.has_window() else WindowSpec(process_id=process.pid)
            window = self.find_window(spec, ctx.timeout)
            self.owned_windows.append(int(window.handle))
            self._desktop().window(handle=window.handle).wait("ready", timeout=ctx.timeout)

    def do_connect(self, action: Any, ctx: ActionContext) -> None:
        if action.path:
            from pywinauto import Application

            app = Application(backend=self.settings.desktop.backend).connect(path=action.path, timeout=ctx.timeout)
            self.current = app.top_window().wrapper_object()
        else:
            self.find_window(action, ctx.timeout)
        log.info("Connected to window '%s'", self.current.window_text())

    def do_activate(self, action: Any, ctx: ActionContext) -> None:
        self._activate(self.find_window(action, ctx.timeout))

    def do_maximize(self, action: Any, ctx: ActionContext) -> None:
        window = self.find_window(action, ctx.timeout)
        window.maximize()
        self.clock.sleep(0.3)

    def do_click(self, action: Any, ctx: ActionContext) -> None:
        self._click(action, ctx, 1)

    def do_double_click(self, action: Any, ctx: ActionContext) -> None:
        self._click(action, ctx, 2)

    def do_type(self, action: Any, ctx: ActionContext) -> None:
        if action.target is not None:
            x, y = self._point(action, action.target, ctx)
            self.mouse.move_to(x, y)
            ctx.wait_for_effect()
            self.mouse.click("left", 1)
            self.clock.sleep(0.1)
        else:
            if action.has_window():
                self._activate(self.find_window(action, ctx.timeout))
            ctx.wait_for_effect()
        self.keyboard.type_text(action.text, action.delay_ms)

    def do_press(self, action: Any, ctx: ActionContext) -> None:
        if action.has_window():
            self._activate(self.find_window(action, ctx.timeout))
        ctx.wait_for_effect()
        self.keyboard.press(action.keys, action.presses)

    def do_wait_for(self, action: Any, ctx: ActionContext) -> None:
        state_map = {"exists": "exists", "visible": "exists visible", "enabled": "exists enabled", "ready": "ready"}
        if action.target is None:
            if action.state == "gone":
                spec = self._desktop().window(**self._window_criteria(action))
                spec.wait_not("exists", timeout=ctx.timeout)
                return
            window = self.find_window(action, ctx.timeout)
            if action.state != "exists":
                self._desktop().window(handle=window.handle).wait(state_map[action.state], timeout=ctx.timeout)
            return
        if action.target.kind == "image":
            self.images.wait(self.resolve_path(action.target.image), confidence=action.target.confidence,
                             timeout=ctx.timeout, state="disappear" if action.state == "gone" else "appear")
            return
        window = self.find_window(action, ctx.timeout)
        spec = self._control_spec(window, action.target)
        if action.state == "gone":
            spec.wait_not("exists", timeout=ctx.timeout)
        else:
            spec.wait(state_map[action.state], timeout=ctx.timeout)

    @staticmethod
    def _text(control: Any) -> str:
        for getter in ("get_value", "window_text"):
            try:
                value = getattr(control, getter)()
                if value is not None:
                    return str(value)
            except Exception:  # noqa: BLE001 - not all controls support all patterns
                continue
        return ""

    def do_assert(self, action: Any, ctx: ActionContext) -> None:
        window = self.find_window(action, ctx.timeout, require=action.exists is not False)
        if action.target is None:
            subject = window
            exists = window is not None
        else:
            spec = self._control_spec(window, action.target) if window is not None else None
            exists = spec is not None and spec.exists(timeout=ctx.timeout if action.exists is not False else 0.5)
            subject = spec.wrapper_object() if exists else None
        problems = []
        if action.exists is not None and exists != action.exists:
            problems.append(f"exists is {exists}, expected {action.exists}")
        if subject is not None:
            if action.visible is not None and bool(subject.is_visible()) != action.visible:
                problems.append(f"visible is {subject.is_visible()}, expected {action.visible}")
            if action.enabled is not None and bool(subject.is_enabled()) != action.enabled:
                problems.append(f"enabled is {subject.is_enabled()}, expected {action.enabled}")
            text = self._text(subject)
            if action.text is not None and text != action.text:
                problems.append(f"text is {text!r}, expected {action.text!r}")
            if action.contains_text is not None and action.contains_text not in text:
                problems.append(f"text {text!r} does not contain {action.contains_text!r}")
        elif any(v is not None for v in (action.visible, action.enabled, action.text, action.contains_text)):
            problems.append("element does not exist")
        if problems:
            raise AssertionFailed(f"{action.summary()}: " + "; ".join(problems))

    def do_close(self, action: Any, ctx: ActionContext) -> None:
        window = self.find_window(action, ctx.timeout)
        pid = window.process_id()
        handle = int(window.handle)
        window.close()
        deadline = self.clock.now() + min(ctx.timeout, 10)
        while self.clock.now() < deadline and self._alive(window):
            self.clock.sleep(0.25)
        if self._alive(window):
            if not action.force:
                raise AutomationError(f"window '{window.window_text()}' did not close (set force: true to terminate)")
            log.warning("Terminating process %d", pid)
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, check=False)  # noqa: S603,S607
        if handle in self.owned_windows:
            self.owned_windows.remove(handle)
        if self.current is window:
            self.current = None

    # ------------------------------------------------------------------ cleanup
    def close_owned(self) -> None:
        """Close windows/processes launched by this run (never foreign applications)."""
        from pywinauto import Desktop

        for handle in list(self.owned_windows):
            try:
                window = Desktop(backend=self.settings.desktop.backend).window(handle=handle)
                if window.exists(timeout=0):
                    window.wrapper_object().close()
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not close owned window %s: %s", handle, exc)
        self.owned_windows.clear()
        for process in self.owned_processes:
            if process.poll() is None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    log.warning("Terminating owned process %d", process.pid)
                    process.terminate()
        self.owned_processes.clear()

