"""Environment diagnostics (``tutorialgen doctor``). Never prints secret values."""

from __future__ import annotations

import importlib.metadata
import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from tutorial_generator.models import Settings
from tutorial_generator.utils import win32

__all__ = ["CheckResult", "run_doctor", "REQUIRED_PACKAGES"]

REQUIRED_PACKAGES = {
    "pydantic": "pydantic",
    "PyYAML": "yaml",
    "typer": "typer",
    "rich": "rich",
    "python-dotenv": "dotenv",
    "playwright": "playwright",
    "PyAutoGUI": "pyautogui",
    "pywinauto": "pywinauto",
    "opencv-python": "cv2",
    "numpy": "numpy",
    "mss": "mss",
    "azure-cognitiveservices-speech": "azure.cognitiveservices.speech",
    "obsws-python": "obsws_python",
}


@dataclass
class CheckResult:
    name: str
    status: str  # ok | warn | fail | skip
    detail: str


def _check(name: str, func: Callable[[], tuple[str, str]]) -> CheckResult:
    try:
        status, detail = func()
    except Exception as exc:  # noqa: BLE001 - every check reports its own failure
        status, detail = "fail", f"{type(exc).__name__}: {exc}"
    return CheckResult(name, status, detail)


def _python() -> tuple[str, str]:
    version = sys.version.split()[0]
    return ("ok" if sys.version_info >= (3, 12) else "fail"), f"Python {version} ({sys.executable})"


def _packages() -> tuple[str, str]:
    missing, found = [], []
    for dist, module in REQUIRED_PACKAGES.items():
        try:
            __import__(module)
            found.append(f"{dist} {importlib.metadata.version(dist)}")
        except Exception:  # noqa: BLE001
            missing.append(dist)
    if missing:
        return "fail", "missing: " + ", ".join(missing) + " (run: pip install -e .)"
    return "ok", f"{len(found)} packages installed"


def _playwright(settings: Settings) -> Callable[[], tuple[str, str]]:
    def check() -> tuple[str, str]:
        from playwright.sync_api import sync_playwright

        engine = settings.browser.engine
        with sync_playwright() as pw:
            if engine == "chromium":
                path = Path(pw.chromium.executable_path)
                if path.is_file():
                    return "ok", f"Chromium installed ({path.parent.name})"
                return "fail", "Chromium is not installed (run: python -m playwright install chromium)"
            browser = pw.chromium.launch(channel=engine, headless=True)
            version = browser.version
            browser.close()
            return "ok", f"{engine} {version} available"

    return check


def _azure(settings: Settings, offline: bool) -> Callable[[], tuple[str, str]]:
    def check() -> tuple[str, str]:
        if settings.speech.provider == "mock":
            return "skip", "speech.provider is 'mock'"
        key, region = os.environ.get("AZURE_SPEECH_KEY"), os.environ.get("AZURE_SPEECH_REGION")
        if not key or not region:
            missing = [n for n, v in (("AZURE_SPEECH_KEY", key), ("AZURE_SPEECH_REGION", region)) if not v]
            return "fail", f"not configured: {', '.join(missing)} missing"
        if offline:
            return "ok", f"configured (key set, region {region}); connectivity not tested (--offline)"
        from tutorial_generator.speech.azure import AzureSpeechProvider

        provider = AzureSpeechProvider(key, region, max_retries=0)
        return "ok", provider.check(settings.language, settings.speech.voice)

    return check


def _obs(settings: Settings, offline: bool) -> Callable[[], tuple[str, str]]:
    def check() -> tuple[str, str]:
        if settings.recording.provider != "obs":
            return "skip", "recording.provider is not 'obs'"
        if offline:
            return "skip", "not tested (--offline)"
        from tutorial_generator.recording.obs import ObsRecorder

        recorder = ObsRecorder(
            settings.recording,
            host=os.environ.get("OBS_HOST", "localhost"),
            port=int(os.environ.get("OBS_PORT", "4455")),
            password=os.environ.get("OBS_PASSWORD") or None,
        )
        try:
            result = recorder.check()
        finally:
            recorder.close()
        parts = result.details + [f"WARNING: {w}" for w in result.warnings] + [f"ERROR: {e}" for e in result.errors]
        status = "fail" if result.errors else ("warn" if result.warnings else "ok")
        return status, "; ".join(parts)

    return check


