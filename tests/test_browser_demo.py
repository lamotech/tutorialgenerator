"""Runs the complete browser tutorial against the local test page.

The default variant is headless with Playwright-synthesized input, so it needs
only the Playwright Chromium build (skipped otherwise) and never touches the real
mouse. The physical variant moves the real cursor and is opt-in.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tutorial_generator.config import load_tutorial
from tutorial_generator.engine import EngineDependencies, RunMode, TutorialEngine


def _chromium_available() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            return Path(pw.chromium.executable_path).is_file()
    except Exception:  # noqa: BLE001
        return False


requires_chromium = pytest.mark.skipif(not _chromium_available(), reason="Playwright Chromium not installed")


@requires_chromium
def test_browser_demo_headless(project_root, test_overrides, drivers) -> None:
    overrides = {
        **test_overrides,
        "browser": {"headless": True, "interaction": "playwright"},
        "keyboard": {"typing_delay_ms": 5},
        "mouse": {"movement_duration": 0.05},
        "timing": {"initial_delay": 0, "final_delay": 0, "default_step_delay": 0, "default_action_delay": 0.05},
    }
    resolved = load_tutorial(project_root / "tutorials/examples/browser-demo.yaml", project_root, cli_overrides=overrides)
    deps = EngineDependencies(drivers=drivers, use_lock=False, emergency_stop=False, diagnostics_screenshots=False)
    result = TutorialEngine(resolved, deps).run(RunMode.PREVIEW)
    assert result.status == "success", result.report["errors"]
    assert result.report["steps_completed"] == len(resolved.tutorial.steps)
    assert result.report["actions_completed"] == len(resolved.tutorial.all_actions())


@requires_chromium
def test_allowed_hosts_block_navigation_at_runtime(write_tutorial, project_root, test_overrides, drivers) -> None:
    page = "data:text/html,<a id='out' href='https://example.org/'>Ud</a>"
    data = {
        "version": 1, "id": "blocked", "title": "Blocked",
        "browser": {"headless": True, "interaction": "playwright"},
        "mouse": {"movement_duration": 0.05},
        "security": {"allowed_hosts": ["localhost"]},
        "setup": [{"action": "browser.launch"}, {"action": "browser.goto", "url": page}],
        "steps": [{"id": "s", "narration": "Hej.", "actions": [{"action": "browser.click", "selector": "#out"}]}],
    }
    resolved = load_tutorial(write_tutorial(data), project_root, cli_overrides=test_overrides)
    deps = EngineDependencies(drivers=drivers, use_lock=False, emergency_stop=False, diagnostics_screenshots=False)
    result = TutorialEngine(resolved, deps).run(RunMode.PREVIEW)
    assert result.status == "failed"
    assert "blocked" in result.report["errors"][0] and "example.org" in result.report["errors"][0]


@pytest.mark.integration
@pytest.mark.browser
@pytest.mark.desktop
def test_browser_demo_physical(project_root, tmp_path) -> None:
    """Moves the real mouse in a headed browser (opt-in: --integration browser,desktop)."""
    overrides = {
        "speech": {"provider": "mock", "cache_dir": str(tmp_path / "cache")},
        "output": {"directory": str(tmp_path / "out"), "diagnostics_directory": str(tmp_path / "diag")},
    }
    resolved = load_tutorial(project_root / "tutorials/examples/browser-demo.yaml", project_root, cli_overrides=overrides)
    result = TutorialEngine(resolved, EngineDependencies(use_lock=True)).run(RunMode.PREVIEW)
    assert result.status == "success", result.report["errors"]


@requires_chromium
def test_switch_tab_latest_waits_for_a_tab_opened_late(write_tutorial, project_root, test_overrides, drivers) -> None:
    """Like OpenCase's PDF view: the click returns before the new tab exists."""
    page = ("data:text/html,<button id='open' onclick=\"setTimeout(() => { const w = window.open('about:blank');"
            " w.document.write('<title>Ny fane</title><h1 id=pdf>PDF</h1>'); }, 800)\">Åbn</button>")
    data = {
        "version": 1, "id": "late-tab", "title": "Late tab",
        "browser": {"headless": True, "interaction": "playwright"},
        "mouse": {"movement_duration": 0.05},
        "setup": [{"action": "browser.launch"}, {"action": "browser.goto", "url": page}],
        "steps": [{"id": "s", "narration": "Hej.", "actions": [
            {"action": "browser.click", "selector": "#open"},
            {"action": "browser.switch_tab", "latest": True, "wait_timeout": 5},
            {"action": "browser.assert", "target": {"css": "#pdf"}, "visible": True, "timeout": 2},
        ]}],
    }
    resolved = load_tutorial(write_tutorial(data), project_root, cli_overrides=test_overrides)
    deps = EngineDependencies(drivers=drivers, use_lock=False, emergency_stop=False, diagnostics_screenshots=False)
    result = TutorialEngine(resolved, deps).run(RunMode.PREVIEW)
    assert result.status == "success", result.report["errors"]



