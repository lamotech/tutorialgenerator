"""Pydantic models for profiles, tutorials, steps and actions.

The models double as the source of the JSON Schema used by the VS Code YAML
extension (``tutorialgen schema``), so every field carries a description.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, ClassVar, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

__all__ = [
    "StrictModel",
    "Settings",
    "Tutorial",
    "Step",
    "Action",
    "ActionBase",
    "BrowserTarget",
    "DesktopTarget",
    "ACTION_TYPES",
    "SETTINGS_SECTIONS",
]

ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"
BOOKMARK_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
SPECIAL_ANCHORS = ("after_narration", "step_start")

_RATE = re.compile(r"^([+-]?\d+(\.\d+)?%|[+-]?\d+(\.\d+)?|x-slow|slow|medium|fast|x-fast|default)$")
_PITCH = re.compile(r"^([+-]?\d+(\.\d+)?(%|Hz|st)|x-low|low|medium|high|x-high|default)$")
_VOLUME = re.compile(r"^([+-]?\d+(\.\d+)?%?|silent|x-soft|soft|medium|loud|x-loud|default)$")
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}([0-9A-Fa-f]{2})?$")


class StrictModel(BaseModel):
    """Base model rejecting unknown properties."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, validate_default=True)


def _check(pattern: re.Pattern[str], value: str | None, what: str) -> str | None:
    if value is not None and not pattern.match(str(value)):
        raise ValueError(f"invalid {what} '{value}'")
    return value


# =============================================================================
# Settings (profile sections; every field has a default)
# =============================================================================


class PronunciationEntry(StrictModel):
    alias: str | None = Field(None, description="Text spoken instead of the word (SSML <sub alias>).")
    phoneme: str | None = Field(None, description="Phonetic transcription (SSML <phoneme ph>).")
    alphabet: Literal["ipa", "sapi", "ups", "x-sampa"] = Field("ipa", description="Phonetic alphabet for 'phoneme'.")
    case_sensitive: bool = Field(True, description="Match the word case-sensitively.")

    @model_validator(mode="after")
    def _one_of(self) -> "PronunciationEntry":
        if bool(self.alias) == bool(self.phoneme):
            raise ValueError("a pronunciation entry needs exactly one of 'alias' or 'phoneme'")
        return self


class SpeechSettings(StrictModel):
    provider: Literal["azure", "mock"] = Field(
        "azure", description="Speech provider. 'mock' produces silent audio with estimated timing (no Azure needed)."
    )
    voice: str = Field("da-DK-ChristelNeural", description="Azure neural voice name, e.g. da-DK-JeppeNeural.")
    rate: str = Field("0%", description="Speaking rate, e.g. '-10%', 'slow'.")
    pitch: str = Field("0%", description="Pitch, e.g. '+5%', '-2st', 'low'.")
    volume: str | None = Field(None, description="Volume, e.g. '+10%', 'loud'. Omitted when not set.")
    cache: bool = Field(True, description="Reuse previously synthesized narration.")
    cache_dir: str = Field("cache/speech", description="Speech cache directory (relative to the project root).")
    mode: Literal["postprocess", "live"] = Field(
        "postprocess",
        description="'postprocess': narration is added to the video afterwards; 'live': also played during execution.",
    )
    sample_rate: Literal[16000, 24000, 48000] = Field(48000, description="PCM WAV sample rate (mono, 16-bit).")
    max_retries: int = Field(4, ge=0, le=10, description="Retries for transient Azure failures.")
    retry_base_delay: float = Field(1.0, gt=0, description="Initial exponential backoff delay in seconds.")
    timeout: float = Field(60.0, gt=0, description="Timeout for one synthesis request in seconds.")
    pronunciations: dict[str, PronunciationEntry | str] = Field(
        default_factory=dict,
        description="Pronunciation dictionary. A string value is an alias; an object may give alias or phoneme.",
    )

    @field_validator("rate")
    @classmethod
    def _v_rate(cls, v: str | None) -> str | None:
        return _check(_RATE, v, "speech rate")

    @field_validator("pitch")
    @classmethod
    def _v_pitch(cls, v: str | None) -> str | None:
        return _check(_PITCH, v, "pitch")

    @field_validator("volume")
    @classmethod
    def _v_volume(cls, v: str | None) -> str | None:
        return _check(_VOLUME, v, "volume")


class SpeechOverride(StrictModel):
    """Per-step speech overrides."""

    voice: str | None = Field(None, description="Voice for this step only.")
    rate: str | None = Field(None, description="Speaking rate for this step only.")
    pitch: str | None = Field(None, description="Pitch for this step only.")
    volume: str | None = Field(None, description="Volume for this step only.")

    @field_validator("rate")
    @classmethod
    def _v_rate(cls, v: str | None) -> str | None:
        return _check(_RATE, v, "speech rate")

    @field_validator("pitch")
    @classmethod
    def _v_pitch(cls, v: str | None) -> str | None:
        return _check(_PITCH, v, "pitch")

    @field_validator("volume")
    @classmethod
    def _v_volume(cls, v: str | None) -> str | None:
        return _check(_VOLUME, v, "volume")


class BrowserSettings(StrictModel):
    engine: Literal["chromium", "chrome", "msedge"] = Field(
        "chromium", description="Browser: Playwright Chromium, installed Google Chrome or Microsoft Edge."
    )
    headless: bool = Field(False, description="Run headless (only sensible with interaction: playwright).")
    maximize: bool = Field(True, description="Start the browser window maximized.")
    zoom: int = Field(100, ge=25, le=500, description="Browser zoom level in percent.")
    interaction: Literal["physical", "playwright"] = Field(
        "physical",
        description="'physical' moves the real cursor (visible in recordings); 'playwright' uses synthetic input.",
    )
    typing: Literal["playwright", "os"] = Field(
        "playwright", description="How browser.type enters text: Playwright key events or OS-level keyboard input."
    )
    test_id_attribute: str = Field("data-testid", description="Attribute used by 'test_id' targets.")
    window_size: tuple[int, int] | None = Field(None, description="[width, height] when not maximized.")
    window_position: tuple[int, int] | None = Field(None, description="[x, y] window position when not maximized.")
    locale: str | None = Field(None, description="Browser locale, e.g. da-DK.")
    args: list[str] = Field(default_factory=list, description="Extra browser command-line arguments.")
    user_data_dir: str | None = Field(None, description="Use a persistent profile directory.")
    ignore_https_errors: bool = Field(False, description="Ignore TLS certificate errors (demo environments).")
    slow_mo: float = Field(0, ge=0, description="Playwright slow-motion delay in milliseconds.")
    stability_timeout: float = Field(2.0, gt=0, description="Max seconds to wait for an element to stop moving.")