def _ffmpeg(settings: Settings) -> tuple[str, str]:
    from tutorial_generator.video.ffmpeg import FFmpeg

    ffmpeg = FFmpeg(settings.video.ffmpeg_path, settings.video.ffprobe_path)
    ffmpeg.require()
    major, minor = ffmpeg.version_tuple()
    version = ffmpeg.version()
    if (major, minor) < (5, 1) and major != 0:
        return "warn", f"{version} - FFmpeg 5.1 or newer is recommended (amix normalize option)"
    return "ok", f"{version}; ffprobe at {ffmpeg.ffprobe}"


def _desktop_automation() -> tuple[str, str]:
    if not win32.IS_WINDOWS:
        return "fail", "Windows desktop automation requires Windows"
    from pywinauto import Desktop

    windows = Desktop(backend="uia").windows()
    return "ok", f"UI Automation available ({len(windows)} top-level windows)"


def _session() -> tuple[str, str]:
    if not win32.IS_WINDOWS:
        return "fail", "not a Windows session"
    if not win32.is_input_desktop_available():
        return "fail", "no interactive input desktop (workstation locked or service session)"
    if win32.is_workstation_locked():
        return "fail", "the Windows lock screen is active - unlock the workstation before running tutorials"
    remote = " (remote desktop session - keep the window open and unminimized)" if win32.is_remote_session() else ""
    return "ok", "interactive desktop available" + remote


def _screens(settings: Settings) -> tuple[str, str]:
    monitors = win32.list_monitors()
    parts = []
    target = (settings.recording.width, settings.recording.height)
    matching = False
    for m in monitors:
        size = (m.rect.width, m.rect.height)
        matching |= size == target
        parts.append(
            f"#{m.index}{' primary' if m.primary else ''} {size[0]}x{size[1]} at ({m.rect.left},{m.rect.top}) "
            f"scale {m.scale * 100:.0f}%"
        )
    status = "ok" if matching else "warn"
    note = "" if matching else f" - no monitor matches the recording size {target[0]}x{target[1]}"
    return status, "; ".join(parts) + note


def _dpi() -> tuple[str, str]:
    mode = win32.enable_dpi_awareness()
    scales = sorted({m.scale for m in win32.list_monitors()})
    mixed = len(scales) > 1
    detail = f"process DPI awareness: {mode}; monitor scales: {', '.join(f'{s * 100:.0f}%' for s in scales)}"
    return ("warn" if mixed else "ok"), detail + (" (mixed DPI - supported, but record on one monitor)" if mixed else "")


def _writable(paths: list[Path]) -> Callable[[], tuple[str, str]]:
    def check() -> tuple[str, str]:
        problems = []
        for path in paths:
            try:
                path.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=path, delete=True) as handle:
                    handle.write(b"ok")
            except OSError as exc:
                problems.append(f"{path}: {exc}")
        if problems:
            return "fail", "; ".join(problems)
        return "ok", "writable: " + ", ".join(str(p) for p in paths)

    return check


def run_doctor(settings: Settings, project_root: Path, *, offline: bool = False) -> list[CheckResult]:
    output = (project_root / settings.output.directory).resolve()
    cache = (project_root / settings.speech.cache_dir).resolve()
    logs = (project_root / settings.output.diagnostics_directory).resolve()
    checks: list[tuple[str, Callable[[], tuple[str, str]]]] = [
        ("Python version", _python),
        ("Dependencies", _packages),
        ("Playwright browser", _playwright(settings)),
        ("Azure Speech", _azure(settings, offline)),
        ("OBS WebSocket", _obs(settings, offline)),
        ("FFmpeg / FFprobe", lambda: _ffmpeg(settings)),
        ("Desktop automation", _desktop_automation),
        ("Interactive session", _session),
        ("Screens", lambda: _screens(settings)),
        ("DPI scaling", _dpi),
        ("Output permissions", _writable([output, cache, logs])),
    ]
    return [_check(name, func) for name, func in checks]