@requires_chromium
def test_scroll_into_view_scrolls_inner_container(write_tutorial, project_root, test_overrides, drivers) -> None:
    """Like OpenCase: the body does not scroll, an inner <main> does, and the target is below the fold.

    The page reports in its title whether wheel events were used and the list is fully visible.
    """
    script = ("let wheels=0; const m=document.getElementById('m'), l=document.getElementById('list');"
              "m.addEventListener('wheel', () => wheels++);"
              "m.addEventListener('scroll', () => { const r=l.getBoundingClientRect();"
              " const shown=r.top>=0 && r.bottom<=innerHeight;"
              " document.title = shown ? (wheels ? 'wheel-in-view' : 'jumped-in-view') : 'hidden'; });")
    page = ("data:text/html,<body style='margin:0;overflow:hidden'><title>start</title>"
            "<main id='m' style='height:100vh;overflow-y:auto'><div style='height:1500px'>Top</div>"
            "<div id='list' style='height:60px;background:gray'>Liste</div><div style='height:300px'></div></main>"
            f"<script>{script}</script>")
    data = {
        "version": 1, "id": "scroll", "title": "Scroll",
        "browser": {"headless": True, "interaction": "playwright"},
        "mouse": {"movement_duration": 0.05},
        "setup": [{"action": "browser.launch"}, {"action": "browser.goto", "url": page}],
        "steps": [{"id": "s", "narration": "Hej.", "actions": [
            {"action": "browser.scroll", "target": {"css": "#list"}, "into_view": True, "duration": 0.3},
            {"action": "browser.assert", "title_contains": "wheel-in-view", "timeout": 2},
        ]}],
    }
    resolved = load_tutorial(write_tutorial(data), project_root, cli_overrides=test_overrides)
    deps = EngineDependencies(drivers=drivers, use_lock=False, emergency_stop=False, diagnostics_screenshots=False)
    result = TutorialEngine(resolved, deps).run(RunMode.PREVIEW)
    assert result.status == "success", result.report["errors"]


@requires_chromium
def test_requests_are_answered_while_the_engine_waits(write_tutorial, project_root, test_overrides, drivers) -> None:
    """With allowed_hosts, every request is intercepted and needs Playwright to be pumped.

    A page that loads something while a step only waits (narration, wait_after) must not
    stall until the next browser action - this left Nextcloud Office blank.
    """
    import threading
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    arrivals: dict[str, float] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            arrivals[self.path] = time.monotonic()
            body = (b"<title>start</title><script>setTimeout(() => fetch('/late').then(() =>"
                    b" document.title = 'loaded'), 1500)</script>") if self.path == "/" else b"ok"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        data = {
            "version": 1, "id": "pump", "title": "Pump",
            "browser": {"headless": True, "interaction": "playwright"},
            "security": {"allowed_hosts": ["127.0.0.1"]},
            "setup": [{"action": "browser.launch"},
                      {"action": "browser.goto", "url": f"http://127.0.0.1:{server.server_port}/"}],
            "steps": [{"id": "wait", "narration": "Vi venter.", "wait_after": 2.5},
                      {"id": "check", "narration": "Tjek.", "actions": [
                          {"action": "browser.assert", "title_contains": "loaded", "timeout": 2}]}],
        }
        resolved = load_tutorial(write_tutorial(data), project_root, cli_overrides=test_overrides)
        deps = EngineDependencies(drivers=drivers, use_lock=False, emergency_stop=False, diagnostics_screenshots=False)
        result = TutorialEngine(resolved, deps).run(RunMode.PREVIEW)
    finally:
        server.shutdown()
    assert result.status == "success", result.report["errors"]
    # Fired 1.5 s after loading, in the middle of the 'wait' step; stalled it would arrive ~4 s.
    assert arrivals["/late"] - arrivals["/"] < 2.2, "the request stalled until the next browser action"


