# Implementation plan – TutorialGenerator v1.0

Source specification: `IMPLEMENTATION.md`. Progress is tracked in `IMPLEMENTATION_STATUS.md`.

## Starting point

The repository contained only `IMPLEMENTATION.md` (no code, no git history). Nothing was
overwritten. Python 3.13 (64-bit) was available; a project virtual environment `.venv` was
created. OBS Studio is installed; FFmpeg is not.

## Phases

| Phase | Scope | Main modules |
|---|---|---|
| 1 – Foundation | Project layout, packaging (`pip install -e .`, `tutorialgen`), Pydantic models, YAML loading with duplicate-key detection, profile/tutorial/CLI merging, `${VAR}` substitution, semantic validation, logging with redaction, `doctor`, VS Code integration, JSON Schema | `models.py`, `config.py`, `validation.py`, `cli.py`, `doctor.py`, `schema.py`, `utils/*` |
| 2 – Speech | SSML generation/validation, pronunciation dictionary, Azure provider (bookmarks, word boundaries, retries), mock provider, cache, playback | `speech/*` |
| 3 – Browser | Playwright controller, locators, physical pointer with viewport→screen conversion, typing, selects, waits, asserts, tabs, allowed hosts | `automation/browser.py`, `automation/mouse.py`, `automation/keyboard.py` |
| 4 – Timeline | Step planning (bookmarks/offsets/pre-move), sequential execution, actual timestamps, deviation reports, retries, cancellation, preview mode, failure cleanup | `timeline.py`, `engine.py` |
| 5 – Recording & video | OBS WebSocket 5 recorder, narration track, subtitles (SRT/VTT), FFmpeg composition, intro/outro, watermark, music, validation | `recording/*`, `video/*` |
| 6 – Desktop | pywinauto UIA controller, window/control/image/coordinate targets, owned-process cleanup, OpenCV image matching, click overlay | `automation/desktop.py`, `automation/image.py`, `automation/overlay.py` |
| 7 – Authoring & docs | Mouse/desktop/browser inspectors, image capture, schema, examples, README | `authoring.py`, `README.md`, `tutorials/` |

## Verified dependency versions (installed 2026-12-14)

pydantic 2.14, PyYAML 6.0, typer 0.29, rich 15.0, python-dotenv 1.2, playwright 1.66,
PyAutoGUI 0.9.54, pywinauto 0.6.9, opencv-python 5.1, numpy 2.5, mss 10.2,
azure-cognitiveservices-speech 1.53, obsws-python 1.8, pytest 9.2.

SDK APIs were checked against the installed packages: Azure `SpeechSynthesisBookmarkEventArgs`
(`audio_offset`, `text`), `SpeechSynthesisWordBoundaryEventArgs` (`audio_offset`, `duration`,
`boundary_type`, `text`), `CancellationErrorCode` members, `Riff48Khz16BitMonoPcm`;
obsws-python `ReqClient` methods (`get_record_status`, `start_record`, `stop_record`,
`get_video_settings`, `get_scene_list`, `set_current_program_scene`, `pause_record`, ...).

## Architectural decisions and assumptions

1. **Step-based timeline** (as specified): each step has its own clock origin; narration
   start times are recorded relative to the recording start and the final narration track
   is assembled afterwards. Delays lengthen the video rather than desynchronizing audio.
2. **Actions run strictly sequentially** in listed order. A scheduled action whose time has
   passed runs immediately and the deviation is reported; nothing is skipped.
3. **Pre-movement**: pointer actions start `movement_duration + pre_move_margin` before their
   scheduled time; the handler waits for the exact time right before the click.
4. **Mouse driver uses Win32 `SetCursorPos`/`SendInput`** instead of `pyautogui.moveTo`,
   because PyAutoGUI clamps coordinates to the primary monitor. PyAutoGUI's fail-safe check
   is still executed before every movement/click, and PyAutoGUI handles named keys.
5. **Unicode input** uses `SendInput` with `KEYEVENTF_UNICODE` (default) or clipboard paste
   with preservation/restoration of the clipboard's text content (non-text clipboard formats
   are not preserved – documented limitation).
6. **Viewport→screen conversion** finds Chromium's `Chrome_RenderWidgetHostHWND` whose
   client size equals `innerWidth/innerHeight × devicePixelRatio`; ambiguities are resolved
   by foreground window and, if needed, a temporary unique page title. A JavaScript
   estimate is the last-resort fallback (logged as a warning).
7. **Native `<select>`**: OS-drawn popups are not reliably automatable; the cursor moves to
   the control (visible), the click is highlighted and the option is set via the DOM.
   Custom dropdowns are opened and their option clicked physically.
8. **The process is per-monitor-DPI-aware (v2)**, so all Win32, pywinauto, mss and overlay
   coordinates are physical pixels.
9. **Click overlay**: a layered (`UpdateLayeredWindow`, per-pixel alpha), click-through,
   no-activate, topmost tool window on its own thread; radius scaled by the DPI of the
   monitor under the click. It is captured by OBS Display Capture.
10. **Narration track** is built in Python (numpy) from 16-bit PCM WAVs instead of an FFmpeg
    `adelay`/`amix` graph: deterministic, testable and independent of FFmpeg versions.
11. **Subtitles**: text from the authored narration, timing from Azure word boundaries,
    aligned with `difflib` so `<sub alias>` pronunciations never appear in subtitles.
12. **FFmpeg composition**: one pass for scale/pad/fps, watermark, burned subtitles, narration
    loudness normalization (`loudnorm`), optional music (`amix normalize=0`, needs FFmpeg ≥ 5.1)
    and soft subtitles (`mov_text`); intro/outro are re-encoded to identical parameters and
    joined with the concat demuxer (stream copy). The subtitles filter runs with FFmpeg's
    working directory set to the work folder to avoid Windows path escaping issues.
13. **OBS**: never modifies settings; only the program scene is switched and restored. The
    recording origin is computed from `GetRecordStatus.outputDuration` right after the
    output becomes active, which compensates for start-up latency.
14. **Mock speech provider** is part of the product (`--mock-speech`) to author and preview
    tutorials offline; it produces silent audio with estimated timing.
15. **Hooks** (`hook.run`) are argument lists without a shell and are restricted to
    setup/teardown; no destructive reset is implemented.
16. **Teardown after failures** is off by default (`run_teardown_on_failure`); owned
    applications are closed regardless.
17. **Single run per session** via a named mutex in the `Local\` namespace.
18. **License**: MIT was assumed for the `LICENSE` file – replace if your organization
    requires a different license.
19. **Euro-Office CDP**: not verified (no Euro-Office installation available). Chromium/CEF
    based desktop applications commonly accept `--remote-debugging-port=<port>`; if Euro-Office
    Desktop does, its embedded web UI can be automated with `browser.connect` (`cdp_url`).
    This is optional; desktop automation does not depend on it.