class MouseSettings(StrictModel):
    movement_duration: float = Field(0.7, ge=0, description="Default duration of cursor movements in seconds.")
    movement_style: Literal["linear", "ease_in", "ease_out", "ease_in_out"] = Field(
        "ease_in_out", description="Easing curve for cursor movements."
    )
    curvature: float = Field(0.08, ge=0, le=0.5, description="Arc of movements relative to distance (0 = straight).")
    highlight_clicks: bool = Field(True, description="Show an expanding circle on every click.")
    highlight_color: str = Field("#FFCC00", description="Click highlight colour (#RRGGBB or #RRGGBBAA).")
    highlight_radius: int = Field(24, ge=4, le=200, description="Highlight radius in logical pixels.")
    highlight_duration: float = Field(0.4, gt=0, le=5, description="Highlight duration in seconds.")
    click_hold: float = Field(0.06, ge=0, le=1, description="Seconds a button is held down during a click.")
    double_click_interval: float = Field(0.1, ge=0.02, le=0.4, description="Seconds between double-click clicks.")
    pre_move_margin: float = Field(
        0.15, ge=0, description="Extra seconds reserved before a scheduled click for locating the target."
    )

    @field_validator("highlight_color")
    @classmethod
    def _v_color(cls, v: str) -> str:
        return _check(_COLOR, v, "colour")  # type: ignore[return-value]


class KeyboardSettings(StrictModel):
    typing_delay_ms: int = Field(65, ge=0, le=2000, description="Delay between typed characters in milliseconds.")
    jitter: float = Field(0.25, ge=0, le=1, description="Random variation of the typing delay (fraction).")
    click_settle: float = Field(
        0.3, ge=0, le=5,
        description="Pause between clicking into a field and typing. Some web apps move focus or reset the "
        "field right after the click, which would swallow the first keystrokes.",
    )
    unicode_method: Literal["sendinput", "clipboard"] = Field(
        "sendinput",
        description="Unicode input mechanism: Windows SendInput (default) or clipboard paste (clipboard is restored).",
    )


class DesktopSettings(StrictModel):
    backend: Literal["uia", "win32"] = Field("uia", description="pywinauto backend; UI Automation is preferred.")
    close_owned_on_failure: bool = Field(True, description="Close applications launched by this run when it fails.")


class RecordingSettings(StrictModel):
    provider: Literal["obs", "none"] = Field("obs", description="Recording provider.")
    scene: str | None = Field("Tutorial", description="OBS scene to record. null keeps the current scene.")
    restore_scene: bool = Field(True, description="Switch back to the previous OBS scene after recording.")
    width: int = Field(1920, ge=160, description="Expected recording width (OBS output resolution).")
    height: int = Field(1080, ge=120, description="Expected recording height (OBS output resolution).")
    fps: int = Field(30, ge=1, le=240, description="Expected recording frame rate.")
    format: Literal["mkv", "mp4", "mov", "flv"] = Field("mkv", description="Expected OBS recording container.")
    strict_resolution: bool = Field(False, description="Fail (instead of warn) when OBS resolution/fps differ.")
    start_timeout: float = Field(15, gt=0, description="Seconds to wait for OBS to start recording.")
    stop_timeout: float = Field(60, gt=0, description="Seconds to wait for OBS to finalize the recording.")


class SubtitleSettings(StrictModel):
    max_chars_per_line: int = Field(42, ge=10, le=100, description="Maximum characters per subtitle line.")
    max_lines: int = Field(2, ge=1, le=4, description="Maximum lines per subtitle cue.")
    min_duration: float = Field(1.0, ge=0.2, description="Minimum cue display duration in seconds.")
    max_duration: float = Field(7.0, ge=1, description="Maximum cue display duration in seconds.")
    font_size: int = Field(22, ge=8, le=96, description="Font size for burned-in subtitles.")


class VideoSettings(StrictModel):
    format: Literal["mp4"] = Field("mp4", description="Output container.")
    codec: str = Field("libx264", description="FFmpeg H.264 encoder (libx264, h264_nvenc, h264_qsv, ...).")
    quality: int = Field(20, ge=0, le=51, description="Constant quality (CRF for libx264). Lower is better.")
    preset: str = Field("medium", description="Encoder preset.")
    audio_codec: Literal["aac"] = Field("aac", description="Audio codec.")
    audio_bitrate: str = Field("192k", description="Audio bitrate.")
    audio_sample_rate: int = Field(48000, description="Output audio sample rate.")
    width: int | None = Field(None, description="Output width; defaults to recording.width.")
    height: int | None = Field(None, description="Output height; defaults to recording.height.")
    fps: int | None = Field(None, description="Output frame rate; defaults to recording.fps.")
    subtitles: bool = Field(True, description="Generate SRT and WebVTT files.")
    embed_subtitles: bool = Field(True, description="Embed a soft subtitle track in the MP4.")
    burn_subtitles: bool = Field(False, description="Burn subtitles into the picture.")
    normalize_audio: bool = Field(True, description="Apply EBU R128 loudness normalization to narration.")
    loudness_target: float = Field(-16.0, ge=-40, le=-5, description="Integrated loudness target in LUFS.")
    keep_recording_audio: bool = Field(False, description="Mix the recording's own audio track into the output.")
    noise_floor: float | None = Field(
        None, ge=-90, le=-50,
        description="Add inaudible white noise at this RMS level (dBFS, e.g. -70) under the main video's audio, so "
        "audio devices that power down during digital silence do not clip the first syllable of the next "
        "sentence. null = off.",
    )
    ffmpeg_path: str | None = Field(None, description="Path to ffmpeg (defaults to PATH lookup).")
    ffprobe_path: str | None = Field(None, description="Path to ffprobe (defaults to PATH lookup).")


