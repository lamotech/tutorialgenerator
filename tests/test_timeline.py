from __future__ import annotations

from pathlib import Path

import pytest

from tutorial_generator.exceptions import AutomationError, CancelledByUser
from tutorial_generator.models import Settings, Step
from tutorial_generator.speech.base import NarrationSegment
from tutorial_generator.speech.playback import NullPlayer
from tutorial_generator.timeline import ActionContext, ActionRunner, StepRunner, Timeline, plan_step
from tutorial_generator.utils.timing import FakeClock

LEAD = 0.85  # movement_duration 0.7 + pre_move_margin 0.15


def _step(actions, narration='Hej <bookmark mark="b"/>.') -> Step:
    return Step.model_validate({"id": "s", "narration": narration, "actions": actions, "wait_after": 0})


def test_plan_bookmark_numeric_after_narration_and_sequential() -> None:
    step = _step([
        {"action": "mouse.click", "at": "b", "x": 1, "y": 1},
        {"action": "wait", "seconds": 1},
        {"action": "keyboard.type", "at": 2.5, "text": "x"},
        {"action": "keyboard.press", "at": "after_narration", "offset": 0.2, "keys": "enter"},
        {"action": "mouse.click", "at": "b", "offset": 0.3, "pre_move": False},
        {"action": "wait", "at": "step_start", "seconds": 0},
    ])
    plan = plan_step(step, {"b": 2.0}, 4.0, lead_time=LEAD)
    assert [p.anchor for p in plan] == ["bookmark:b", "sequential", "time:2.5", "after_narration", "bookmark:b", "step_start"]
    assert plan[0].effect_offset == 2.0 and plan[0].start_offset == pytest.approx(2.0 - LEAD)
    assert plan[1].effect_offset is None and plan[1].start_offset is None
    assert plan[2].effect_offset == 2.5 and plan[2].start_offset == 2.5  # not a pointer action
    assert plan[3].effect_offset == pytest.approx(4.2)
    assert plan[4].effect_offset == pytest.approx(2.3) and plan[4].start_offset == pytest.approx(2.3)
    assert plan[5].effect_offset == 0.0


def test_pre_move_never_starts_before_step() -> None:
    plan = plan_step(_step([{"action": "mouse.click", "at": "b"}]), {"b": 0.3}, 1.0, lead_time=LEAD)
    assert plan[0].start_offset == 0.0 and plan[0].effect_offset == 0.3


class FakeExecutor:
    """Pointer actions take 0.5s to 'move', then click at the scheduled time; others take 0.1s."""

    def __init__(self, clock: FakeClock, fail: dict[str, int] | None = None) -> None:
        self.clock = clock
        self.calls: list[tuple[str, float]] = []
        self.fail = fail or {}

    def execute(self, action, ctx: ActionContext) -> None:  # type: ignore[no-untyped-def]
        self.calls.append((action.action, self.clock.now()))
        if self.fail.get(action.action, 0) > 0:
            self.fail[action.action] -= 1
            raise AutomationError("boom")
        if action.pointer:
            self.clock.advance(0.5)
            ctx.wait_for_effect()
        else:
            self.clock.advance(0.1)


def _segment(duration: float = 4.0, bookmarks: dict[str, float] | None = None) -> NarrationSegment:
    return NarrationSegment("s", "Hej.", "<speak/>", Path("s.wav"), duration, bookmarks or {"b": 2.0}, [])


def _runner(clock: FakeClock, executor: FakeExecutor, settings: Settings | None = None):
    settings = settings or Settings()
    timeline = Timeline()
    timeline.origin = clock.now()
    runner = ActionRunner(executor, settings, clock, timeline)
    return StepRunner(runner, settings, clock, NullPlayer(), timeline), timeline


def test_click_lands_on_bookmark_and_step_waits_for_narration() -> None:
    clock = FakeClock(start=100.0)
    executor = FakeExecutor(clock)
    step_runner, timeline = _runner(clock, executor)
    step_runner.run(_step([{"action": "mouse.click", "at": "b"}, {"action": "wait", "seconds": 0}]), _segment())
    click, wait = timeline.entries
    assert executor.calls[0][1] == pytest.approx(100.0 + 2.0 - LEAD)  # movement starts early
    assert click.effect == pytest.approx(102.0) and click.deviation == pytest.approx(0.0)
    assert wait.started == pytest.approx(click.finished + 0.5)  # default_action_delay
    assert timeline.steps[0].end == pytest.approx(104.0)  # waited for narration (wait_after 0)
    assert timeline.narrations[0].start == pytest.approx(100.0)
    assert not timeline.warnings


def test_delayed_action_runs_late_and_is_reported() -> None:
    clock = FakeClock(start=0.0)
    executor = FakeExecutor(clock)
    step_runner, timeline = _runner(clock, executor)
    step = _step([{"action": "wait", "seconds": 0, "delay_before": 3.0}, {"action": "keyboard.press", "at": 1.0, "keys": "a"}])
    step_runner.run(step, _segment())
    late = timeline.entries[1]
    assert late.deviation == pytest.approx(2.1)  # 3.0 delay + 0.1 duration - planned 1.0
    assert any("ran +2.10s from its schedule" in w for w in timeline.warnings)


def test_retries_only_for_idempotent_actions_by_default() -> None:
    clock = FakeClock()
    settings = Settings.model_validate({"timing": {"retries": 2, "retry_delay": 0.5}})
    timeline = Timeline()
    executor = FakeExecutor(clock, fail={"wait": 1})
    runner = ActionRunner(executor, settings, clock, timeline)
    from tutorial_generator.models import MouseClick, Wait

    entry = runner.run(Wait(action="wait", seconds=0), phase="setup", index=0)
    assert entry.status == "ok" and entry.attempts == 2

    executor.fail = {"mouse.click": 1}
    with pytest.raises(AutomationError):
        runner.run(MouseClick(action="mouse.click"), phase="setup", index=1)
    assert timeline.entries[-1].status == "failed" and timeline.entries[-1].attempts == 1

    executor.fail = {"mouse.click": 1}
    entry = runner.run(MouseClick(action="mouse.click", retries=1), phase="setup", index=2)
    assert entry.attempts == 2


def test_cancellation_is_not_retried() -> None:
    clock = FakeClock()

    class Cancelling:
        def execute(self, action, ctx):  # type: ignore[no-untyped-def]
            raise CancelledByUser("stop")

    from tutorial_generator.models import Wait

    runner = ActionRunner(Cancelling(), Settings.model_validate({"timing": {"retries": 3}}), clock, Timeline())
    with pytest.raises(CancelledByUser):
        runner.run(Wait(action="wait", seconds=1), phase="steps", index=0)


def test_timeline_dict_is_relative_to_origin_and_redacted() -> None:
    from tutorial_generator.utils.logging import SECRETS

    clock = FakeClock(start=50.0)
    executor = FakeExecutor(clock)
    step_runner, timeline = _runner(clock, executor)
    SECRETS.add("hemmeligt")
    step_runner.run(_step([{"action": "keyboard.type", "text": "hemmeligt", "sensitive": True}]), _segment())
    data = timeline.to_dict()
    assert data["steps"][0]["start"] == 0.0
    assert data["narration"][0]["bookmarks"]["b"] == 2.0
    assert "hemmeligt" not in str(data)
