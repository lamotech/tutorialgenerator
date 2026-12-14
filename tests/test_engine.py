"""End-to-end engine tests with mock speech, recorder, input drivers and FFmpeg."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import simple_tutorial
from tutorial_generator.config import load_tutorial
from tutorial_generator.engine import EngineDependencies, RunMode, TutorialEngine
from tutorial_generator.recording.base import MockRecorder
from tutorial_generator.video.ffmpeg import FFmpeg, ProbeResult


class FakeFFmpeg(FFmpeg):
    """Records commands and fabricates outputs; probe reports a valid H.264/AAC file."""

    def __init__(self, width: int = 1920, height: int = 1080) -> None:
        super().__init__("ffmpeg", "ffprobe")
        self.commands: list[list[str]] = []
        self.size = (width, height)

    def require(self) -> None:
        pass

    def run(self, args: list[str], *, cwd: Path | None = None, description: str = "ffmpeg") -> None:
        self.commands.append(args)
        Path(args[-1]).write_bytes(b"fake-mp4")

    def probe(self, path: Path) -> ProbeResult:
        streams: list[dict[str, Any]] = [
            {"codec_type": "video", "codec_name": "h264", "width": self.size[0], "height": self.size[1]},
            {"codec_type": "audio", "codec_name": "aac"},
            {"codec_type": "subtitle", "codec_name": "mov_text"},
        ]
        return ProbeResult(duration=12.0, streams=streams, format_name="matroska")


def _deps(drivers, fake_clock, **kwargs) -> EngineDependencies:
    return EngineDependencies(drivers=drivers, clock=fake_clock, use_lock=False, emergency_stop=False,
                              diagnostics_screenshots=False, **kwargs)


def test_speech_mode_only_generates_narration(write_tutorial, project_root, test_overrides, drivers, fake_clock) -> None:
    resolved = load_tutorial(write_tutorial(simple_tutorial()), project_root, cli_overrides=test_overrides)
    result = TutorialEngine(resolved, _deps(drivers, fake_clock)).run(RunMode.SPEECH)
    assert result.status == "success" and result.exit_code == 0
    assert (result.run_dir / "narration" / "one.wav").is_file()
    assert drivers.mouse.events == []  # no UI actions
    report = json.loads((result.run_dir / "execution.json").read_text(encoding="utf-8"))
    assert report["speech_cache_misses"] == 2


def test_preview_runs_actions_in_sync(write_tutorial, project_root, test_overrides, drivers, fake_clock) -> None:
    resolved = load_tutorial(write_tutorial(simple_tutorial()), project_root, cli_overrides=test_overrides)
    result = TutorialEngine(resolved, _deps(drivers, fake_clock)).run(RunMode.PREVIEW)
    assert result.status == "success", result.report["errors"]
    assert drivers.keyboard.typed == "æøå ÆØÅ"
    assert drivers.highlighter.flashes == [(100, 200)] and drivers.highlighter.closed
    timeline = json.loads((result.run_dir / "timeline.json").read_text(encoding="utf-8"))
    click = timeline["actions"][0]
    bookmark = timeline["narration"][0]["bookmarks"]["click"]
    assert click["effect"] == pytest.approx(bookmark, abs=1e-3)  # click exactly on the bookmark
    assert result.report["steps_completed"] == 2 and result.report["actions_completed"] == 2
    assert (result.run_dir / "demo.srt").is_file()  # preview still writes subtitles


def test_generate_records_and_composes(write_tutorial, project_root, test_overrides, drivers, fake_clock, tmp_path) -> None:
    raw = tmp_path / "obs-output.mkv"
    raw.write_bytes(b"raw")
    recorder, ffmpeg = MockRecorder(raw), FakeFFmpeg()
    resolved = load_tutorial(write_tutorial(simple_tutorial()), project_root, cli_overrides=test_overrides)
    result = TutorialEngine(resolved, _deps(drivers, fake_clock, recorder=recorder, ffmpeg=ffmpeg)).run(RunMode.GENERATE)
    assert result.status == "success", result.report["errors"]
    assert recorder.calls[:3] == ["check", "start", "stop"]
    assert result.output == result.run_dir / "demo.mp4" and result.output.is_file()
    assert (result.run_dir / "demo.srt").is_file() and (result.run_dir / "demo.vtt").is_file()
    assert not list(result.run_dir.glob("raw-recording.*"))  # deleted after successful validation
    assert not raw.exists()  # moved into the run directory first
    compose = ffmpeg.commands[0]
    assert "-movflags" in compose and "mov_text" in compose
    report = result.report
    assert report["output"] == "demo.mp4" and report["status"] == "success"
    assert report["recording"]["stopped"] is True


def test_generate_keeps_raw_when_configured(write_tutorial, project_root, test_overrides, drivers, fake_clock, tmp_path) -> None:
    raw = tmp_path / "obs-output.mkv"
    raw.write_bytes(b"raw")
    overrides = {**test_overrides, "output": {**test_overrides["output"], "keep_raw_recording": True}}
    resolved = load_tutorial(write_tutorial(simple_tutorial()), project_root, cli_overrides=overrides)
    result = TutorialEngine(resolved, _deps(drivers, fake_clock, recorder=MockRecorder(raw), ffmpeg=FakeFFmpeg())).run(RunMode.GENERATE)
    assert (result.run_dir / "raw-recording.mkv").is_file()


def test_failure_stops_owned_recording_and_preserves_it(write_tutorial, project_root, test_overrides, drivers, fake_clock, tmp_path) -> None:
    raw = tmp_path / "obs-output.mkv"
    raw.write_bytes(b"raw")
    data = simple_tutorial()
    data["steps"][1]["actions"] = [{"action": "keyboard.press", "keys": "ctrl+definitelynotakey"}]
    recorder = MockRecorder(raw)
    resolved = load_tutorial(write_tutorial(data), project_root, cli_overrides=test_overrides)
    result = TutorialEngine(resolved, _deps(drivers, fake_clock, recorder=recorder, ffmpeg=FakeFFmpeg())).run(RunMode.GENERATE)
    assert result.status == "failed" and result.exit_code == 1
    assert "stop" in recorder.calls and not recorder.owns_recording
    assert (result.run_dir / "raw-recording.mkv").is_file()  # preserved for troubleshooting
    assert drivers.highlighter.closed
    assert "unknown key" in result.report["errors"][0]
    assert result.report["steps_completed"] == 1
    assert (result.run_dir / "tutorial.log").read_text(encoding="utf-8").count("Run failed: ") == 1


def test_refuses_when_obs_already_recording(write_tutorial, project_root, test_overrides, drivers, fake_clock) -> None:
    recorder = MockRecorder(already_recording=True)
    resolved = load_tutorial(write_tutorial(simple_tutorial()), project_root, cli_overrides=test_overrides)
    result = TutorialEngine(resolved, _deps(drivers, fake_clock, recorder=recorder)).run(RunMode.GENERATE)
    assert result.status == "failed"
    assert "start" not in recorder.calls and "stop" not in recorder.calls
    assert "already recording" in result.report["errors"][0]


def test_validation_errors_abort_before_anything_runs(write_tutorial, project_root, test_overrides, drivers, fake_clock) -> None:
    from tutorial_generator.exceptions import ValidationFailed

    data = simple_tutorial()
    data["steps"][0]["actions"][0]["at"] = "nope"
    resolved = load_tutorial(write_tutorial(data), project_root, cli_overrides=test_overrides)
    with pytest.raises(ValidationFailed):
        TutorialEngine(resolved, _deps(drivers, fake_clock)).run(RunMode.PREVIEW)
    assert drivers.mouse.events == []


def test_cancellation_returns_130(write_tutorial, project_root, test_overrides, drivers, fake_clock) -> None:
    from tutorial_generator.utils.timing import CANCELLATION

    data = simple_tutorial()
    data["steps"][1]["actions"] = [{"action": "wait", "seconds": 1}]
    resolved = load_tutorial(write_tutorial(data), project_root, cli_overrides=test_overrides)
    engine = TutorialEngine(resolved, _deps(drivers, fake_clock))
    original = engine.clock.sleep

    def cancelling_sleep(seconds: float) -> None:
        if seconds == 1:
            CANCELLATION.cancel("test")
        original(seconds)

    engine.clock.sleep = cancelling_sleep  # type: ignore[method-assign]
    result = engine.run(RunMode.PREVIEW)
    assert result.status == "cancelled" and result.exit_code == 130


def test_secrets_never_reach_reports(write_tutorial, project_root, test_overrides, drivers, fake_clock) -> None:
    data = simple_tutorial()
    data["steps"][0]["actions"][1].update(text="${SECRET_TEXT}", sensitive=True)
    resolved = load_tutorial(write_tutorial(data), project_root, cli_overrides=test_overrides,
                             environ={"SECRET_TEXT": "pa55word-xyz"})
    result = TutorialEngine(resolved, _deps(drivers, fake_clock)).run(RunMode.PREVIEW)
    assert result.status == "success"
    for name in ("execution.json", "timeline.json", "tutorial.log"):
        assert "pa55word-xyz" not in (result.run_dir / name).read_text(encoding="utf-8"), name