class WatermarkSettings(StrictModel):
    enabled: bool = Field(False, description="Overlay a logo watermark.")
    image: str | None = Field(None, description="Watermark image (PNG with alpha recommended).")
    position: Literal["top-left", "top-right", "bottom-left", "bottom-right"] = Field("bottom-right")
    opacity: float = Field(0.7, ge=0, le=1, description="Watermark opacity.")
    margin: int = Field(20, ge=0, description="Distance from the video edges in pixels.")
    width: int | None = Field(None, ge=8, description="Scale the watermark to this width in pixels.")


class MusicSettings(StrictModel):
    enabled: bool = Field(False, description="Mix background music under the narration.")
    path: str | None = Field(None, description="Audio file to loop as background music.")
    volume: float = Field(0.12, ge=0, le=1, description="Music volume relative to narration.")


class BrandingSettings(StrictModel):
    intro: str | None = Field(None, description="Video inserted before the recording.")
    outro: str | None = Field(None, description="Video appended after the recording.")
    watermark: WatermarkSettings = Field(default_factory=WatermarkSettings)
    music: MusicSettings = Field(default_factory=MusicSettings)


class TimingSettings(StrictModel):
    default_action_delay: float = Field(0.5, ge=0, description="Pause before each sequential action in a step.")
    default_step_delay: float = Field(0.8, ge=0, description="Pause after each step (unless wait_after is set).")
    default_timeout: float = Field(30, gt=0, description="Default timeout for waits and element lookups (seconds).")
    initial_delay: float = Field(1, ge=0, description="Recorded pause before the first step.")
    final_delay: float = Field(2, ge=0, description="Recorded pause after the last step.")
    sync_tolerance: float = Field(0.25, ge=0, description="Timing deviation (seconds) reported as a warning.")
    retries: int = Field(0, ge=0, le=10, description="Default retries; applied only to non-destructive actions.")
    retry_delay: float = Field(1.0, ge=0, description="Seconds between retries.")


class OutputSettings(StrictModel):
    directory: str = Field("output", description="Root directory for run outputs.")
    keep_raw_recording: bool = Field(False, description="Keep raw-recording.* after a successful composition.")
    diagnostics_directory: str = Field("logs/diagnostics", description="Where failure screenshots are stored.")


class SecuritySettings(StrictModel):
    allowed_hosts: list[str] = Field(
        default_factory=list, description="If set, browser navigation is limited to these hosts ('*.example.com')."
    )
    allow_file_urls: bool = Field(True, description="Allow file:// navigation (local test pages).")
    secret_env_patterns: list[str] = Field(
        default_factory=lambda: ["KEY", "PASSWORD", "SECRET", "TOKEN", "CREDENTIAL"],
        description="Environment variables whose names contain these words are redacted from logs.",
    )


class Settings(StrictModel):
    """Effective configuration (also the format of profile files)."""

    language: str = Field("da-DK", description="Narration language (BCP-47).")
    speech: SpeechSettings = Field(default_factory=SpeechSettings)
    browser: BrowserSettings = Field(default_factory=BrowserSettings)
    mouse: MouseSettings = Field(default_factory=MouseSettings)
    keyboard: KeyboardSettings = Field(default_factory=KeyboardSettings)
    desktop: DesktopSettings = Field(default_factory=DesktopSettings)
    recording: RecordingSettings = Field(default_factory=RecordingSettings)
    video: VideoSettings = Field(default_factory=VideoSettings)
    subtitles: SubtitleSettings = Field(default_factory=SubtitleSettings)
    timing: TimingSettings = Field(default_factory=TimingSettings)
    output: OutputSettings = Field(default_factory=OutputSettings)
    branding: BrandingSettings = Field(default_factory=BrandingSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)

    @property
    def output_width(self) -> int:
        return self.video.width or self.recording.width

    @property
    def output_height(self) -> int:
        return self.video.height or self.recording.height

    @property
    def output_fps(self) -> int:
        return self.video.fps or self.recording.fps


SETTINGS_SECTIONS = tuple(name for name in Settings.model_fields if name != "language")


# =============================================================================
# Targets
# =============================================================================


class Point(StrictModel):
    x: float = Field(description="X offset in CSS pixels from the element's top-left corner.")
    y: float = Field(description="Y offset in CSS pixels from the element's top-left corner.")


class BrowserTarget(StrictModel):
    """Identifies a browser element. Exactly one primary locator must be given."""

    selector: str | None = Field(None, description="CSS selector (or any Playwright selector).")
    css: str | None = Field(None, description="CSS selector.")
    xpath: str | None = Field(None, description="XPath expression.")
    role: str | None = Field(None, description="ARIA role, e.g. button, link, textbox, combobox.")
    name: str | None = Field(None, description="Accessible name (used with 'role').")
    text: str | None = Field(None, description="Visible text.")
    test_id: str | None = Field(None, description="Test ID attribute value (see browser.test_id_attribute).")
    label: str | None = Field(None, description="Associated <label> text.")
    placeholder: str | None = Field(None, description="Input placeholder text.")
    alt_text: str | None = Field(None, description="Image alt text.")
    title: str | None = Field(None, description="Element title attribute.")
    exact: bool = Field(False, description="Require exact (case-sensitive, whole-string) text matching.")
    frame: str | list[str] | None = Field(None, description="Selector of the iframe(s) containing the element.")
    has_text: str | None = Field(None, description="Only elements containing this text.")
    nth: int | None = Field(None, description="Pick the n-th match (0-based; -1 = last) when several match.")

    PRIMARY: ClassVar[tuple[str, ...]] = (
        "selector", "css", "xpath", "role", "text", "test_id", "label", "placeholder", "alt_text", "title",
    )

    @model_validator(mode="after")
    def _exactly_one(self) -> "BrowserTarget":
        given = [f for f in self.PRIMARY if getattr(self, f) is not None]
        if len(given) != 1:
            raise ValueError(
                f"browser target needs exactly one of {', '.join(self.PRIMARY)}"
                + (f" (got {', '.join(given)})" if given else "")
            )
        if self.name is not None and self.role is None:
            raise ValueError("'name' can only be used together with 'role'")
        return self

    def describe(self) -> str:
        parts = []
        for f in (*self.PRIMARY, "name", "has_text", "nth", "frame"):
            value = getattr(self, f)
            if value is not None:
                parts.append(f"{f}={value!r}")
        return " ".join(parts)


