"""Shared fixtures. Integration tests are opt-in: ``pytest --integration azure,obs,desktop,browser,ffmpeg``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from tutorial_generator.automation.base import RecordingHighlighter, RecordingKeyboardDriver, RecordingMouseDriver
from tutorial_generator.automation.session import AutomationDrivers
from tutorial_generator.utils.logging import SECRETS
from tutorial_generator.utils.timing import CANCELLATION, FakeClock

PROJECT_ROOT = Path(__file__).resolve().parents[1]
INTEGRATION_MARKERS = ("azure", "obs", "desktop", "browser", "ffmpeg")


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--integration",
        default="",
        help="Comma-separated integration suites to run: azure,obs,desktop,browser,ffmpeg or 'all'.",
    )


def pytest_configure(config: pytest.Config) -> None:
    # Integration suites need the real credentials from the project's .env, as the CLI does.
    # Plain unit-test runs do not load it, so they stay independent of local settings.
    if config.getoption("--integration").strip():
        from tutorial_generator.utils.environment import load_environment

        load_environment(PROJECT_ROOT)


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    selected = {s.strip() for s in config.getoption("--integration").split(",") if s.strip()}
    if "all" in selected:
        selected = set(INTEGRATION_MARKERS)
    for item in items:
        if "integration" not in item.keywords:
            continue
        needed = [m for m in INTEGRATION_MARKERS if m in item.keywords]
        if not needed or not all(m in selected for m in needed):
            item.add_marker(pytest.mark.skip(reason=f"integration test; enable with --integration {','.join(needed)}"))


@pytest.fixture(autouse=True)
def _reset_globals():
    CANCELLATION.reset()
    yield
    CANCELLATION.reset()
    SECRETS.clear()


@pytest.fixture
def project_root() -> Path:
    return PROJECT_ROOT


@pytest.fixture
def write_tutorial(tmp_path: Path):
    def _write(data: dict[str, Any] | str, name: str = "tutorial.yaml") -> Path:
        path = tmp_path / name
        text = data if isinstance(data, str) else yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
        path.write_text(text, encoding="utf-8")
        return path

    return _write


@pytest.fixture
def test_overrides(tmp_path: Path) -> dict[str, Any]:
    """CLI-level overrides isolating output, cache and diagnostics in tmp_path."""
    return {
        "speech": {"provider": "mock", "cache_dir": str(tmp_path / "cache")},
        "output": {"directory": str(tmp_path / "out"), "diagnostics_directory": str(tmp_path / "diag")},
        "timing": {"initial_delay": 0.5, "final_delay": 0.5},
    }


@pytest.fixture
def drivers() -> AutomationDrivers:
    return AutomationDrivers(RecordingMouseDriver(), RecordingKeyboardDriver(), RecordingHighlighter())


@pytest.fixture
def fake_clock() -> FakeClock:
    return FakeClock()


def simple_tutorial(**extra: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "version": 1,
        "id": "demo",
        "title": "Demo",
        "steps": [
            {
                "id": "one",
                "narration": 'Klik her <bookmark mark="click"/> og skriv.',
                "actions": [
                    {"action": "mouse.click", "at": "click", "x": 100, "y": 200},
                    {"action": "keyboard.type", "text": "æøå ÆØÅ"},
                ],
            },
            {"id": "two", "narration": "Færdig.", "wait_after": 0.2},
        ],
    }
    data.update(extra)
    return data
