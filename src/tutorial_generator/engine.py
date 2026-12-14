"""Tutorial engine: orchestrates narration, automation, recording and composition."""

from __future__ import annotations

import json
import os
import shutil
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from tutorial_generator import __version__
from tutorial_generator.automation.session import AutomationDrivers, AutomationSession, create_platform_drivers
from tutorial_generator.config import ResolvedTutorial
from tutorial_generator.exceptions import CancelledByUser, EnvironmentProblem, RecordingError, TutorialGeneratorError
from tutorial_generator.recording.base import NullRecorder, Recorder
from tutorial_generator.speech.base import NarrationSegment, SpeechProvider
from tutorial_generator.speech.cache import SpeechCache
from tutorial_generator.speech.playback import AudioPlayer, create_player
from tutorial_generator.speech.service import NarrationService, create_speech_provider
from tutorial_generator.timeline import ActionRunner, StepRunner, Timeline
from tutorial_generator.utils import win32
from tutorial_generator.utils.environment import EmergencyStop, create_run_directory, run_lock
from tutorial_generator.utils.logging import SECRETS, attach_run_log, detach_run_log, get_logger
from tutorial_generator.utils.timing import CANCELLATION, Clock, MonotonicClock
from tutorial_generator.validation import validate_tutorial
from tutorial_generator.video.composer import NarrationClip, VideoComposer
from tutorial_generator.video.ffmpeg import FFmpeg
from tutorial_generator.video.subtitles import cues_for_segments, write_subtitles

__all__ = ["RunMode", "EngineDependencies", "RunResult", "TutorialEngine", "create_recorder"]

log = get_logger("engine")


class RunMode(str, Enum):
    SPEECH = "speech"
    PREVIEW = "preview"
    GENERATE = "generate"


@dataclass
class EngineDependencies:
    """Injectable collaborators (tests pass mocks; ``None`` means the real implementation)."""

    speech_provider: SpeechProvider | None = None
    recorder: Recorder | None = None
    drivers: AutomationDrivers | None = None
    clock: Clock | None = None
    ffmpeg: FFmpeg | None = None
    player: AudioPlayer | None = None
    use_lock: bool = True
    emergency_stop: bool = True
    diagnostics_screenshots: bool = True


@dataclass
class _RunState:
    """Resources acquired during a run (needed for cleanup)."""

    session: AutomationSession | None = None
    recorder: Recorder | None = None
    player: AudioPlayer | None = None
    emergency: EmergencyStop | None = None
    narration: dict[str, NarrationSegment] = field(default_factory=dict)
    raw_recording: Path | None = None
    output: Path | None = None


@dataclass
class RunResult:
    status: str
    run_dir: Path
    report: dict[str, Any]
    output: Path | None = None
    exit_code: int = 0
    narration: dict[str, NarrationSegment] = field(default_factory=dict)


def create_recorder(resolved: ResolvedTutorial) -> Recorder:
    settings = resolved.settings.recording
    if settings.provider == "none":
        return NullRecorder()
    from tutorial_generator.recording.obs import ObsRecorder

    port_text = os.environ.get("OBS_PORT", "4455")
    try:
        port = int(port_text)
    except ValueError:
        raise RecordingError(f"OBS_PORT must be a number, got '{port_text}'") from None
    return ObsRecorder(
        settings,
        host=os.environ.get("OBS_HOST", "localhost"),
        port=port,
        password=os.environ.get("OBS_PASSWORD") or None,
    )