class Region(StrictModel):
    left: int = Field(description="Left edge in physical screen pixels.")
    top: int = Field(description="Top edge in physical screen pixels.")
    width: int = Field(gt=0)
    height: int = Field(gt=0)


class WindowSpec(StrictModel):
    """Selects a top-level window. Empty means the current (last used) window."""

    window_title: str | None = Field(None, description="Exact window title.")
    window_title_regex: str | None = Field(None, description="Regular expression matched against the window title.")
    process_id: int | None = Field(None, description="Process ID owning the window.")

    def has_window(self) -> bool:
        return any(v is not None for v in (self.window_title, self.window_title_regex, self.process_id))

    def window_description(self) -> str:
        return " ".join(
            f"{k}={v!r}"
            for k, v in (
                ("title", self.window_title),
                ("title_regex", self.window_title_regex),
                ("pid", self.process_id),
            )
            if v is not None
        ) or "current window"


class DesktopTarget(StrictModel):
    """Identifies a desktop control, image or coordinate inside/outside a window."""

    automation_id: str | None = Field(None, description="UI Automation AutomationId.")
    control_type: str | None = Field(None, description="UI Automation control type, e.g. Button, Edit, MenuItem.")
    name: str | None = Field(None, description="Control name (title).")
    name_regex: str | None = Field(None, description="Regular expression matched against the control name.")
    class_name: str | None = Field(None, description="Win32 class name.")
    found_index: int | None = Field(None, ge=0, description="Index when several controls match.")
    image: str | None = Field(None, description="Template image to locate on screen (fallback mechanism).")
    confidence: float = Field(0.9, gt=0, le=1, description="Minimum match confidence for 'image'.")
    x: int | None = Field(None, description="Absolute screen X (physical pixels).")
    y: int | None = Field(None, description="Absolute screen Y (physical pixels).")
    rel_x: int | None = Field(None, description="X relative to the window's top-left corner (physical pixels).")
    rel_y: int | None = Field(None, description="Y relative to the window's top-left corner (physical pixels).")

    @model_validator(mode="after")
    def _validate(self) -> "DesktopTarget":
        uia = any(
            v is not None
            for v in (self.automation_id, self.control_type, self.name, self.name_regex, self.class_name)
        )
        kinds = [uia, self.image is not None, self.x is not None or self.y is not None,
                 self.rel_x is not None or self.rel_y is not None]
        if sum(kinds) != 1:
            raise ValueError(
                "desktop target needs exactly one kind of locator: UI Automation properties, "
                "'image', absolute 'x'/'y' or relative 'rel_x'/'rel_y'"
            )
        if (self.x is None) != (self.y is None):
            raise ValueError("'x' and 'y' must be given together")
        if (self.rel_x is None) != (self.rel_y is None):
            raise ValueError("'rel_x' and 'rel_y' must be given together")
        return self

    @property
    def kind(self) -> Literal["uia", "image", "absolute", "relative"]:
        if self.image is not None:
            return "image"
        if self.x is not None:
            return "absolute"
        if self.rel_x is not None:
            return "relative"
        return "uia"

    def describe(self) -> str:
        fields = ("automation_id", "control_type", "name", "name_regex", "class_name", "found_index",
                  "image", "x", "y", "rel_x", "rel_y")
        return " ".join(f"{f}={getattr(self, f)!r}" for f in fields if getattr(self, f) is not None)


# =============================================================================
# Actions
# =============================================================================


class ActionBase(StrictModel):
    """Common action properties."""

    action: str
    description: str | None = Field(None, description="Free text shown in logs.")
    at: float | str | None = Field(
        None,
        description=(
            "When to run: a bookmark name from the step narration, seconds from step start, "
            "'after_narration' or 'step_start'. Omit to run after the previous action."
        ),
    )
    offset: float = Field(0.0, description="Seconds added to 'at' (may be negative).")
    delay_before: float | None = Field(
        None, ge=0, description="Pause before a sequential action (default timing.default_action_delay)."
    )
    timeout: float | None = Field(None, gt=0, description="Timeout in seconds (default timing.default_timeout).")
    retries: int | None = Field(
        None, ge=0, le=10, description="Retries on failure. Destructive actions are only retried when set here."
    )
    retry_delay: float | None = Field(None, ge=0, description="Seconds between retries.")
    sensitive: bool = Field(False, description="Redact text/values of this action from logs and reports.")

    #: Safe to retry automatically (does not change application state).
    idempotent: ClassVar[bool] = False
    #: Moves the cursor to a target before its effect; supports pre-movement scheduling.
    pointer: ClassVar[bool] = False
    #: Only allowed in setup/teardown.
    setup_only: ClassVar[bool] = False
    #: Field names whose values are secret when ``sensitive`` is true.
    secret_fields: ClassVar[tuple[str, ...]] = ()

    @field_validator("at")
    @classmethod
    def _check_at(cls, value: float | str | None) -> float | str | None:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if value < 0:
                raise ValueError("numeric 'at' must be >= 0 seconds")
            return float(value)
        if isinstance(value, str):
            value = value.strip()
            try:
                number = float(value)
            except ValueError:
                if not BOOKMARK_PATTERN.match(value):
                    raise ValueError(f"'{value}' is not a valid bookmark name") from None
                return value
            if number < 0:
                raise ValueError("numeric 'at' must be >= 0 seconds")
            return number
        return value

    @property
    def bookmark(self) -> str | None:
        if isinstance(self.at, str) and self.at not in SPECIAL_ANCHORS:
            return self.at
        return None

    def summary(self) -> str:
        """Short, redaction-safe description for logs."""
        details = self._summary_details()
        return f"{self.action}" + (f" {details}" if details else "")

    def _summary_details(self) -> str:
        return ""

    def secret_values(self) -> list[str]:
        if not self.sensitive:
            return []
        values = []
        for name in self.secret_fields:
            value = getattr(self, name, None)
            if value:
                values.append(str(value))
        return values


