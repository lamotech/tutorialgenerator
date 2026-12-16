from __future__ import annotations

import math

import pytest

from tutorial_generator.automation.base import RecordingHighlighter, RecordingKeyboardDriver, RecordingMouseDriver
from tutorial_generator.automation.keyboard import KeyboardController, parse_keys, to_playwright_combo
from tutorial_generator.automation.mouse import EASINGS, MouseController, movement_path
from tutorial_generator.exceptions import AutomationError
from tutorial_generator.models import KeyboardSettings, MouseSettings
from tutorial_generator.utils.timing import FakeClock


@pytest.mark.parametrize("name", list(EASINGS))
def test_easing_endpoints_and_monotonic(name: str) -> None:
    f = EASINGS[name]
    assert f(0.0) == pytest.approx(0.0) and f(1.0) == pytest.approx(1.0)
    values = [f(i / 50) for i in range(51)]
    assert all(b >= a - 1e-12 for a, b in zip(values, values[1:]))


def test_movement_path_is_smooth_curved_and_timed() -> None:
    path = movement_path((0, 0), (1000, 0), 0.7, curvature=0.1)
    assert path[-1][1:] == (1000, 0)
    assert path[-1][0] == pytest.approx(0.7)
    assert any(abs(y) > 10 for _, _, y in path)  # arcs instead of a straight line
    steps = [math.dist(a[1:], b[1:]) for a, b in zip(path, path[1:])]
    assert max(steps) < 40  # no jumps
    assert movement_path((5, 5), (5, 5), 1.0) == [(0.0, 5, 5)]


def test_mouse_click_highlights_and_tracks_buttons() -> None:
    driver, highlighter, clock = RecordingMouseDriver(), RecordingHighlighter(), FakeClock()
    mouse = MouseController(driver, MouseSettings(), clock, highlighter)
    mouse.move_to(300, 200)
    assert driver.position() == (300, 200)
    assert clock.now() == pytest.approx(1000.7, abs=0.02)
    mouse.click("left", 2)
    assert highlighter.flashes == [(300, 200)]
    assert [e[0] for e in driver.events if e[0] in ("down", "up")] == ["down", "up", "down", "up"]


def test_mouse_release_all_after_failure() -> None:
    driver = RecordingMouseDriver()
    mouse = MouseController(driver, MouseSettings(highlight_clicks=False), FakeClock())

    class Boom(Exception):
        pass

    def failing_move(*args, **kwargs):  # type: ignore[no-untyped-def]
        raise Boom

    mouse.move_to = failing_move  # type: ignore[method-assign]
    with pytest.raises(Boom):
        mouse.drag(10, 10)
    assert driver.events[-1][0] == "up"  # drag released the button itself
    mouse._pressed.add("right")
    mouse.release_all()
    assert driver.events[-1][:2] == ("up", "right")


def test_scroll_is_split_into_small_steps() -> None:
    driver = RecordingMouseDriver()
    MouseController(driver, MouseSettings(), FakeClock()).scroll(-3, duration=0.5)
    wheels = [e for e in driver.events if e[0] == "wheel"]
    assert len(wheels) == 15 and sum(e[1] for e in wheels) == pytest.approx(-3)


def test_parse_keys_and_playwright_combo() -> None:
    assert parse_keys("Ctrl+S") == ["ctrl", "S"] or parse_keys("Ctrl+S") == ["ctrl", "s"]
    assert parse_keys(["Control", "Shift", "Escape"]) == ["ctrl", "shift", "esc"]
    assert parse_keys("ctrl++") == ["ctrl", "+"]
    assert to_playwright_combo(["ctrl", "s"]) == "Control+s"
    assert to_playwright_combo("enter") == "Enter"
    assert to_playwright_combo(["ctrl", "shift", "arrowleft"]) == "Control+Shift+ArrowLeft"


def test_unicode_typing_uses_char_input_with_delays() -> None:
    driver, clock = RecordingKeyboardDriver(), FakeClock()
    keyboard = KeyboardController(driver, KeyboardSettings(typing_delay_ms=100, jitter=0.2), clock)
    keyboard.type_text("Blåbær æøå ÆØÅ\nok")
    assert driver.typed == "Blåbær æøå ÆØÅok"
    assert ("down", "enter") in driver.events
    delays = clock.sleeps
    assert all(0.079 <= d <= 0.121 for d in delays if d not in (0.03,))


def test_hotkey_releases_in_reverse_and_validates_keys() -> None:
    driver = RecordingKeyboardDriver()
    keyboard = KeyboardController(driver, KeyboardSettings(), FakeClock())
    keyboard.press(["ctrl", "shift", "s"])
    assert driver.events == [("down", "ctrl"), ("down", "shift"), ("down", "s"),
                             ("up", "s"), ("up", "shift"), ("up", "ctrl")]
    with pytest.raises(AutomationError, match="unknown key"):
        keyboard.press("ctrl+nosuchkey")


def test_image_click_dx_dy_offsets_the_click_from_the_match_centre(tmp_path, drivers, fake_clock) -> None:
    from tutorial_generator.automation.image import ImageMatch
    from tutorial_generator.automation.session import AutomationSession
    from tutorial_generator.models import ImageClick, Settings
    from tutorial_generator.timeline import ActionContext

    settings = Settings()
    settings.mouse.movement_duration = 0
    session = AutomationSession(settings, drivers=drivers, clock=fake_clock, resolve_path=lambda p: tmp_path / p,
                                run_dir=tmp_path, diagnostics_dir=tmp_path, hook_cwd=tmp_path)
    session.images.wait = lambda *a, **k: ImageMatch(left=486, top=578, width=38, height=25, score=1.0, scale=1.0)
    action = ImageClick(action="image.click", path="kaere.png", dy=33, dx=-5)
    session.execute(action, ActionContext(fake_clock, 5, "steps"))
    downs = [e for e in drivers.mouse.events if e[0] == "down"]
    assert downs == [("down", "left", 486 + 19 - 5, 578 + 12 + 33)]