class TutorialEngine:
    def __init__(self, resolved: ResolvedTutorial, deps: EngineDependencies | None = None) -> None:
        self.resolved = resolved
        self.deps = deps or EngineDependencies()
        self.settings = resolved.settings
        self.tutorial = resolved.tutorial
        self.clock: Clock = self.deps.clock or MonotonicClock()

    # ------------------------------------------------------------------ public API
    def run(self, mode: RunMode) -> RunResult:
        resolved, settings, tutorial = self.resolved, self.settings, self.tutorial
        validation = validate_tutorial(resolved)
        validation.raise_for_errors(str(resolved.path))

        output_base = resolved.project_path(settings.output.directory)
        run_dir = create_run_directory(output_base, tutorial.id)
        diagnostics_dir = resolved.project_path(settings.output.diagnostics_directory) / tutorial.id / run_dir.name
        log_handler = attach_run_log(run_dir / "tutorial.log")
        CANCELLATION.reset()

        started_wall = datetime.now()
        started = time.monotonic()
        report: dict[str, Any] = {
            "tutorial_id": tutorial.id,
            "title": tutorial.title,
            "mode": mode.value,
            "status": "running",
            "tool_version": __version__,
            "tutorial_file": str(resolved.path),
            "profile": str(resolved.profile_path) if resolved.profile_path else None,
            "run_directory": str(run_dir),
            "started_at": started_wall.isoformat(timespec="seconds"),
            "warnings": list(validation.warnings),
            "errors": [],
        }
        for warning in validation.warnings:
            log.warning("Validation: %s", warning)
        log.info("Run '%s' (%s) -> %s", tutorial.id, mode.value, run_dir)

        timeline = Timeline()
        state = _RunState()
        exit_code = 0
        lock = run_lock() if (self.deps.use_lock and mode != RunMode.SPEECH) else nullcontext()

        try:
            with lock:
                # ---- 1. narration (always generated before recording)
                state.narration, stats = self._generate_narration(run_dir)
                report.update(speech_cache_hits=stats.cache_hits, speech_cache_misses=stats.cache_misses,
                              narration_segments=stats.segments)
                if mode != RunMode.SPEECH:
                    self._execute(mode, run_dir, diagnostics_dir, timeline, state, report)
                report["status"] = "success"
        except BaseException as exc:  # noqa: BLE001 - every failure path must clean up and report
            cancelled = isinstance(exc, (KeyboardInterrupt, CancelledByUser))
            report["status"] = "cancelled" if cancelled else "failed"
            message = SECRETS.redact(str(exc) or type(exc).__name__)
            report["errors"].append(message)
            exit_code = 130 if cancelled else getattr(exc, "exit_code", 1)
            if cancelled:
                log.error("Run cancelled: %s", message)
            elif isinstance(exc, TutorialGeneratorError):
                log.error("Run failed: %s", message)
            else:
                log.exception("Run failed with an unexpected error: %s", message)
            self._cleanup_after_failure(state, run_dir, report)
        finally:
            if state.session is not None:
                state.session.close_overlay()
                state.session.release_inputs()
            if state.emergency is not None:
                state.emergency.stop()
            if state.recorder is not None:
                state.recorder.close()

        try:
            return self._finish(report, run_dir, timeline, started, state.narration, state.output, exit_code)
        finally:
            detach_run_log(log_handler)

    def _execute(
        self,
        mode: RunMode,
        run_dir: Path,
        diagnostics_dir: Path,
        timeline: Timeline,
        state: "_RunState",
        report: dict[str, Any],
    ) -> None:
        settings, tutorial, resolved = self.settings, self.tutorial, self.resolved
        # ---- 2. automation and recording infrastructure
        if self.deps.drivers is None and win32.IS_WINDOWS and win32.is_workstation_locked():
            raise EnvironmentProblem(
                "the workstation is locked or has no interactive desktop",
                hint="Unlock Windows and keep the session active; tutorials drive the real mouse and keyboard.",
            )
        drivers = self.deps.drivers or create_platform_drivers(settings)
        session = state.session = AutomationSession(
            settings, drivers=drivers, clock=self.clock, resolve_path=resolved.resolve_path,
            run_dir=run_dir, diagnostics_dir=diagnostics_dir, hook_cwd=resolved.tutorial_dir,
        )
        player = state.player = self.deps.player or create_player(settings.speech.mode)
        if self.deps.emergency_stop:
            state.emergency = EmergencyStop()
            state.emergency.start()
            log.info("Emergency stop: press %s (or move the cursor into a screen corner)",
                     state.emergency.description)
        runner = ActionRunner(session, settings, self.clock, timeline)

        # ---- 3. setup (not recorded)
        self._run_phase(runner, "setup", tutorial.setup)

        # ---- 4. recording
        if mode == RunMode.GENERATE:
            recorder = state.recorder = self.deps.recorder or create_recorder(resolved)
            check = recorder.check()
            for detail in check.details:
                log.info("Recorder: %s", detail)
            for warning in check.warnings:
                timeline.warn(f"recorder: {warning}")
            if not check.ok:
                raise RecordingError("recorder is not ready: " + "; ".join(check.errors))
            timeline.origin = recorder.start()
            report["recording"] = {"provider": recorder.name, "started": True}
        else:
            timeline.origin = self.clock.now()

        # ---- 5. recorded steps
        self.clock.sleep(settings.timing.initial_delay)
        step_runner = StepRunner(runner, settings, self.clock, player, timeline, checkpoint=session.checkpoint)
        for step in tutorial.steps:
            step_runner.run(step, state.narration.get(step.id))
        self.clock.sleep(settings.timing.final_delay)
        timeline.end = self.clock.now()

        if state.recorder is not None:
            state.raw_recording = self._preserve_recording(state.recorder.stop(), run_dir)
            report["raw_recording"] = str(state.raw_recording)
            report["recording"]["stopped"] = True
        player.stop()

        # ---- 6. teardown (not recorded); failures are reported as warnings
        try:
            self._run_phase(runner, "teardown", tutorial.teardown)
        except TutorialGeneratorError as exc:
            timeline.warn(f"teardown failed: {exc}")
        session.close_owned()

        # ---- 7. composition
        if mode == RunMode.GENERATE and state.raw_recording is not None:
            state.output = self._compose(state.raw_recording, timeline, run_dir, report)
        elif settings.video.subtitles:
            self._write_preview_subtitles(timeline, run_dir)

    # ------------------------------------------------------------------ steps
    def _generate_narration(self, run_dir: Path):  # type: ignore[no-untyped-def]
        settings = self.settings
        provider = self.deps.speech_provider or create_speech_provider(settings)
        cache = SpeechCache(self.resolved.project_path(settings.speech.cache_dir)) if settings.speech.cache else None
        service = NarrationService(provider, settings, cache)
        segments = service.generate(self.tutorial, run_dir / "narration")
        stats = service.stats
        log.info("Narration ready: %d segment(s), %d cache hit(s), %d miss(es)",
                 stats.segments, stats.cache_hits, stats.cache_misses)
        return segments, stats

    def _run_phase(self, runner: ActionRunner, phase: str, actions: list[Any]) -> None:
        if actions:
            log.info("Running %s (%d action(s), not recorded)", phase, len(actions))
        for index, action in enumerate(actions):
            CANCELLATION.raise_if_cancelled()
            runner.run(action, phase=phase, index=index)

    @staticmethod
    def _preserve_recording(source: Path, run_dir: Path) -> Path:
        target = run_dir / f"raw-recording{source.suffix.lower()}"
        try:
            shutil.move(str(source), str(target))
        except OSError as exc:
            log.warning("Could not move recording into the run folder (%s); using %s", exc, source)
            return source
        return target

    def _subtitle_cues(self, timeline: Timeline):  # type: ignore[no-untyped-def]
        sub = self.settings.subtitles
        placements = [(start, p.segment.text, p.segment.words, p.duration) for start, p in timeline.narration_track()]
        return cues_for_segments(placements, max_chars=sub.max_chars_per_line, max_lines=sub.max_lines,
                                 min_duration=sub.min_duration, max_duration=sub.max_duration)

    def _write_preview_subtitles(self, timeline: Timeline, run_dir: Path) -> None:
        cues = self._subtitle_cues(timeline)
        if cues:
            name = self.tutorial.id
            write_subtitles(cues, run_dir / f"{name}.srt", run_dir / f"{name}.vtt")

    def _compose(self, raw: Path, timeline: Timeline, run_dir: Path, report: dict[str, Any]) -> Path:
        settings = self.settings
        ffmpeg = self.deps.ffmpeg or FFmpeg(settings.video.ffmpeg_path, settings.video.ffprobe_path)
        composer = VideoComposer(settings, ffmpeg, self.resolved.resolve_path)
        clips = [NarrationClip(start, placement.wav_path) for start, placement in timeline.narration_track()]
        result = composer.compose(raw_recording=raw, clips=clips, cues=self._subtitle_cues(timeline),
                                  run_dir=run_dir, name=self.tutorial.id)
        for warning in result.warnings:
            timeline.warn(f"composition: {warning}")
        report["ffmpeg"] = {"status": "success", "duration_seconds": round(result.duration, 3)}
        report["output"] = result.video.name
        if not settings.output.keep_raw_recording:
            raw.unlink(missing_ok=True)
            report["raw_recording"] = None
            log.info("Deleted raw recording (output.keep_raw_recording is false)")
        shutil.rmtree(run_dir / "work", ignore_errors=True)
        return result.video

    def _cleanup_after_failure(self, state: "_RunState", run_dir: Path, report: dict[str, Any]) -> None:
        session, recorder, player = state.session, state.recorder, state.player
        # 2. stop only the recording we started, and preserve it
        if recorder is not None and recorder.owns_recording:
            try:
                state.raw_recording = self._preserve_recording(recorder.stop(), run_dir)
                report["raw_recording"] = str(state.raw_recording)
                log.info("Raw recording preserved for troubleshooting: %s", state.raw_recording)
            except Exception as exc:  # noqa: BLE001
                log.error("Could not stop the recording: %s", exc)
                report["errors"].append(f"recording stop failed: {exc}")
        # 3. stop narration playback
        if player is not None:
            try:
                player.stop()
            except Exception as exc:  # noqa: BLE001
                log.error("Could not stop narration playback: %s", exc)
        if session is not None:
            # 4./5. overlay and input release
            session.close_overlay()
            session.release_inputs()
            # 6. diagnostic screenshot
            if self.deps.diagnostics_screenshots:
                shot = session.capture_diagnostic("failure")
                if shot:
                    report["diagnostic_screenshot"] = str(shot)
                    log.info("Diagnostic screenshot: %s", shot)
            # 9. optional teardown, then close applications owned by this run
            if self.tutorial.run_teardown_on_failure and self.tutorial.teardown:
                try:
                    runner = ActionRunner(session, self.settings, self.clock, Timeline())
                    self._run_phase(runner, "teardown", self.tutorial.teardown)
                except BaseException as exc:  # noqa: BLE001
                    log.error("Teardown after failure failed: %s", exc)
            session.close_owned(include_desktop=self.settings.desktop.close_owned_on_failure)

    def _finish(
        self,
        report: dict[str, Any],
        run_dir: Path,
        timeline: Timeline,
        started: float,
        narration: dict[str, NarrationSegment],
        output: Path | None,
        exit_code: int,
    ) -> RunResult:
        report["finished_at"] = datetime.now().isoformat(timespec="seconds")
        report["duration_seconds"] = round(time.monotonic() - started, 3)
        report["steps_completed"] = sum(1 for s in timeline.steps if s.end is not None)
        report["steps_total"] = len(self.tutorial.steps)
        report["actions_completed"] = timeline.actions_completed
        report["warnings"] = report.get("warnings", []) + timeline.warnings
        if timeline.origin is not None:
            report["recorded_duration_seconds"] = round((timeline.end or self.clock.now()) - timeline.origin, 3)
        report.setdefault("output", output.name if output else None)
        report["timing_deviations"] = [
            {"step_id": e.step_id, "action": e.action, "deviation": round(e.deviation, 3)}
            for e in timeline.entries
            if e.deviation is not None and abs(e.deviation) > self.settings.timing.sync_tolerance
        ]
        clean = SECRETS.redact_obj(report)
        (run_dir / "execution.json").write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
        if timeline.steps or timeline.entries:
            (run_dir / "timeline.json").write_text(
                json.dumps(timeline.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
            )
        status = report["status"]
        log.info("Run %s in %.1fs - report: %s", status, report["duration_seconds"], run_dir / "execution.json")
        return RunResult(status, run_dir, clean, output, exit_code, narration)  # type: ignore[arg-type]