class _BrowserElement(StrictModel):
    selector: str | None = Field(None, description="Shorthand for target.selector (CSS/Playwright selector).")
    target: BrowserTarget | None = Field(None, description="Element locator.")

    element_required: ClassVar[bool] = True

    @model_validator(mode="after")
    def _target(self) -> Any:
        if self.selector is not None and self.target is not None:
            raise ValueError("use either 'selector' or 'target', not both")
        if self.element_required and self.selector is None and self.target is None:
            raise ValueError("an element is required: give 'selector' or 'target'")
        return self

    def resolved_target(self) -> BrowserTarget | None:
        if self.target is not None:
            return self.target
        if self.selector is not None:
            return BrowserTarget(selector=self.selector)
        return None

    def _summary_details(self) -> str:
        target = self.resolved_target()
        return target.describe() if target else ""


class _OptionalBrowserElement(_BrowserElement):
    element_required: ClassVar[bool] = False


class BrowserExpectationFields(StrictModel):
    visible: bool | None = Field(None, description="Element is visible (true) or hidden (false).")
    enabled: bool | None = Field(None, description="Element is enabled (true) or disabled (false).")
    checked: bool | None = Field(None, description="Checkbox/radio state.")
    text: str | None = Field(None, description="Exact element text.")
    contains_text: str | None = Field(None, description="Element text contains this.")
    value: str | None = Field(None, description="Input value.")
    count: int | None = Field(None, ge=0, description="Number of matching elements.")
    url_contains: str | None = Field(None, description="Page URL contains this.")
    url_regex: str | None = Field(None, description="Page URL matches this regular expression.")
    title_contains: str | None = Field(None, description="Page title contains this.")

    ELEMENT_FIELDS: ClassVar[tuple[str, ...]] = ("visible", "enabled", "checked", "text", "contains_text", "value", "count")
    PAGE_FIELDS: ClassVar[tuple[str, ...]] = ("url_contains", "url_regex", "title_contains")

    def has_conditions(self) -> bool:
        return any(getattr(self, f) is not None for f in (*self.ELEMENT_FIELDS, *self.PAGE_FIELDS))

    def needs_element(self) -> bool:
        return any(getattr(self, f) is not None for f in self.ELEMENT_FIELDS)


class BrowserExpectation(_OptionalBrowserElement, BrowserExpectationFields):
    """Assertion evaluated after an action (defaults to the action's own element)."""

    timeout: float | None = Field(None, gt=0, description="Seconds to wait for the expectation.")


class BrowserLaunch(ActionBase):
    action: Literal["browser.launch"]
    engine: Literal["chromium", "chrome", "msedge"] | None = Field(None, description="Overrides browser.engine.")
    url: str | None = Field(None, description="URL to open after launching.")
    idempotent: ClassVar[bool] = False


class BrowserConnect(ActionBase):
    action: Literal["browser.connect"]
    cdp_url: str = Field("http://localhost:9222", description="Chrome DevTools Protocol endpoint.")
    page_url_contains: str | None = Field(None, description="Select the existing page whose URL contains this.")


class BrowserGoto(ActionBase):
    action: Literal["browser.goto"]
    url: str = Field(description="URL to navigate to.")
    wait_until: Literal["load", "domcontentloaded", "networkidle", "commit"] = Field("load")
    idempotent: ClassVar[bool] = True

    def _summary_details(self) -> str:
        return "<redacted>" if self.sensitive else self.url


class BrowserClick(_BrowserElement, ActionBase):
    action: Literal["browser.click"]
    button: Literal["left", "right", "middle"] = Field("left")
    position: Point | None = Field(None, description="Click point relative to the element (default: center).")
    pre_move: bool = Field(True, description="Start moving early so the click itself happens at 'at'.")
    expect: BrowserExpectation | None = Field(None, description="Verify the UI state after clicking.")
    pointer: ClassVar[bool] = True


class BrowserDoubleClick(_BrowserElement, ActionBase):
    action: Literal["browser.double_click"]
    button: Literal["left", "right", "middle"] = Field("left")
    position: Point | None = None
    pre_move: bool = Field(True, description="Start moving early so the click itself happens at 'at'.")
    expect: BrowserExpectation | None = None
    pointer: ClassVar[bool] = True


class BrowserHover(_BrowserElement, ActionBase):
    action: Literal["browser.hover"]
    position: Point | None = None
    pre_move: bool = Field(True, description="Arrive at the element exactly at 'at'.")
    idempotent: ClassVar[bool] = True
    pointer: ClassVar[bool] = True


class BrowserType(_BrowserElement, ActionBase):
    action: Literal["browser.type"]
    text: str = Field(description="Text typed character by character (Unicode supported).")
    delay_ms: int | None = Field(None, ge=0, description="Delay between characters (default keyboard.typing_delay_ms).")
    clear: bool = Field(False, description="Clear the field before typing.")
    click: bool = Field(True, description="Click into the field first (visible cursor movement).")
    pre_move: bool = Field(True, description="Start moving early so typing starts at 'at'.")
    pointer: ClassVar[bool] = True
    secret_fields: ClassVar[tuple[str, ...]] = ("text",)

    def _summary_details(self) -> str:
        shown = "<redacted>" if self.sensitive else repr(self.text)
        return f"{super()._summary_details()} text={shown}"


class BrowserFill(_BrowserElement, ActionBase):
    action: Literal["browser.fill"]
    value: str = Field(description="Value set directly (no typing animation).")
    idempotent: ClassVar[bool] = True
    secret_fields: ClassVar[tuple[str, ...]] = ("value",)

    def _summary_details(self) -> str:
        shown = "<redacted>" if self.sensitive else repr(self.value)
        return f"{super()._summary_details()} value={shown}"


