"""Semantic validation performed before any narration is generated or recording starts."""

from __future__ import annotations

import os
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from tutorial_generator.config import ResolvedTutorial
from tutorial_generator.exceptions import SSMLError, ValidationFailed
from tutorial_generator.models import (
    ActionBase,
    BrowserGoto,
    BrowserLaunch,
    DesktopClick,
    DesktopLaunch,
    DesktopType,
    DesktopWaitFor,
    DesktopAssert,
    _ImageBase,
)
from tutorial_generator.speech.service import step_ssml
from tutorial_generator.speech.ssml import extract_bookmarks

__all__ = ["ValidationReport", "validate_tutorial", "host_allowed"]


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    bookmarks: dict[str, list[str]] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors

    def raise_for_errors(self, source: str) -> None:
        if self.errors:
            raise ValidationFailed(source, self.errors)


def host_allowed(url: str, allowed_hosts: list[str], allow_file_urls: bool = True) -> bool:
    """Check a navigation URL against the allowed-host policy (empty list = unrestricted)."""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    if scheme in ("about", "data", "blob", "chrome-error", "javascript", "devtools"):
        return scheme != "javascript" or not allowed_hosts
    if scheme == "file":
        return allow_file_urls
    if not allowed_hosts:
        return True
    host = (parsed.hostname or "").lower()
    for pattern in allowed_hosts:
        pattern = pattern.lower().strip()
        if pattern.startswith("*."):
            if host == pattern[2:] or host.endswith(pattern[1:]):
                return True
        elif host == pattern:
            return True
    return False


def _where(phase: str, step_id: str | None, index: int, action: ActionBase) -> str:
    if step_id:
        return f"step '{step_id}': actions[{index}] ({action.action})"
    return f"{phase}[{index}] ({action.action})"


def validate_tutorial(resolved: ResolvedTutorial, *, check_environment: bool = True) -> ValidationReport:
    tutorial = resolved.tutorial
    settings = resolved.settings
    report = ValidationReport()
    err, warn = report.errors.append, report.warnings.append

    # ---- identifiers
    duplicates = [sid for sid, n in Counter(s.id for s in tutorial.steps).items() if n > 1]
    for sid in duplicates:
        err(f"duplicate step id '{sid}'")

    # ---- narration, SSML and bookmarks
    seen_bookmarks: dict[str, str] = {}
    for step in tutorial.steps:
        marks: list[str] = []
        if step.narration:
            try:
                marks = extract_bookmarks(step.narration)
                step_ssml(step, settings)
            except SSMLError as exc:
                err(f"step '{step.id}': narration: {exc.message}" + (f" ({exc.hint})" if exc.hint else ""))
                continue
        for mark, count in Counter(marks).items():
            if count > 1:
                err(f"step '{step.id}': bookmark '{mark}' is defined {count} times")
            if mark in seen_bookmarks and seen_bookmarks[mark] != step.id:
                err(f"step '{step.id}': bookmark '{mark}' is already used in step '{seen_bookmarks[mark]}'")
            seen_bookmarks.setdefault(mark, step.id)
        report.bookmarks[step.id] = marks
        used: set[str] = set()
        for index, action in enumerate(step.actions):
            where = _where("steps", step.id, index, action)
            if action.bookmark:
                if action.bookmark not in marks:
                    err(f"{where}: 'at' references unknown bookmark '{action.bookmark}'"
                        + (f" (defined: {', '.join(marks)})" if marks else " (narration has no bookmarks)"))
                used.add(action.bookmark)
            if action.at == "after_narration" and not step.narration:
                warn(f"{where}: 'after_narration' used in a step without narration")
            if action.setup_only:
                err(f"{where}: {action.action} is only allowed in setup/teardown")
            if action.sensitive:
                warn(f"{where}: sensitive action in a recorded step - enter credentials during setup instead")
        for mark in marks:
            if mark not in used:
                warn(f"step '{step.id}': bookmark '{mark}' is not used by any action")

    for phase, actions in (("setup", tutorial.setup), ("teardown", tutorial.teardown)):
        for index, action in enumerate(actions):
            if action.at is not None:
                err(f"{_where(phase, None, index, action)}: 'at' is only valid in recorded steps")

    # ---- per-action checks across all phases
    browser_ready = False
    for phase, step_id, index, action in tutorial.all_actions():
        where = _where(phase, step_id, index, action)
        name = action.action
        if name in ("browser.launch", "browser.connect"):
            browser_ready = True
        elif name == "browser.close":
            browser_ready = False
        elif name.startswith("browser.") and not browser_ready:
            err(f"{where}: no browser is open - add browser.launch or browser.connect before it")
        if isinstance(action, (BrowserGoto, BrowserLaunch)) and getattr(action, "url", None):
            if not host_allowed(action.url, settings.security.allowed_hosts, settings.security.allow_file_urls):
                err(f"{where}: host of '{action.url}' is not in security.allowed_hosts")
        image_paths: list[str] = []
        if isinstance(action, _ImageBase):
            image_paths.append(action.path)
        if isinstance(action, (DesktopClick, DesktopType, DesktopWaitFor, DesktopAssert)):
            target = getattr(action, "target", None)
            if target is not None and target.image:
                image_paths.append(target.image)
        for image in image_paths:
            if not resolved.resolve_path(image).is_file():
                err(f"{where}: image '{image}' not found")
        if isinstance(action, DesktopLaunch) and check_environment:
            exe = Path(action.executable)
            if exe.is_absolute() or os.sep in action.executable or "/" in action.executable:
                if not exe.is_file():
                    err(f"{where}: executable '{action.executable}' not found")
            elif shutil.which(action.executable) is None:
                warn(f"{where}: executable '{action.executable}' was not found on PATH")

    # ---- settings consistency
    if settings.browser.headless and settings.browser.interaction == "physical":
        if any(a.action.startswith("browser.") for _, _, _, a in tutorial.all_actions()):
            err("browser.headless requires browser.interaction: playwright (physical input needs a visible window)")
    branding = settings.branding
    for label, value in (("branding.intro", branding.intro), ("branding.outro", branding.outro)):
        if value and not resolved.resolve_path(value).is_file():
            err(f"{label}: file '{value}' not found")
    if branding.watermark.enabled:
        if not branding.watermark.image:
            err("branding.watermark.enabled requires branding.watermark.image")
        elif not resolved.resolve_path(branding.watermark.image).is_file():
            err(f"branding.watermark.image: file '{branding.watermark.image}' not found")
    if branding.music.enabled:
        if not branding.music.path:
            err("branding.music.enabled requires branding.music.path")
        elif not resolved.resolve_path(branding.music.path).is_file():
            err(f"branding.music.path: file '{branding.music.path}' not found")
    if settings.recording.format != "mkv":
        warn(f"recording.format is '{settings.recording.format}'; MKV is recommended (crash-safe)")
    if settings.speech.mode == "live" and settings.video.keep_recording_audio:
        warn("speech.mode 'live' with video.keep_recording_audio may duplicate narration in the output")
    if check_environment and settings.speech.provider == "azure":
        if not os.environ.get("AZURE_SPEECH_KEY") or not os.environ.get("AZURE_SPEECH_REGION"):
            warn("AZURE_SPEECH_KEY/AZURE_SPEECH_REGION are not set - narration cannot be synthesized "
                 "(use --mock-speech for offline previews)")
    if not any(step.narration for step in tutorial.steps):
        warn("no step has narration")
    return report