@requires_chromium
def test_wait_for_accepts_several_matches(write_tutorial, project_root, test_overrides, drivers) -> None:
    """A list matches many rows: waiting for it must not fail with a strict-mode violation."""
    page = ("data:text/html,<ul><li class='row'>A</li><li class='row'>B</li><li class='row'>C</li></ul>"
            "<p class='gone' style='display:none'>x</p><p class='gone' style='display:none'>y</p>")
    data = {
        "version": 1, "id": "many", "title": "Many",
        "browser": {"headless": True, "interaction": "playwright"},
        "setup": [{"action": "browser.launch"}, {"action": "browser.goto", "url": page}],
        "steps": [{"id": "s", "narration": "Hej.", "actions": [
            {"action": "browser.wait_for", "selector": ".row", "timeout": 3},
            {"action": "browser.wait_for", "selector": ".row", "state": "attached", "timeout": 3},
            {"action": "browser.wait_for", "selector": ".gone", "state": "hidden", "timeout": 3},
            {"action": "browser.wait_for", "selector": ".missing", "state": "detached", "timeout": 3},
            {"action": "browser.wait_for", "target": {"css": ".row", "nth": 1}, "timeout": 3},
        ]}],
    }
    resolved = load_tutorial(write_tutorial(data), project_root, cli_overrides=test_overrides)
    deps = EngineDependencies(drivers=drivers, use_lock=False, emergency_stop=False, diagnostics_screenshots=False)
    result = TutorialEngine(resolved, deps).run(RunMode.PREVIEW)
    assert result.status == "success", result.report["errors"]


@requires_chromium
def test_pointer_stays_inside_the_window_for_tall_elements(write_tutorial, project_root, test_overrides, drivers) -> None:
    """Hovering a panel taller than the window must aim at its visible part, not below the window."""
    script = ("document.getElementById('panel').addEventListener('mousemove', e => {"
              " document.title = 'y=' + Math.round(e.clientY) + ' h=' + innerHeight; });")
    page = ("data:text/html,<body style='margin:0'><div id='panel' style='height:3000px;width:300px;"
            f"background:silver'>Facetter</div><title>start</title><script>{script}</script>")
    data = {
        "version": 1, "id": "tall", "title": "Tall",
        "browser": {"headless": True, "interaction": "playwright"},
        "mouse": {"movement_duration": 0.05},
        "setup": [{"action": "browser.launch"}, {"action": "browser.goto", "url": page}],
        "steps": [{"id": "s", "narration": "Hej.", "actions": [
            {"action": "browser.hover", "selector": "#panel"},
            # Viewport 1920x1080: the visible part of the panel spans y 8..1072 -> centre 540.
            {"action": "browser.assert", "title_contains": "y=540 h=1080", "timeout": 2},
        ]}],
    }
    resolved = load_tutorial(write_tutorial(data), project_root, cli_overrides=test_overrides)
    deps = EngineDependencies(drivers=drivers, use_lock=False, emergency_stop=False, diagnostics_screenshots=False)
    result = TutorialEngine(resolved, deps).run(RunMode.PREVIEW)
    assert result.status == "success", result.report["errors"]
