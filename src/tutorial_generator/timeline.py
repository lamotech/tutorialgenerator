"""Step-based timeline: schedules actions against narration bookmarks and records
what actually happened.

Every recorded step owns its own small timeline that starts when the step starts.
Application delays therefore lengthen individual steps instead of drifting the
whole tutorial. Actions always execute sequentially (never concurrently) in the
order they are listed; an action whose scheduled time has already passed runs
immediately and the deviation is reported.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Protocol

from tutorial_generator.exceptions import (
    AutomationError,
    CancelledByUser,
    ConfigurationError,
    SecurityViolation,
    TutorialGeneratorError,
)
from tutorial_generator.models import ActionBase, Settings, Step
from tutorial_generator.speech.base import NarrationSegment
from tutorial_generator.speech.playback import AudioPlayer
from tutorial_generator.utils.logging import SECRETS, get_logger
from tutorial_generator.utils.timing import CANCELLATION, Clock

__all__ = [
    "PlannedAction",
    "plan_step",
    "ActionContext",
    "ActionExecutor",
    "ActionRunner",
    "TimelineEntry",
    "NarrationPlacement",
    "Timeline",
    "StepRunner",
]

log = get_logger("timeline")


# --------------------------------------------------------------------------- planning


@dataclass
class PlannedAction:
    index: int
    action: ActionBase
    anchor: str
    effect_offset: float | None  # seconds after step start at which the effect should happen
    start_offset: float | None  # seconds after step start at which execution begins

    @property
    def scheduled(self) -> bool:
        return self.effect_offset is not None


def pointer_lead_time(settings: Settings) -> float:
    return settings.mouse.movement_duration + settings.mouse.pre_move_margin


def plan_step(
    step: Step,
    bookmarks: dict[str, float],
    narration_duration: float,
    *,
    lead_time: float,
) -> list[PlannedAction]:
    """Compute when each action of a step should run, relative to the step start."""
    plan: list[PlannedAction] = []
    for index, action in enumerate(step.actions):
        at = action.at
        if at is None:
            plan.append(PlannedAction(index, action, "sequential", None, None))
            continue
        if isinstance(at, float):
            base, anchor = at, f"time:{at:g}"
        elif at == "step_start":
            base, anchor = 0.0, "step_start"
        elif at == "after_narration":
            base, anchor = narration_duration, "after_narration"
        else:
            if at not in bookmarks:
                raise ConfigurationError(
                    f"bookmark '{at}' was not reported by the speech service", step_id=step.id, prop="at"
                )
            base, anchor = bookmarks[at], f"bookmark:{at}"
        effect = max(0.0, base + action.offset)
        lead = lead_time if action.pointer and getattr(action, "pre_move", False) else 0.0
        plan.append(PlannedAction(index, action, anchor, effect, max(0.0, effect - lead)))
    return plan


# --------------------------------------------------------------------------- execution


@dataclass
class ActionContext:
    """Passed to action handlers.

    Pointer actions call :meth:`wait_for_effect` immediately before the click (after
    moving the cursor) so that the click lands on the scheduled bookmark time.
    """

    clock: Clock
    timeout: float
    phase: str
    step_id: str | None = None
    effect_at: float | None = None
    effect_time: float | None = None
    notes: list[str] = field(default_factory=list)

    def wait_for_effect(self) -> None:
        if self.effect_at is not None:
            self.clock.sleep_until(self.effect_at)
        self.effect_time = self.clock.now()


class ActionExecutor(Protocol):
    def execute(self, action: ActionBase, ctx: ActionContext) -> None: ...


@dataclass
class TimelineEntry:
    phase: str
    step_id: str | None
    index: int
    action: str
    summary: str
    anchor: str
    planned: float | None
    started: float
    effect: float
    finished: float
    attempts: int
    status: str
    error: str | None = None

    @property
    def deviation(self) -> float | None:
        return None if self.planned is None else self.effect - self.planned

    @property
    def duration(self) -> float:
        return self.finished - self.started


@dataclass
class NarrationPlacement:
    step_id: str
    start: float  # absolute monotonic time
    duration: float
    wav_path: Path
    segment: NarrationSegment


@dataclass
class StepRecord:
    step_id: str
    start: float
    end: float | None = None


class Timeline:
    """Collects absolute monotonic timestamps; converts them relative to ``origin``."""

    def __init__(self) -> None:
        self.origin: float | None = None
        self.entries: list[TimelineEntry] = []
        self.narrations: list[NarrationPlacement] = []
        self.steps: list[StepRecord] = []
        self.warnings: list[str] = []
        self.end: float | None = None

    def rel(self, value: float | None) -> float | None:
        if value is None:
            return None
        return value - (self.origin if self.origin is not None else 0.0)

    def warn(self, message: str) -> None:
        log.warning(message)
        self.warnings.append(SECRETS.redact(message))

    @property
    def actions_completed(self) -> int:
        return sum(1 for e in self.entries if e.status == "ok")

    def narration_track(self) -> list[tuple[float, NarrationPlacement]]:
        """(start relative to origin, placement) for composing the final audio track."""
        return [(self.rel(n.start) or 0.0, n) for n in self.narrations]

    def to_dict(self) -> dict[str, Any]:
        def r(v: float | None) -> float | None:
            rel = self.rel(v)
            return None if rel is None else round(rel, 4)

        return SECRETS.redact_obj(  # type: ignore[return-value]
            {
                "origin": "recording start" if self.origin is not None else "first action",
                "end": r(self.end),
                "steps": [{"step_id": s.step_id, "start": r(s.start), "end": r(s.end)} for s in self.steps],
                "narration": [
                    {
                        "step_id": n.step_id,
                        "start": r(n.start),
                        "duration": round(n.duration, 4),
                        "bookmarks": {
                            k: round((self.rel(n.start) or 0) + v, 4) for k, v in n.segment.bookmarks.items()
                        },
                        "cache_hit": n.segment.cache_hit,
                    }
                    for n in self.narrations
                ],
                "actions": [
                    {
                        "phase": e.phase,
                        "step_id": e.step_id,
                        "index": e.index,
                        "action": e.action,
                        "summary": e.summary,
                        "anchor": e.anchor,
                        "planned": r(e.planned),
                        "started": r(e.started),
                        "effect": r(e.effect),
                        "finished": r(e.finished),
                        "duration": round(e.duration, 4),
                        "deviation": None if e.deviation is None else round(e.deviation, 4),
                        "attempts": e.attempts,
                        "status": e.status,
                        "error": e.error,
                    }
                    for e in self.entries
                ],
                "warnings": list(self.warnings),
            }
        )


_NO_RETRY = (CancelledByUser, SecurityViolation, ConfigurationError, KeyboardInterrupt)


class ActionRunner:
    """Executes one action with timeout/retry policy and records a timeline entry."""

    def __init__(self, executor: ActionExecutor, settings: Settings, clock: Clock, timeline: Timeline) -> None:
        self.executor = executor
        self.settings = settings
        self.clock = clock
        self.timeline = timeline

    def retries_for(self, action: ActionBase) -> int:
        if action.retries is not None:
            return action.retries
        return self.settings.timing.retries if action.idempotent else 0

    def run(
        self,
        action: ActionBase,
        *,
        phase: str,
        index: int,
        step_id: str | None = None,
        anchor: str = "sequential",
        effect_at: float | None = None,
    ) -> TimelineEntry:
        timing = self.settings.timing
        retries = self.retries_for(action)
        retry_delay = action.retry_delay if action.retry_delay is not None else timing.retry_delay
        timeout = action.timeout or timing.default_timeout
        label = f"[{step_id or phase}] {action.summary()}"
        started = self.clock.now()
        attempt = 0
        while True:
            attempt += 1
            CANCELLATION.raise_if_cancelled()
            ctx = ActionContext(self.clock, timeout, phase, step_id, effect_at)
            try:
                self.executor.execute(action, ctx)
            except _NO_RETRY:
                raise
            except Exception as exc:  # noqa: BLE001 - classified, logged and re-raised below
                error = exc if isinstance(exc, TutorialGeneratorError) else AutomationError(f"{type(exc).__name__}: {exc}")
                if attempt <= retries:
                    log.warning("%s failed (attempt %d/%d): %s - retrying in %.1fs",
                                label, attempt, retries + 1, error, retry_delay)
                    self.clock.sleep(retry_delay)
                    continue
                finished = self.clock.now()
                entry = TimelineEntry(
                    phase, step_id, index, action.action, SECRETS.redact(action.summary()), anchor,
                    effect_at, started, ctx.effect_time or finished, finished, attempt, "failed", SECRETS.redact(str(error)),
                )
                self.timeline.entries.append(entry)
                log.error("%s failed: %s", label, error)
                if error is exc:
                    raise
                raise error from exc
            finished = self.clock.now()
            effect = ctx.effect_time if ctx.effect_time is not None else started
            entry = TimelineEntry(
                phase, step_id, index, action.action, SECRETS.redact(action.summary()), anchor,
                effect_at, started, effect, finished, attempt, "ok",
            )
            self.timeline.entries.append(entry)
            if entry.deviation is not None:
                log.info("%s - planned %+.3fs actual %+.3fs (deviation %+.3fs, %.2fs)",
                         label, self.timeline.rel(effect_at) or 0, self.timeline.rel(effect) or 0,
                         entry.deviation, entry.duration)
            else:
                log.info("%s (%.2fs)", label, entry.duration)
            for note in ctx.notes:
                self.timeline.warn(f"{label}: {note}")
            return entry


class StepRunner:
    """Runs recorded steps: narration start, scheduled actions, waits."""

    def __init__(
        self,
        runner: ActionRunner,
        settings: Settings,
        clock: Clock,
        player: AudioPlayer,
        timeline: Timeline,
        on_step: Callable[[Step], None] | None = None,
        checkpoint: Callable[[], None] | None = None,
    ) -> None:
        self.runner = runner
        self.settings = settings
        self.clock = clock
        self.player = player
        self.timeline = timeline
        self.on_step = on_step
        self.checkpoint = checkpoint

    def run(self, step: Step, segment: NarrationSegment | None) -> None:
        settings = self.settings
        bookmarks = segment.bookmarks if segment else {}
        duration = segment.duration if segment else 0.0
        plan = plan_step(step, bookmarks, duration, lead_time=pointer_lead_time(settings))  # 1-5: prepare & schedule
        tolerance = step.sync_tolerance if step.sync_tolerance is not None else settings.timing.sync_tolerance

        if self.on_step:
            self.on_step(step)
        if step.wait_before:
            self.clock.sleep(step.wait_before)
        CANCELLATION.raise_if_cancelled()
        t0 = self.clock.now()
        record = StepRecord(step.id, t0)
        self.timeline.steps.append(record)
        log.info("Step '%s' started%s", step.id, f" - narration {duration:.2f}s" if segment else "")
        if segment:
            self.player.play(segment.wav_path)
            self.timeline.narrations.append(NarrationPlacement(step.id, t0, duration, segment.wav_path, segment))

        previous_end = t0
        for position, planned in enumerate(plan):
            action = planned.action
            if planned.scheduled:
                start_at = t0 + (planned.start_offset or 0.0)
                effect_at = t0 + (planned.effect_offset or 0.0)
            else:
                delay = action.delay_before
                if delay is None:
                    delay = 0.0 if position == 0 else settings.timing.default_action_delay
                start_at = previous_end + delay
                effect_at = None
            if start_at > self.clock.now():
                self.clock.sleep_until(start_at)
            entry = self.runner.run(
                action, phase="steps", index=planned.index, step_id=step.id,
                anchor=planned.anchor, effect_at=effect_at,
            )
            if entry.deviation is not None and abs(entry.deviation) > tolerance:
                cause = "delayed by previous actions or application loading" if entry.deviation > 0 else "early"
                self.timeline.warn(
                    f"step '{step.id}' action {planned.index} ({action.action}) ran {entry.deviation:+.2f}s from "
                    f"its schedule ({planned.anchor}); {cause}"
                )
            previous_end = self.clock.now()

        if self.checkpoint is not None:  # e.g. surface blocked navigations triggered by the last action
            self.checkpoint()
        CANCELLATION.raise_if_cancelled()
        if segment:  # wait for narration to finish
            narration_end = t0 + duration
            if narration_end > self.clock.now():
                self.clock.sleep_until(narration_end)
        wait_after = step.wait_after if step.wait_after is not None else settings.timing.default_step_delay
        if wait_after:
            self.clock.sleep(wait_after)
        CANCELLATION.raise_if_cancelled()
        record.end = self.clock.now()
        log.info("Step '%s' finished (%.2fs)", step.id, record.end - t0)

    @staticmethod
    def entry_dict(entry: TimelineEntry) -> dict[str, Any]:
        return asdict(entry)
