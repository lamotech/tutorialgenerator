"""Browser automation with Playwright and physical (OS-level) pointer movement.

Recorded clicks do not use ``locator.click()``. Instead the element is located,
waited for (visible, enabled, stable), scrolled into view and measured; its
viewport coordinates are converted to physical screen pixels and the real cursor
is moved there and clicked, so the interaction is visible in the recording.

Coordinate conversion
---------------------
``physical = viewport_origin + css_px × devicePixelRatio``

The viewport origin is the screen position of Chromium's render widget
(``Chrome_RenderWidgetHostHWND``), found through Win32 by matching its client
size with ``innerWidth/innerHeight × devicePixelRatio``. This accounts for
browser chrome (tabs, address bar), window position, multiple monitors, Windows
DPI scaling and browser zoom (``devicePixelRatio`` includes both). If several
windows match, the page title is temporarily replaced by a unique token to
identify the right window. A JavaScript-based estimate is the last fallback.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from tutorial_generator.automation.keyboard import KeyboardController, to_playwright_combo
from tutorial_generator.automation.mouse import MouseController, ease
from tutorial_generator.exceptions import (
    AssertionFailed,
    AutomationError,
    SecurityViolation,
    TargetNotFoundError,
)
from tutorial_generator.models import (
    ActionBase,
    BrowserAssert,
    BrowserExpectationFields,
    BrowserTarget,
    Point,
    Settings,
)
from tutorial_generator.timeline import ActionContext
from tutorial_generator.utils import win32
from tutorial_generator.utils.logging import get_logger
from tutorial_generator.utils.timing import Clock
from tutorial_generator.validation import host_allowed

__all__ = ["BrowserController", "ScreenGeometry", "CHROME_ZOOM_LEVELS"]

log = get_logger("automation.browser")

CHROME_ZOOM_LEVELS = [25, 33, 50, 67, 75, 80, 90, 100, 110, 125, 150, 175, 200, 250, 300, 400, 500]

_GEOMETRY_JS = """() => ({
  dpr: window.devicePixelRatio, iw: window.innerWidth, ih: window.innerHeight,
  sx: window.screenX, sy: window.screenY, ow: window.outerWidth, oh: window.outerHeight
})"""

_HIT_TEST_JS = """(el, p) => {
  const hit = document.elementFromPoint(p[0], p[1]);
  return !!hit && (hit === el || el.contains(hit) || hit.contains(el)
    || (el.labels && Array.from(el.labels).some(l => l.contains(hit))));
}"""


@dataclass(frozen=True)
class ScreenGeometry:
    """Viewport origin on screen (physical px) and the CSS->physical scale."""

    left: float
    top: float
    scale: float

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        return int(round(self.left + x * self.scale)), int(round(self.top + y * self.scale))


class BrowserController:
    def __init__(
        self,
        settings: Settings,
        *,
        mouse: MouseController | None,
        keyboard: KeyboardController | None,
        clock: Clock,
        screenshots_dir: Path,
    ) -> None:
        self.settings = settings
        self.mouse = mouse
        self.keyboard = keyboard
        self.clock = clock
        self.screenshots_dir = screenshots_dir
        self._pw: Any = None
        self.browser: Any = None
        self.context: Any = None
        self.page: Any = None
        self.owned = False
        self._render_widgets: dict[int, tuple[int, int]] = {}  # id(page) -> (top hwnd, widget hwnd)
        self._blocked: list[str] = []
        # Tabs opened since the last browser.switch_tab, oldest first (for 'latest: true').
        self._new_pages: list[Any] = []
        self._synthetic_pos: tuple[float, float] = (0.0, 0.0)
        self._handlers: dict[str, Callable[[Any, ActionContext], None]] = {
            name: getattr(self, f"do_{name}") for name in (
                "launch", "connect", "goto", "click", "double_click", "hover", "type", "fill", "select", "press",
                "scroll", "wait_for", "wait_for_url", "switch_tab", "assert", "screenshot", "close",
            )
        }

    @property
    def physical(self) -> bool:
        return self.settings.browser.interaction == "physical"

    @property
    def is_open(self) -> bool:
        return self.context is not None

    # ------------------------------------------------------------------ dispatch
    def execute(self, action: ActionBase, ctx: ActionContext) -> None:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeout

        name = action.action.split(".", 1)[1]
        if name not in ("launch", "connect") and self.page is None:
            raise AutomationError(f"{action.action}: no browser page is open")
        try:
            self._handlers[name](action, ctx)
        except PlaywrightTimeout as exc:
            first = str(exc).splitlines()[0]
            raise TargetNotFoundError(f"{action.summary()}: timed out after {ctx.timeout:g}s ({first})") from exc
        except AssertionError as exc:  # raised by playwright.expect
            raise AssertionFailed(f"{action.summary()}: {str(exc).splitlines()[0]}") from exc
        except PlaywrightError as exc:
            raise AutomationError(f"{action.summary()}: {str(exc).splitlines()[0]}") from exc
        self._raise_if_blocked()

    def _raise_if_blocked(self) -> None:
        if self._blocked:
            blocked, self._blocked = self._blocked, []
            raise SecurityViolation(f"navigation to a host outside security.allowed_hosts was blocked: {blocked[0]}")

    def checkpoint(self) -> None:
        """Let Playwright process pending events, then report blocked navigations."""
        if self.page is not None and self.settings.security.allowed_hosts:
            self.page.wait_for_timeout(150)
        self._raise_if_blocked()

    # ------------------------------------------------------------------ lifecycle
    def _start_playwright(self) -> None:
        if self._pw is None:
            from playwright.sync_api import sync_playwright

            self._pw = sync_playwright().start()
            self._pw.selectors.set_test_id_attribute(self.settings.browser.test_id_attribute)

    def do_launch(self, action: Any, ctx: ActionContext) -> None:
        if self.context is not None:
            raise AutomationError("a browser is already open in this run")
        cfg = self.settings.browser
        self._start_playwright()
        engine = action.engine or cfg.engine
        args = list(cfg.args)
        headless = cfg.headless
        if not headless:
            if cfg.maximize:
                args.append("--start-maximized")
            elif cfg.window_size:
                args.append(f"--window-size={cfg.window_size[0]},{cfg.window_size[1]}")
            if cfg.window_position and not cfg.maximize:
                args.append(f"--window-position={cfg.window_position[0]},{cfg.window_position[1]}")
        launch_kwargs: dict[str, Any] = {
            "headless": headless,
            "args": args,
            "slow_mo": cfg.slow_mo,
            # Hide the "controlled by automated test software" info bar in recordings.
            "ignore_default_args": ["--enable-automation"],
            # Keep Chrome's sandbox on: Playwright otherwise passes --no-sandbox, which makes Chrome
            # show an "unsupported command-line flag" warning bar in the recording.
            "chromium_sandbox": True,
        }
        if engine != "chromium":
            launch_kwargs["channel"] = engine
        context_kwargs: dict[str, Any] = {"ignore_https_errors": cfg.ignore_https_errors}
        if cfg.locale:
            context_kwargs["locale"] = cfg.locale
        if headless:
            width, height = cfg.window_size or (self.settings.recording.width, self.settings.recording.height)
            context_kwargs["viewport"] = {"width": width, "height": height}
        else:
            context_kwargs["no_viewport"] = True
        chromium = self._pw.chromium
        if cfg.user_data_dir:
            self.context = chromium.launch_persistent_context(cfg.user_data_dir, **launch_kwargs, **context_kwargs)
            self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        else:
            self.browser = chromium.launch(**launch_kwargs)
            self.context = self.browser.new_context(**context_kwargs)
            self.page = self.context.new_page()
        self.owned = True
        self._configure_context()
        log.info("Launched %s (%s)", engine, "headless" if headless else "headed")
        if action.url:
            self._navigate(action.url, "load", ctx)

    def do_connect(self, action: Any, ctx: ActionContext) -> None:
        if self.context is not None:
            raise AutomationError("a browser is already open in this run")
        self._start_playwright()
        self.browser = self._pw.chromium.connect_over_cdp(action.cdp_url, timeout=ctx.timeout * 1000)
        if not self.browser.contexts:
            raise AutomationError(f"no browser context available at {action.cdp_url}")
        self.context = self.browser.contexts[0]
        pages = self.context.pages
        if action.page_url_contains:
            pages = [p for p in pages if action.page_url_contains in p.url]
        self.page = pages[0] if pages else self.context.new_page()
        self.owned = False
        self._configure_context()
        log.info("Connected to existing browser via CDP (%s)", action.cdp_url)

    def _configure_context(self) -> None:
        timeout_ms = self.settings.timing.default_timeout * 1000
        self.context.set_default_timeout(timeout_ms)
        security = self.settings.security
        if security.allowed_hosts:
            def _route(route: Any) -> None:
                request = route.request
                if request.is_navigation_request() and not host_allowed(
                    request.url, security.allowed_hosts, security.allow_file_urls
                ):
                    log.error("Blocked navigation to %s (not in security.allowed_hosts)", request.url)
                    self._blocked.append(request.url)
                    route.abort("blockedbyclient")
                else:
                    route.continue_()

            self.context.route("**/*", _route)
        self.context.on("page", self._on_new_page)
        set_hook = getattr(self.clock, "set_idle_hook", None)
        if set_hook is not None:
            set_hook(self._pump_events)

    def _pump_events(self, seconds: float) -> bool:
        """Wait while letting Playwright process requests and events (see Clock.set_idle_hook)."""
        page = self.page
        if page is None or page.is_closed():
            return False
        try:
            page.wait_for_timeout(seconds * 1000)
        except Exception:
            if page.is_closed():  # the tab was closed during the wait: sleep normally instead
                return False
            raise
        return True

    def _on_new_page(self, page: Any) -> None:
        log.info("New browser tab opened: %s", page.url or "about:blank")
        self._new_pages.append(page)

    def do_close(self, action: Any, ctx: ActionContext) -> None:
        self.close()

    def close(self) -> None:
        """Close the browser if this run launched it; otherwise only disconnect."""
        set_hook = getattr(self.clock, "set_idle_hook", None)
        if set_hook is not None:
            set_hook(None)
        try:
            if self.owned:
                if self.context is not None:
                    self.context.close()
                if self.browser is not None:
                    self.browser.close()
        finally:
            self.context = self.browser = self.page = None
            self._render_widgets.clear()
            if self._pw is not None:
                self._pw.stop()
                self._pw = None

    # ------------------------------------------------------------------ locating
    def locator(self, target: BrowserTarget, page: Any = None) -> Any:
        page = page or self.page
        scope: Any = page
        frames = [target.frame] if isinstance(target.frame, str) else (target.frame or [])
        for frame in frames:
            scope = scope.frame_locator(frame)
        exact = target.exact or None
        if target.selector is not None:
            loc = scope.locator(target.selector)
        elif target.css is not None:
            loc = scope.locator(f"css={target.css}")
        elif target.xpath is not None:
            loc = scope.locator(f"xpath={target.xpath}")
        elif target.role is not None:
            kwargs: dict[str, Any] = {}
            if target.name is not None:
                kwargs["name"] = target.name
                if exact:
                    kwargs["exact"] = True
            loc = scope.get_by_role(target.role, **kwargs)
        elif target.text is not None:
            loc = scope.get_by_text(target.text, exact=exact)
        elif target.test_id is not None:
            loc = scope.get_by_test_id(target.test_id)
        elif target.label is not None:
            loc = scope.get_by_label(target.label, exact=exact)
        elif target.placeholder is not None:
            loc = scope.get_by_placeholder(target.placeholder, exact=exact)
        elif target.alt_text is not None:
            loc = scope.get_by_alt_text(target.alt_text, exact=exact)
        else:
            loc = scope.get_by_title(target.title, exact=exact)
        if target.has_text is not None:
            loc = loc.filter(has_text=target.has_text)
        if target.nth is not None:
            loc = loc.last if target.nth == -1 else loc.nth(target.nth)
        return loc

    def _target_of(self, action: Any) -> BrowserTarget:
        target = action.resolved_target()
        if target is None:
            raise AutomationError(f"{action.action} requires an element")
        return target

    def _ready(self, loc: Any, ctx: ActionContext, *, enabled: bool = True) -> dict[str, float]:
        """Wait until visible (and enabled), scroll into view and return a stable bounding box."""
        timeout_ms = ctx.timeout * 1000
        loc.wait_for(state="visible", timeout=timeout_ms)
        deadline = self.clock.now() + ctx.timeout
        if enabled:
            while not loc.is_enabled():
                if self.clock.now() > deadline:
                    raise TargetNotFoundError("element is visible but stays disabled")
                self.clock.sleep(0.1)
        loc.scroll_into_view_if_needed(timeout=timeout_ms)
        return self._stable_box(loc)

    def _stable_box(self, loc: Any) -> dict[str, float]:
        deadline = self.clock.now() + self.settings.browser.stability_timeout
        previous = loc.bounding_box()
        while True:
            self.clock.sleep(0.05)
            current = loc.bounding_box()
            if current is None:
                raise TargetNotFoundError("element has no bounding box (not rendered)")
            if previous is not None and all(abs(current[k] - previous[k]) < 1.0 for k in ("x", "y", "width", "height")):
                return current
            if self.clock.now() > deadline:
                log.debug("Element still moving after %.1fs; using last position", self.settings.browser.stability_timeout)
                return current
            previous = current

    def _point_in_box(self, box: dict[str, float], position: Point | None) -> tuple[float, float]:
        """The viewport point to aim at: the centre of the element's *visible* part.

        An element taller than the window (e.g. a side panel) has its centre below the
        window; aiming there would push the cursor to the screen edge and show the
        taskbar. The point is always kept inside the viewport.
        """
        iw, ih = self.page.evaluate("[innerWidth, innerHeight]")
        margin = 8.0
        if position is not None:
            x, y = box["x"] + position.x, box["y"] + position.y
        else:
            left, right = max(box["x"], margin), min(box["x"] + box["width"], iw - margin)
            top, bottom = max(box["y"], margin), min(box["y"] + box["height"], ih - margin)
            if right > left and bottom > top:
                x, y = (left + right) / 2, (top + bottom) / 2
            else:
                x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        clamped = (min(max(x, margin), iw - margin), min(max(y, margin), ih - margin))
        if clamped != (x, y):
            log.info("Pointer target (%.0f, %.0f) is outside the window; using (%.0f, %.0f)", x, y, *clamped)
        return clamped

    # ------------------------------------------------------------------ geometry
    def geometry(self, page: Any = None) -> ScreenGeometry:
        page = page or self.page
        info = page.evaluate(_GEOMETRY_JS)
        dpr = float(info["dpr"])
        expected = (round(info["iw"] * dpr), round(info["ih"] * dpr))
        if win32.IS_WINDOWS:
            rect = self._render_widget_rect(page, expected)
            if rect is not None:
                return ScreenGeometry(rect.left, rect.top, dpr)
        log.warning("Could not locate the browser render widget; estimating viewport position from JavaScript")
        border = max(0.0, (info["ow"] - info["iw"]) / 2)
        left = (info["sx"] + border) * dpr
        top = (info["sy"] + info["oh"] - info["ih"] - border) * dpr
        return ScreenGeometry(left, top, dpr)

    def _render_widget_rect(self, page: Any, expected: tuple[int, int]) -> win32.Rect | None:
        def matches(rect: win32.Rect) -> bool:
            return abs(rect.width - expected[0]) <= 3 and abs(rect.height - expected[1]) <= 3

        cached = self._render_widgets.get(id(page))
        if cached and win32.is_window(cached[1]) and win32.is_window_visible(cached[1]):
            rect = win32.client_rect_on_screen(cached[1])
            if matches(rect):
                return rect
        candidates = self._render_widget_candidates(matches)
        if len(candidates) > 1:
            foreground = win32.foreground_window()
            focused = [c for c in candidates if c[0] == foreground]
            candidates = focused if len(focused) == 1 else self._identify_by_title(page, candidates)
        if len(candidates) != 1:
            return None
        top, widget, rect = candidates[0]
        self._render_widgets[id(page)] = (top, widget)
        return rect

    @staticmethod
    def _render_widget_candidates(matches: Callable[[win32.Rect], bool]) -> list[tuple[int, int, win32.Rect]]:
        found = []
        for top in win32.enum_top_windows():
            if win32.window_class(top) != "Chrome_WidgetWin_1":
                continue
            for child in win32.enum_child_windows(top):
                if win32.window_class(child) == "Chrome_RenderWidgetHostHWND" and win32.is_window_visible(child):
                    rect = win32.client_rect_on_screen(child)
                    if matches(rect):
                        found.append((top, child, rect))
        return found

    def _identify_by_title(self, page: Any, candidates: list[tuple[int, int, win32.Rect]]) -> list[tuple[int, int, win32.Rect]]:
        token = f"tg-{uuid.uuid4().hex[:12]}"
        original = page.evaluate("t => { const o = document.title; document.title = t; return o; }", token)
        try:
            for _ in range(20):
                titled = [c for c in candidates if token in win32.window_text(c[0])]
                if titled:
                    return titled[:1]
                self.clock.sleep(0.05)
            return []
        finally:
            page.evaluate("t => { document.title = t; }", original)

    def _activate_window(self) -> None:
        self.page.bring_to_front()
        if not (self.physical and win32.IS_WINDOWS):
            return
        cached = self._render_widgets.get(id(self.page))
        if cached is None:
            self.geometry()
            cached = self._render_widgets.get(id(self.page))
        if cached and win32.foreground_window() != cached[0]:
            win32.set_foreground_window(cached[0])

    # ------------------------------------------------------------------ pointer primitives
    def _move_to_element(self, loc: Any, box: dict[str, float], position: Point | None, target: BrowserTarget) -> tuple[float, float]:
        """Move the pointer to the element; returns the viewport point."""
        vx, vy = self._point_in_box(box, position)
        if self.physical:
            if self.mouse is None:
                raise AutomationError("physical interaction requires a mouse controller")
            self._activate_window()
            geometry = self.geometry()
            sx, sy = geometry.to_screen(vx, vy)
            self.mouse.move_to(sx, sy)
            # Layout may shift while the cursor travels: re-measure and correct.
            new_box = loc.bounding_box()
            if new_box and (abs(new_box["x"] - box["x"]) > 2 or abs(new_box["y"] - box["y"]) > 2):
                vx, vy = self._point_in_box(new_box, position)
                sx, sy = self.geometry().to_screen(vx, vy)
                self.mouse.move_to(sx, sy, duration=0.15)
        else:
            self._synthetic_move(vx, vy, self.settings.mouse.movement_duration)
        if target.frame is None:
            try:
                if not loc.evaluate(_HIT_TEST_JS, [vx, vy]):
                    log.warning("Element %s may be covered by another element at the click point", target.describe())
            except Exception as exc:  # noqa: BLE001 - informational only
                log.debug("Hit test failed: %s", exc)
        return vx, vy

    def _synthetic_move(self, x: float, y: float, duration: float) -> None:
        x0, y0 = self._synthetic_pos
        steps = max(1, int(duration * 60))
        start = self.clock.now()
        style = self.settings.mouse.movement_style
        for i in range(1, steps + 1):
            p = ease(style, i / steps)
            self.clock.sleep_until(start + duration * i / steps)
            self.page.mouse.move(x0 + (x - x0) * p, y0 + (y - y0) * p)
        self._synthetic_pos = (x, y)

    def _click_here(self, vx: float, vy: float, button: str, count: int) -> None:
        if self.physical:
            assert self.mouse is not None
            self.mouse.click(button, count)
        elif count == 2:
            self.page.mouse.dblclick(vx, vy, button=button)
        else:
            self.page.mouse.click(vx, vy, button=button)

    def _pointer_click(self, loc: Any, target: BrowserTarget, ctx: ActionContext | None, *,
                       position: Point | None = None, button: str = "left", count: int = 1) -> None:
        box = self._ready(loc, ctx) if ctx else self._ready_default(loc)
        vx, vy = self._move_to_element(loc, box, position, target)
        if ctx is not None:
            ctx.wait_for_effect()
        self._click_here(vx, vy, button, count)

    def _ready_default(self, loc: Any) -> dict[str, float]:
        ctx = ActionContext(self.clock, self.settings.timing.default_timeout, "steps")
        return self._ready(loc, ctx)

    # ------------------------------------------------------------------ actions
    def _navigate(self, url: str, wait_until: str, ctx: ActionContext) -> None:
        security = self.settings.security
        if not host_allowed(url, security.allowed_hosts, security.allow_file_urls):
            raise SecurityViolation(f"navigation to '{url}' is not allowed by security.allowed_hosts")
        self.page.goto(url, wait_until=wait_until, timeout=ctx.timeout * 1000)
        self._apply_zoom()

    def do_goto(self, action: Any, ctx: ActionContext) -> None:
        self._navigate(action.url, action.wait_until, ctx)

    def do_click(self, action: Any, ctx: ActionContext) -> None:
        target = self._target_of(action)
        loc = self.locator(target)
        self._pointer_click(loc, target, ctx, position=action.position, button=action.button)
        if action.expect is not None:
            self.check_expectation(action.expect, action.expect.resolved_target() or target,
                                   action.expect.timeout or ctx.timeout)

    def do_double_click(self, action: Any, ctx: ActionContext) -> None:
        target = self._target_of(action)
        loc = self.locator(target)
        self._pointer_click(loc, target, ctx, position=action.position, button=action.button, count=2)
        if action.expect is not None:
            self.check_expectation(action.expect, action.expect.resolved_target() or target,
                                   action.expect.timeout or ctx.timeout)

    def do_hover(self, action: Any, ctx: ActionContext) -> None:
        target = self._target_of(action)
        loc = self.locator(target)
        box = self._ready(loc, ctx, enabled=False)
        self._move_to_element(loc, box, action.position, target)
        ctx.wait_for_effect()

    def do_type(self, action: Any, ctx: ActionContext) -> None:
        target = self._target_of(action)
        loc = self.locator(target)
        if action.click:
            self._pointer_click(loc, target, ctx)
            # Let the app settle after the click (focus handling, re-rendering), then make sure the
            # field really has focus: otherwise the first keystrokes can be lost.
            self.clock.sleep(self.settings.keyboard.click_settle)
            if not loc.evaluate("e => e === document.activeElement || e.contains(document.activeElement)"):
                log.info("%s lost focus after the click; focusing it again", target.describe())
                loc.focus()
        else:
            self._ready(loc, ctx)
            loc.focus()
            ctx.wait_for_effect()
        if action.clear:
            loc.fill("")
        delay_ms = action.delay_ms if action.delay_ms is not None else self.settings.keyboard.typing_delay_ms
        if self.settings.browser.typing == "os" and self.physical:
            if self.keyboard is None:
                raise AutomationError("OS typing requires a keyboard controller")
            self.keyboard.type_text(action.text, delay_ms)
            return
        jitter = self.settings.keyboard.jitter
        import random

        rng = random.Random(len(action.text))
        for index, char in enumerate(action.text):
            if char == "\n":
                self.page.keyboard.press("Enter")
            else:
                self.page.keyboard.type(char)
            if index < len(action.text) - 1 and delay_ms:
                self.clock.sleep(delay_ms / 1000 * (1 + rng.uniform(-jitter, jitter)))

    def do_fill(self, action: Any, ctx: ActionContext) -> None:
        loc = self.locator(self._target_of(action))
        self._ready(loc, ctx)
        loc.fill(action.value, timeout=ctx.timeout * 1000)

    def do_select(self, action: Any, ctx: ActionContext) -> None:
        target = self._target_of(action)
        loc = self.locator(target)
        box = self._ready(loc, ctx)
        tag = loc.evaluate("el => el.tagName.toLowerCase()")
        if tag == "select" and action.option is None:
            # Native <select>: OS-drawn popups are not reliably automatable, so the cursor moves to
            # the control (visible), the click is highlighted, and the value is selected via the DOM.
            self._move_to_element(loc, box, None, target)
            ctx.wait_for_effect()
            if self.physical and self.mouse is not None:
                self.mouse.highlight()
            if action.index is not None:
                selected = loc.select_option(index=action.index, timeout=ctx.timeout * 1000)
            elif action.label is not None:
                selected = loc.select_option(label=action.label, timeout=ctx.timeout * 1000)
            else:
                selected = loc.select_option(action.value, timeout=ctx.timeout * 1000)
            if not selected:
                raise AutomationError(f"no option matched in {target.describe()}")
            return
        # Custom dropdown: open it, then click the option.
        vx, vy = self._move_to_element(loc, box, None, target)
        ctx.wait_for_effect()
        self._click_here(vx, vy, "left", 1)
        option_target = action.option
        if option_target is None:
            text = action.label or action.value
            if text is None:
                raise AutomationError("custom dropdowns need 'value', 'label' or 'option'")
            option_target = BrowserTarget(role="option", name=text, exact=True)
            option_loc = self.locator(option_target)
            try:
                option_loc.wait_for(state="visible", timeout=min(ctx.timeout, 5) * 1000)
            except Exception:  # noqa: BLE001 - fall back to visible text
                option_target = BrowserTarget(text=text, exact=True)
        option_loc = self.locator(option_target)
        self.clock.sleep(0.2)
        self._pointer_click(option_loc, option_target, None)

    def do_press(self, action: Any, ctx: ActionContext) -> None:
        combo = to_playwright_combo(action.keys)
        target = action.resolved_target()
        for i in range(action.presses):
            if target is not None:
                self.locator(target).press(combo, timeout=ctx.timeout * 1000)
            else:
                self.page.keyboard.press(combo)
            if i < action.presses - 1:
                self.clock.sleep(0.08)
        ctx.effect_time = self.clock.now()

    def do_scroll(self, action: Any, ctx: ActionContext) -> None:
        target = action.resolved_target()
        if target is not None and action.into_view:
            self._scroll_into_view_smoothly(action, target, ctx)
            return
        if target is not None:
            loc = self.locator(target)
            box = self._ready(loc, ctx, enabled=False)
            vx, vy = self._move_to_element(loc, box, None, target)
        else:
            info = self.page.evaluate(_GEOMETRY_JS)
            vx, vy = info["iw"] / 2, info["ih"] / 2
            if self.physical and self.mouse is not None:
                self._activate_window()
                self.mouse.move_to(*self.geometry().to_screen(vx, vy))
            else:
                self._synthetic_move(vx, vy, self.settings.mouse.movement_duration)
        ctx.wait_for_effect()
        if self.physical and self.mouse is not None:
            # Chromium scrolls ~100 CSS px per wheel notch; Win32 WHEEL is positive upwards.
            if action.delta_y:
                self.mouse.scroll(-action.delta_y / 100.0, duration=action.duration)
            if action.delta_x:
                self.mouse.scroll(action.delta_x / 100.0, horizontal=True, duration=action.duration)
            return
        steps = max(1, int(action.duration * 30))
        start = self.clock.now()
        for i in range(steps):
            self.clock.sleep_until(start + i * action.duration / steps)
            self.page.mouse.wheel(action.delta_x / steps, action.delta_y / steps)

    def _scroll_into_view_smoothly(self, action: Any, target: BrowserTarget, ctx: ActionContext) -> None:
        """Wheel-scroll (visible in the recording) just far enough to show the element.

        The wheel is turned over the element's column in the middle of the viewport, so the
        element's own scroll container scrolls. Falls back to an instant scroll if the wheel
        did not bring the element into view (e.g. the point is over another scroll area).
        """
        loc = self.locator(target)
        loc.wait_for(state="attached", timeout=ctx.timeout * 1000)
        margin = 40.0
        box = loc.bounding_box()
        info = self.page.evaluate(_GEOMETRY_JS)
        iw, ih = info["iw"], info["ih"]
        if box is None:
            raise TargetNotFoundError(f"{target.describe()} has no size (hidden?)")
        top, bottom = box["y"], box["y"] + box["height"]
        if top >= margin and bottom <= ih - margin:
            ctx.wait_for_effect()
            return  # already fully visible
        if bottom > ih - margin and box["height"] <= ih - 2 * margin:
            delta = bottom - (ih - margin)  # bring the bottom edge into view
        else:
            delta = top - margin  # element above the viewport, or taller than it: align its top
        vx = min(max(box["x"] + box["width"] / 2, 1), iw - 1)
        vy = ih / 2
        if self.physical and self.mouse is not None:
            self._activate_window()
            self.mouse.move_to(*self.geometry().to_screen(vx, vy))
        else:
            self._synthetic_move(vx, vy, self.settings.mouse.movement_duration)
        ctx.wait_for_effect()
        if self.physical and self.mouse is not None:
            self.mouse.scroll(-delta / 100.0, duration=action.duration)  # ~100 CSS px per notch
        else:
            steps = max(1, int(action.duration * 30))
            start = self.clock.now()
            for i in range(steps):
                self.clock.sleep_until(start + i * action.duration / steps)
                self.page.mouse.wheel(0, delta / steps)
        self.page.wait_for_timeout(300)  # let smooth scrolling settle
        after = loc.bounding_box()
        if after is None or after["y"] < 0 or after["y"] + min(after["height"], ih) > ih:
            log.info("Wheel scrolling did not reveal %s; scrolling it into view directly", target.describe())
            loc.scroll_into_view_if_needed(timeout=ctx.timeout * 1000)

    def do_wait_for(self, action: Any, ctx: ActionContext) -> None:
        if action.load_state:
            self.page.wait_for_load_state(action.load_state, timeout=ctx.timeout * 1000)
        target = action.resolved_target()
        if target is None:
            return
        loc = self.locator(target)
        ms = ctx.timeout * 1000
        if target.nth is not None:
            loc.wait_for(state=action.state, timeout=ms)
            return
        # Without 'nth' a wait is not strict: lists usually match several elements.
        # visible/attached: any match is enough; hidden/detached: no match may be left.
        from playwright.sync_api import expect

        if action.state == "visible":
            loc.filter(visible=True).first.wait_for(state="visible", timeout=ms)
        elif action.state == "attached":
            loc.first.wait_for(state="attached", timeout=ms)
        elif action.state == "hidden":
            expect(loc.filter(visible=True)).to_have_count(0, timeout=ms)
        else:  # detached
            expect(loc).to_have_count(0, timeout=ms)

    def do_wait_for_url(self, action: Any, ctx: ActionContext) -> None:
        pattern: Any = action.url if action.url is not None else re.compile(action.url_regex)
        self.page.wait_for_url(pattern, timeout=ctx.timeout * 1000)

    def do_switch_tab(self, action: Any, ctx: ActionContext) -> None:
        deadline = self.clock.now() + (action.wait_timeout or 0)
        while True:
            pages = list(self.context.pages)
            page = None
            if action.latest:
                # The newest tab opened since the last switch. A click that opens a tab returns
                # before the browser reports the tab, so wait for it instead of taking the
                # newest existing tab (which would usually be the current one).
                fresh = [p for p in self._new_pages if not p.is_closed() and p is not self.page]
                if fresh:
                    page = fresh[-1]
                elif not action.wait_timeout and pages and pages[-1] is not self.page:
                    page = pages[-1]
            elif action.index is not None and -len(pages) <= action.index < len(pages):
                page = pages[action.index]
            elif action.url_contains is not None:
                page = next((p for p in pages if action.url_contains in p.url), None)
            elif action.title_contains is not None:
                page = next((p for p in pages if action.title_contains in p.title()), None)
            if page is not None or self.clock.now() >= deadline:
                break
            # Playwright's sync API only processes events (e.g. new tabs) inside its own calls.
            self.page.wait_for_timeout(200)
        if page is None:
            raise TargetNotFoundError(f"no browser tab matches {action.summary()} ({len(pages)} open)")
        page.wait_for_load_state("domcontentloaded", timeout=ctx.timeout * 1000)
        self.page = page
        self._new_pages.clear()
        page.bring_to_front()
        log.info("Switched to tab: %s", page.url)
        if self.physical and win32.IS_WINDOWS:
            self._activate_window()

    def do_assert(self, action: BrowserAssert, ctx: ActionContext) -> None:
        self.check_expectation(action, action.resolved_target(), ctx.timeout)

    def check_expectation(self, fields: BrowserExpectationFields, target: BrowserTarget | None, timeout: float) -> None:
        from playwright.sync_api import expect

        ms = timeout * 1000
        if fields.needs_element():
            if target is None:
                raise AutomationError("element conditions need a target")
            loc = self.locator(target)
            if fields.visible is True:
                expect(loc).to_be_visible(timeout=ms)
            elif fields.visible is False:
                expect(loc).to_be_hidden(timeout=ms)
            if fields.enabled is True:
                expect(loc).to_be_enabled(timeout=ms)
            elif fields.enabled is False:
                expect(loc).to_be_disabled(timeout=ms)
            if fields.checked is not None:
                expect(loc).to_be_checked(checked=fields.checked, timeout=ms)
            if fields.text is not None:
                expect(loc).to_have_text(fields.text, timeout=ms)
            if fields.contains_text is not None:
                expect(loc).to_contain_text(fields.contains_text, timeout=ms)
            if fields.value is not None:
                expect(loc).to_have_value(fields.value, timeout=ms)
            if fields.count is not None:
                expect(loc).to_have_count(fields.count, timeout=ms)
        if fields.url_contains is not None:
            expect(self.page).to_have_url(re.compile(re.escape(fields.url_contains)), timeout=ms)
        if fields.url_regex is not None:
            expect(self.page).to_have_url(re.compile(fields.url_regex), timeout=ms)
        if fields.title_contains is not None:
            expect(self.page).to_have_title(re.compile(re.escape(fields.title_contains)), timeout=ms)

    def do_screenshot(self, action: Any, ctx: ActionContext) -> None:
        self.screenshots_dir.mkdir(parents=True, exist_ok=True)
        name = action.path or f"screenshot-{len(list(self.screenshots_dir.glob('*.png'))) + 1:03d}.png"
        path = self.screenshots_dir / Path(name).name
        target = action.resolved_target()
        if target is not None:
            self.locator(target).screenshot(path=str(path), timeout=ctx.timeout * 1000)
        else:
            self.page.screenshot(path=str(path), full_page=action.full_page)
        log.info("Saved screenshot %s", path)

    # ------------------------------------------------------------------ zoom
    def _apply_zoom(self) -> None:
        zoom = self.settings.browser.zoom
        if zoom == 100 or self.page is None:
            return
        if not (self.physical and self.keyboard is not None and win32.IS_WINDOWS):
            log.warning("browser.zoom requires physical interaction on Windows; ignored")
            return
        if zoom not in CHROME_ZOOM_LEVELS:
            nearest = min(CHROME_ZOOM_LEVELS, key=lambda z: abs(z - zoom))
            log.warning("browser.zoom %d is not a Chromium zoom level; using %d", zoom, nearest)
            zoom = nearest
        self._activate_window()
        cached = self._render_widgets.get(id(self.page))
        monitor = win32.monitor_for_point(*win32.window_rect(cached[0]).center) if cached else None
        os_scale = monitor.scale if monitor else 1.0
        for _ in range(len(CHROME_ZOOM_LEVELS)):
            current = round(float(self.page.evaluate("devicePixelRatio")) / os_scale * 100)
            level = min(CHROME_ZOOM_LEVELS, key=lambda z: abs(z - current))
            if level == zoom:
                break
            # Numpad +/- work independently of the keyboard layout.
            self.keyboard.press(["ctrl", "add" if level < zoom else "subtract"])
            self.clock.sleep(0.25)
        self._render_widgets.pop(id(self.page), None)