class BrowserSelect(_BrowserElement, ActionBase):
    action: Literal["browser.select"]
    value: str | None = Field(None, description="Option value (native select) or option text (custom dropdown).")
    label: str | None = Field(None, description="Option label (visible text).")
    index: int | None = Field(None, ge=0, description="Option index (native select only).")
    option: BrowserTarget | None = Field(
        None, description="Custom dropdowns: locator of the option to click after opening the dropdown."
    )
    pre_move: bool = Field(True)
    pointer: ClassVar[bool] = True

    @model_validator(mode="after")
    def _one_choice(self) -> "BrowserSelect":
        if sum(x is not None for x in (self.value, self.label, self.index, self.option)) < 1:
            raise ValueError("browser.select needs 'value', 'label', 'index' or 'option'")
        return self

    def _summary_details(self) -> str:
        choice = self.value or self.label or (f"#{self.index}" if self.index is not None else "")
        return f"{super()._summary_details()} -> {choice!r}" if choice else super()._summary_details()


class BrowserPress(_OptionalBrowserElement, ActionBase):
    action: Literal["browser.press"]
    keys: str | list[str] = Field(description="Key or combination: 'Enter', 'Control+S' or ['ctrl', 's'].")
    presses: int = Field(1, ge=1, le=100, description="Number of times to press.")

    def _summary_details(self) -> str:
        return f"keys={self.keys!r}"


class BrowserScroll(_OptionalBrowserElement, ActionBase):
    action: Literal["browser.scroll"]
    delta_y: float = Field(0, description="Pixels to scroll down (negative = up).")
    delta_x: float = Field(0, description="Pixels to scroll right (negative = left).")
    duration: float = Field(0.6, ge=0, description="Duration of the smooth scroll animation.")
    into_view: bool = Field(False, description="Scroll the element into view instead of by a delta.")
    pre_move: bool = Field(True, description="Move the cursor early so scrolling starts at 'at'.")
    pointer: ClassVar[bool] = True


class BrowserWaitFor(_OptionalBrowserElement, ActionBase):
    action: Literal["browser.wait_for"]
    state: Literal["visible", "hidden", "attached", "detached"] = Field("visible")
    load_state: Literal["load", "domcontentloaded", "networkidle"] | None = Field(
        None, description="Wait for a page load state instead of / in addition to an element."
    )
    idempotent: ClassVar[bool] = True

    @model_validator(mode="after")
    def _something(self) -> "BrowserWaitFor":
        if self.resolved_target() is None and self.load_state is None:
            raise ValueError("browser.wait_for needs an element ('selector'/'target') or 'load_state'")
        return self


class BrowserWaitForUrl(ActionBase):
    action: Literal["browser.wait_for_url"]
    url: str | None = Field(None, description="URL glob pattern, e.g. '**/cases/*'.")
    url_regex: str | None = Field(None, description="Regular expression matched against the URL.")
    idempotent: ClassVar[bool] = True

    @model_validator(mode="after")
    def _one(self) -> "BrowserWaitForUrl":
        if (self.url is None) == (self.url_regex is None):
            raise ValueError("give exactly one of 'url' or 'url_regex'")
        return self


class BrowserSwitchTab(ActionBase):
    action: Literal["browser.switch_tab"]
    index: int | None = Field(None, description="Tab index (0-based, -1 = last).")
    url_contains: str | None = Field(None, description="Tab whose URL contains this.")
    title_contains: str | None = Field(None, description="Tab whose title contains this.")
    latest: bool = Field(False, description="Switch to the most recently opened tab.")
    wait_timeout: float | None = Field(None, gt=0, description="Wait this long for a matching tab to appear.")
    idempotent: ClassVar[bool] = True

    @model_validator(mode="after")
    def _one(self) -> "BrowserSwitchTab":
        given = sum(
            [self.index is not None, self.url_contains is not None, self.title_contains is not None, self.latest]
        )
        if given != 1:
            raise ValueError("give exactly one of 'index', 'url_contains', 'title_contains' or 'latest: true'")
        return self


class BrowserAssert(_OptionalBrowserElement, BrowserExpectationFields, ActionBase):
    action: Literal["browser.assert"]
    idempotent: ClassVar[bool] = True

    @model_validator(mode="after")
    def _conditions(self) -> "BrowserAssert":
        if not self.has_conditions():
            raise ValueError("browser.assert needs at least one condition (visible, text, url_contains, ...)")
        if self.needs_element() and self.resolved_target() is None:
            raise ValueError("element conditions need 'selector' or 'target'")
        return self


class BrowserScreenshot(_OptionalBrowserElement, ActionBase):
    action: Literal["browser.screenshot"]
    path: str | None = Field(None, description="File name (relative to the run's screenshots folder).")
    full_page: bool = Field(False)
    idempotent: ClassVar[bool] = True


class BrowserClose(ActionBase):
    action: Literal["browser.close"]


# ----------------------------------------------------------------------------- desktop


class DesktopLaunch(WindowSpec, ActionBase):
    action: Literal["desktop.launch"]
    executable: str = Field(description="Executable path.")
    args: list[str] = Field(default_factory=list, description="Command-line arguments.")
    cwd: str | None = Field(None, description="Working directory.")
    wait_for_window: bool = Field(True, description="Wait until the window (window_title[_regex]) exists.")

    def _summary_details(self) -> str:
        return self.executable


class DesktopConnect(WindowSpec, ActionBase):
    action: Literal["desktop.connect"]
    path: str | None = Field(None, description="Executable path of the running process.")
    idempotent: ClassVar[bool] = True

    @model_validator(mode="after")
    def _some(self) -> "DesktopConnect":
        if not self.has_window() and self.path is None:
            raise ValueError("desktop.connect needs window_title, window_title_regex, process_id or path")
        return self


class DesktopActivate(WindowSpec, ActionBase):
    action: Literal["desktop.activate"]
    idempotent: ClassVar[bool] = True


