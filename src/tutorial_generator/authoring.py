"""Authoring tools: mouse/desktop/browser inspectors and image capture."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.live import Live
from rich.table import Table

from tutorial_generator.exceptions import EnvironmentProblem
from tutorial_generator.utils import win32

__all__ = ["inspect_mouse", "inspect_desktop", "inspect_browser", "capture_image", "mouse_snapshot"]


def _require_windows() -> None:
    if not win32.IS_WINDOWS:
        raise EnvironmentProblem("this inspector requires Windows")


def mouse_snapshot() -> dict[str, Any]:
    x, y = win32.get_cursor_pos()
    monitor = win32.monitor_for_point(x, y)
    hwnd = win32.foreground_window()
    info: dict[str, Any] = {"x": x, "y": y}
    if monitor:
        info.update(monitor=monitor.index, monitor_rect=monitor.rect, scale=monitor.scale,
                    monitor_x=x - monitor.rect.left, monitor_y=y - monitor.rect.top)
    if hwnd:
        rect = win32.window_rect(hwnd)
        info.update(window_title=win32.window_text(hwnd), window_class=win32.window_class(hwnd),
                    window_pid=win32.window_pid(hwnd), window_rect=rect,
                    rel_x=x - rect.left, rel_y=y - rect.top)
    return info


def _mouse_table(info: dict[str, Any]) -> Table:
    table = Table(title="Mouse inspector - Ctrl+C to stop", show_header=False)
    table.add_column("Property", style="cyan")
    table.add_column("Value")
    table.add_row("Screen position", f"x={info['x']}  y={info['y']}")
    if "monitor" in info:
        r = info["monitor_rect"]
        table.add_row("Monitor", f"#{info['monitor']}  {r.width}x{r.height} at ({r.left},{r.top})")
        table.add_row("Position on monitor", f"x={info['monitor_x']}  y={info['monitor_y']}")
        table.add_row("DPI scaling", f"{info['scale'] * 100:.0f}%")
    if "window_title" in info:
        r = info["window_rect"]
        table.add_row("Active window", f"{info['window_title']!r} (class {info['window_class']}, pid {info['window_pid']})")
        table.add_row("Window rectangle", f"({r.left},{r.top}) {r.width}x{r.height}")
        table.add_row("Relative to window", f"rel_x={info['rel_x']}  rel_y={info['rel_y']}")
        table.add_row(
            "YAML",
            f"target: {{ rel_x: {info['rel_x']}, rel_y: {info['rel_y']} }}   |   mouse.move x: {info['x']} y: {info['y']}",
        )
    return table


def inspect_mouse(console: Console, *, once: bool = False, interval: float = 0.1) -> None:
    _require_windows()
    win32.enable_dpi_awareness()
    if once:
        console.print(_mouse_table(mouse_snapshot()))
        return
    try:
        with Live(_mouse_table(mouse_snapshot()), console=console, refresh_per_second=12) as live:
            while True:
                time.sleep(interval)
                live.update(_mouse_table(mouse_snapshot()))
    except KeyboardInterrupt:
        console.print("Stopped.")


def _countdown(console: Console, seconds: int, what: str) -> None:
    for remaining in range(seconds, 0, -1):
        console.print(f"Hover over the {what}... capturing in {remaining}s", end="\r")
        time.sleep(1)
    console.print(" " * 60, end="\r")


def inspect_desktop(
    console: Console,
    *,
    delay: int = 3,
    window_title_regex: str | None = None,
    depth: int = 3,
    backend: str = "uia",
) -> None:
    """Show UI Automation properties of the control under the cursor, or dump a window tree."""
    _require_windows()
    win32.enable_dpi_awareness()
    from pywinauto import Desktop

    desktop = Desktop(backend=backend)
    if window_title_regex:
        window = desktop.window(title_re=window_title_regex)
        window.wait("exists", timeout=10)
        console.print(f"[bold]Control tree of window matching {window_title_regex!r} (depth {depth}):[/bold]")
        window.print_control_identifiers(depth=depth)
        return
    _countdown(console, delay, "control to inspect")
    x, y = win32.get_cursor_pos()
    element = desktop.from_point(x, y)
    info = element.element_info
    top = element.top_level_parent()
    rect = info.rectangle
    table = Table(title=f"UI Automation element at ({x}, {y})", show_header=False)
    table.add_column("Property", style="cyan")
    table.add_column("Value")
    rows = [
        ("Name", info.name),
        ("AutomationId", getattr(info, "automation_id", "")),
        ("ControlType", getattr(info, "control_type", "")),
        ("ClassName", info.class_name),
        ("Rectangle", f"({rect.left},{rect.top})-({rect.right},{rect.bottom})"),
        ("Enabled / Visible", f"{info.enabled} / {info.visible}"),
        ("Process ID", str(info.process_id)),
        ("Top-level window", top.window_text()),
    ]
    for key, value in rows:
        table.add_row(key, str(value))
    console.print(table)
    target_lines = []
    if getattr(info, "automation_id", ""):
        target_lines.append(f'    automation_id: "{info.automation_id}"')
    if getattr(info, "control_type", ""):
        target_lines.append(f'    control_type: "{info.control_type}"')
    if info.name and not getattr(info, "automation_id", ""):
        target_lines.append(f'    name: "{info.name}"')
    if not target_lines:
        top_rect = top.rectangle()
        target_lines.append(f"    rel_x: {x - top_rect.left}\n    rel_y: {y - top_rect.top}")
    console.print("[bold]Suggested YAML:[/bold]")
    console.print(
        "- action: desktop.click\n"
        f'  window_title_regex: "{_regex_escape(top.window_text())}"\n'
        "  target:\n" + "\n".join(target_lines)
    )
    console.print("Prefer automation_id; names change with the UI language.")


def _regex_escape(text: str) -> str:
    import re

    return re.escape(text).replace("\\ ", " ").replace('"', '\\"')


def inspect_browser(console: Console, *, url: str | None, mode: str = "codegen", engine: str = "chromium") -> int:
    """Open Playwright Codegen (records actions and suggests selectors) or the Playwright Inspector."""
    if mode == "codegen":
        command = [sys.executable, "-m", "playwright", "codegen", "--target", "python"]
        if engine != "chromium":
            command += ["--channel", engine]
        if url:
            command.append(url)
        console.print("Opening Playwright Codegen. Click elements in the browser; the inspector window shows "
                      "the generated locator for each interaction (prefer get_by_role / get_by_test_id).")
        console.print("Translate e.g. page.get_by_role(\"button\", name=\"Ny sag\") into:\n"
                      "  target:\n    role: button\n    name: \"Ny sag\"")
        return subprocess.call(command)  # noqa: S603 - fixed argument list
    from playwright.sync_api import sync_playwright

    console.print("Opening the Playwright Inspector. Use 'Pick locator' to hover elements and copy locators; "
                  "press 'Resume' (F8) or close the browser to finish.")
    with sync_playwright() as pw:
        kwargs: dict[str, Any] = {"headless": False, "args": ["--start-maximized"], "chromium_sandbox": True}
        if engine != "chromium":
            kwargs["channel"] = engine
        browser = pw.chromium.launch(**kwargs)
        page = browser.new_context(no_viewport=True).new_page()
        if url:
            page.goto(url)
        page.pause()
        browser.close()
    return 0


def capture_image(
    console: Console,
    output: Path,
    *,
    region: tuple[int, int, int, int] | None = None,
    delay: int = 3,
) -> Path:
    """Save a screen region as a template image (interactive selection if no region is given)."""
    _require_windows()
    win32.enable_dpi_awareness()
    import cv2

    from tutorial_generator.automation.image import ImageLocator, write_image

    if region is None:
        console.print(f"Prepare the screen; a full screenshot is taken in {delay}s. "
                      "Then drag a rectangle and press Enter (Esc cancels).")
        time.sleep(delay)
        screen, (ox, oy) = ImageLocator.grab(None)
        height, width = screen.shape[:2]
        scale = min(1.0, 1600 / width, 900 / height)
        preview = cv2.resize(screen, None, fx=scale, fy=scale) if scale < 1 else screen
        window = "Select region (Enter = save, Esc = cancel)"
        x, y, w, h = cv2.selectROI(window, preview, showCrosshair=True, fromCenter=False)
        cv2.destroyAllWindows()
        if w == 0 or h == 0:
            raise EnvironmentProblem("no region selected")
        x, y, w, h = (int(round(v / scale)) for v in (x, y, w, h))
        image = screen[y : y + h, x : x + w]
        region = (ox + x, oy + y, w, h)
    else:
        image, _ = ImageLocator.grab(region)
    write_image(output, image)
    console.print(f"Saved {output} ({region[2]}x{region[3]} px from screen position {region[0]},{region[1]})")
    console.print(f"- action: image.click\n  path: {output.as_posix()}\n  confidence: 0.9")
    return output
