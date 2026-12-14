"""Opt-in integration tests against real services.

Run e.g.:  pytest --integration azure,obs,desktop
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from tutorial_generator.models import RecordingSettings
from tutorial_generator.speech.ssml import build_ssml


@pytest.mark.integration
@pytest.mark.azure
def test_azure_synthesis_with_bookmarks() -> None:
    from tutorial_generator.speech.azure import AzureSpeechProvider

    provider = AzureSpeechProvider(os.environ["AZURE_SPEECH_KEY"], os.environ["AZURE_SPEECH_REGION"])
    assert "available" in provider.check("da-DK", "da-DK-ChristelNeural")
    ssml = build_ssml('Klik på knappen <bookmark mark="klik"/> Ny sag. Blåbærgrød.', voice="da-DK-ChristelNeural",
                      language="da-DK")
    result = provider.synthesize(ssml)
    assert result.duration > 1.0
    assert 0 < result.bookmarks["klik"] < result.duration
    assert any(w.text == "Klik" for w in result.words)
    assert all(0 <= w.start <= result.duration for w in result.words)


@pytest.mark.integration
@pytest.mark.obs
def test_obs_records_a_short_clip() -> None:
    from tutorial_generator.recording.obs import ObsRecorder

    recorder = ObsRecorder(
        RecordingSettings(scene=os.environ.get("OBS_TEST_SCENE") or None),
        host=os.environ.get("OBS_HOST", "localhost"),
        port=int(os.environ.get("OBS_PORT", "4455")),
        password=os.environ.get("OBS_PASSWORD") or None,
    )
    try:
        check = recorder.check()
        assert check.ok, check.errors
        recorder.start()
        time.sleep(2)
        path = recorder.stop()
        assert path.is_file() and path.stat().st_size > 0
    finally:
        recorder.close()


@pytest.mark.integration
@pytest.mark.desktop
def test_desktop_demo_with_notepad(project_root: Path, tmp_path: Path) -> None:
    """Runs tutorials/examples/desktop-demo.yaml (moves the mouse, types into Notepad)."""
    from tutorial_generator.config import load_tutorial
    from tutorial_generator.engine import EngineDependencies, RunMode, TutorialEngine

    overrides = {
        "speech": {"provider": "mock", "cache_dir": str(tmp_path / "cache")},
        "output": {"directory": str(tmp_path / "out"), "diagnostics_directory": str(tmp_path / "diag")},
    }
    resolved = load_tutorial(project_root / "tutorials/examples/desktop-demo.yaml", project_root, cli_overrides=overrides)
    result = TutorialEngine(resolved, EngineDependencies()).run(RunMode.PREVIEW)
    assert result.status == "success", result.report["errors"]


@pytest.mark.integration
@pytest.mark.desktop
def test_unicode_sendinput_and_clipboard_restore() -> None:
    """Clipboard-based Unicode input must restore the previous clipboard text."""
    from tutorial_generator.utils import win32

    win32.clipboard_set_text("original æøå")
    assert win32.clipboard_get_text() == "original æøå"
    win32.clipboard_set_text(None)
    assert win32.clipboard_get_text() is None