class DesktopMaximize(WindowSpec, ActionBase):
    action: Literal["desktop.maximize"]
    idempotent: ClassVar[bool] = True


class DesktopClick(WindowSpec, ActionBase):
    action: Literal["desktop.click"]
    target: DesktopTarget = Field(description="Control, image or coordinates to click.")
    button: Literal["left", "right", "middle"] = Field("left")
    pre_move: bool = Field(True)
    pointer: ClassVar[bool] = True

    def _summary_details(self) -> str:
        return self.target.describe()


class DesktopDoubleClick(DesktopClick):
    action: Literal["desktop.double_click"]  # type: ignore[assignment]


class DesktopType(WindowSpec, ActionBase):
    action: Literal["desktop.type"]
    text: str = Field(description="Text to type (Unicode supported).")
    target: DesktopTarget | None = Field(None, description="Click this control first.")
    delay_ms: int | None = Field(None, ge=0)
    pre_move: bool = Field(True)
    pointer: ClassVar[bool] = True
    secret_fields: ClassVar[tuple[str, ...]] = ("text",)

    def _summary_details(self) -> str:
        return "text=<redacted>" if self.sensitive else f"text={self.text!r}"


class DesktopPress(WindowSpec, ActionBase):
    action: Literal["desktop.press"]
    keys: str | list[str] = Field(description="Key combination: 'ctrl+s' or ['ctrl', 's'].")
    presses: int = Field(1, ge=1, le=100)

    def _summary_details(self) -> str:
        return f"keys={self.keys!r}"


class DesktopWaitFor(WindowSpec, ActionBase):
    action: Literal["desktop.wait_for"]
    target: DesktopTarget | None = Field(None, description="Control inside the window to wait for.")
    state: Literal["exists", "visible", "enabled", "ready", "gone"] = Field("visible")
    idempotent: ClassVar[bool] = True

    @model_validator(mode="after")
    def _something(self) -> "DesktopWaitFor":
        if not self.has_window() and self.target is None:
            raise ValueError("desktop.wait_for needs a window (window_title/_regex/process_id) or a target")
        return self


class DesktopAssert(WindowSpec, ActionBase):
    action: Literal["desktop.assert"]
    target: DesktopTarget | None = None
    exists: bool | None = Field(None, description="Control/window exists (true) or not (false).")
    visible: bool | None = None
    enabled: bool | None = None
    text: str | None = Field(None, description="Exact control text/value.")
    contains_text: str | None = Field(None, description="Control text/value contains this.")
    idempotent: ClassVar[bool] = True

    @model_validator(mode="after")
    def _conditions(self) -> "DesktopAssert":
        if all(v is None for v in (self.exists, self.visible, self.enabled, self.text, self.contains_text)):
            raise ValueError("desktop.assert needs at least one condition")
        return self


class DesktopClose(WindowSpec, ActionBase):
    action: Literal["desktop.close"]
    force: bool = Field(False, description="Terminate the process if the window does not close.")


# ----------------------------------------------------------------------------- mouse/keyboard


class MouseMove(ActionBase):
    action: Literal["mouse.move"]
    x: int = Field(description="Absolute screen X (physical pixels).")
    y: int = Field(description="Absolute screen Y (physical pixels).")
    duration: float | None = Field(None, ge=0)
    style: Literal["linear", "ease_in", "ease_out", "ease_in_out"] | None = None
    idempotent: ClassVar[bool] = True

    def _summary_details(self) -> str:
        return f"({self.x}, {self.y})"


class MouseClick(ActionBase):
    action: Literal["mouse.click"]
    x: int | None = Field(None, description="Move here first (optional).")
    y: int | None = None
    button: Literal["left", "right", "middle"] = Field("left")
    pre_move: bool = Field(True)
    pointer: ClassVar[bool] = True

    @model_validator(mode="after")
    def _xy(self) -> "MouseClick":
        if (self.x is None) != (self.y is None):
            raise ValueError("'x' and 'y' must be given together")
        return self


class MouseDoubleClick(MouseClick):
    action: Literal["mouse.double_click"]  # type: ignore[assignment]


class MouseScroll(ActionBase):
    action: Literal["mouse.scroll"]
    amount: float = Field(description="Wheel notches; positive scrolls up, negative scrolls down.")
    x: int | None = None
    y: int | None = None
    horizontal: bool = Field(False)
    duration: float = Field(0.4, ge=0)
    pre_move: bool = Field(True, description="Move to x/y early so scrolling starts at 'at'.")
    pointer: ClassVar[bool] = True


class MouseDrag(ActionBase):
    action: Literal["mouse.drag"]
    x: int = Field(description="Drop position X.")
    y: int = Field(description="Drop position Y.")
    from_x: int | None = Field(None, description="Start position X (default: current cursor).")
    from_y: int | None = None
    duration: float | None = Field(None, ge=0)
    button: Literal["left", "right", "middle"] = Field("left")


class KeyboardType(ActionBase):
    action: Literal["keyboard.type"]
    text: str = Field(description="Text to type into the focused window (Unicode supported).")
    delay_ms: int | None = Field(None, ge=0)
    secret_fields: ClassVar[tuple[str, ...]] = ("text",)

    def _summary_details(self) -> str:
        return "text=<redacted>" if self.sensitive else f"text={self.text!r}"


class KeyboardPress(ActionBase):
    action: Literal["keyboard.press"]
    keys: str | list[str] = Field(description="Key combination: 'ctrl+s' or ['ctrl', 's'].")
    presses: int = Field(1, ge=1, le=100)

    def _summary_details(self) -> str:
        return f"keys={self.keys!r}"


class Wait(ActionBase):
    action: Literal["wait"]
    seconds: float = Field(ge=0, description="Seconds to wait.")
    idempotent: ClassVar[bool] = True


# ----------------------------------------------------------------------------- image


