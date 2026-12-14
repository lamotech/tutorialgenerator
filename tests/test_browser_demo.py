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