class _ImageBase(WindowSpec, ActionBase):
    path: str = Field(description="Template image file.")
    confidence: float = Field(0.9, gt=0, le=1, description="Minimum normalized correlation (0..1).")
    region: Region | None = Field(None, description="Restrict the search to this screen region.")
    scales: list[float] = Field(default_factory=lambda: [1.0], description="Template scales to try (DPI changes).")
    grayscale: bool = Field(False, description="Match in grayscale (more tolerant, less precise).")

    def _summary_details(self) -> str:
        return self.path


class _ImagePointer(_ImageBase):
    dx: int = Field(0, description="Pixels to the right of the match's centre to point at (negative = left).")
    dy: int = Field(0, description="Pixels below the match's centre to point at (negative = above), "
                    "e.g. to click in the line under a piece of text.")


class ImageClick(_ImagePointer):
    action: Literal["image.click"]
    button: Literal["left", "right", "middle"] = Field("left")
    double: bool = Field(False, description="Double-click instead of single click.")
    pre_move: bool = Field(True)
    pointer: ClassVar[bool] = True


class ImageHover(_ImagePointer):
    action: Literal["image.hover"]
    pre_move: bool = Field(True)
    idempotent: ClassVar[bool] = True
    pointer: ClassVar[bool] = True


class ImageWaitFor(_ImageBase):
    action: Literal["image.wait_for"]
    state: Literal["appear", "disappear"] = Field("appear")
    idempotent: ClassVar[bool] = True


# ----------------------------------------------------------------------------- hooks


class HookRun(ActionBase):
    action: Literal["hook.run"]
    command: list[str] = Field(min_length=1, description="Program and arguments (no shell). Setup/teardown only.")
    cwd: str | None = Field(None, description="Working directory (relative to the tutorial file).")
    env: dict[str, str] = Field(default_factory=dict, description="Extra environment variables.")
    check: bool = Field(True, description="Fail when the command exits with a non-zero code.")
    setup_only: ClassVar[bool] = True

    def _summary_details(self) -> str:
        return "<redacted>" if self.sensitive else " ".join(self.command)


Action = Annotated[
    Union[
        BrowserLaunch, BrowserConnect, BrowserGoto, BrowserClick, BrowserDoubleClick, BrowserHover,
        BrowserType, BrowserFill, BrowserSelect, BrowserPress, BrowserScroll, BrowserWaitFor,
        BrowserWaitForUrl, BrowserSwitchTab, BrowserAssert, BrowserScreenshot, BrowserClose,
        DesktopLaunch, DesktopConnect, DesktopActivate, DesktopMaximize, DesktopClick, DesktopDoubleClick,
        DesktopType, DesktopPress, DesktopWaitFor, DesktopAssert, DesktopClose,
        MouseMove, MouseClick, MouseDoubleClick, MouseScroll, MouseDrag,
        KeyboardType, KeyboardPress, Wait,
        ImageClick, ImageHover, ImageWaitFor,
        HookRun,
    ],
    Field(discriminator="action"),
]

ACTION_TYPES: dict[str, type[ActionBase]] = {
    cls.model_fields["action"].annotation.__args__[0]: cls  # type: ignore[union-attr]
    for cls in Action.__origin__.__args__  # type: ignore[attr-defined]
}


# =============================================================================
# Steps and tutorials
# =============================================================================


class Step(StrictModel):
    id: str = Field(pattern=ID_PATTERN, description="Unique step identifier.")
    title: str | None = Field(None, description="Human-readable step title.")
    narration: str | None = Field(
        None, description="Narration text. Inline SSML allowed: bookmark, break, prosody, phoneme, sub, say-as."
    )
    speech: SpeechOverride | None = Field(None, description="Voice/prosody overrides for this step.")
    actions: list[Action] = Field(default_factory=list, description="UI actions, scheduled against the narration.")
    wait_before: float = Field(0, ge=0, description="Recorded pause before the step starts.")
    wait_after: float | None = Field(None, ge=0, description="Pause after the step (default timing.default_step_delay).")
    sync_tolerance: float | None = Field(None, ge=0, description="Overrides timing.sync_tolerance for this step.")


class Tutorial(StrictModel):
    """A tutorial definition file."""

    version: Literal[1] = Field(1, description="Tutorial format version.")
    id: str = Field(pattern=ID_PATTERN, description="Unique tutorial identifier (used for output folders).")
    title: str = Field(description="Tutorial title.")
    description: str | None = Field(None, description="Short description.")
    language: str | None = Field(None, description="Narration language; overrides the profile.")
    profile: str = Field("default", description="Profile name (profiles/<name>.yaml) or path to a profile file.")
    tags: list[str] = Field(default_factory=list, description="Free tags used by 'tutorialgen list'.")
    variables: dict[str, str | int | float | bool] = Field(
        default_factory=dict, description="Variables available as ${name} in the tutorial."
    )
    setup: list[Action] = Field(default_factory=list, description="Actions before recording starts (not recorded).")
    steps: list[Step] = Field(min_length=1, description="Recorded steps.")
    teardown: list[Action] = Field(default_factory=list, description="Actions after recording stops (not recorded).")
    run_teardown_on_failure: bool = Field(False, description="Also run teardown after a failure.")

    # Configuration overrides (merged over the profile).
    speech: SpeechSettings | None = None
    browser: BrowserSettings | None = None
    mouse: MouseSettings | None = None
    keyboard: KeyboardSettings | None = None
    desktop: DesktopSettings | None = None
    recording: RecordingSettings | None = None
    video: VideoSettings | None = None
    subtitles: SubtitleSettings | None = None
    timing: TimingSettings | None = None
    output: OutputSettings | None = None
    branding: BrandingSettings | None = None
    security: SecuritySettings | None = None

    def all_actions(self) -> list[tuple[str, str | None, int, ActionBase]]:
        """(phase, step_id, index, action) for every action in the tutorial."""
        result: list[tuple[str, str | None, int, ActionBase]] = []
        result += [("setup", None, i, a) for i, a in enumerate(self.setup)]
        for step in self.steps:
            result += [("steps", step.id, i, a) for i, a in enumerate(step.actions)]
        result += [("teardown", None, i, a) for i, a in enumerate(self.teardown)]
        return result
