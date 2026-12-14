# Implementation status – TutorialGenerator v1.0

Last updated: 2026-12-14. Plan and design decisions: `IMPLEMENTATION_PLAN.md`.

Legend: **Done** = implemented and covered by automated tests (mostly with mocks/fakes).
**Verified for real** = also exercised against the real external system on the development
machine. **Not verified** = implemented and mock-tested only; needs manual verification.

## Summary

| Phase | Status | Verified for real |
|---|---|---|
| 1 – Foundation (models, config, validation, CLI, doctor, logging, schema, VS Code) | Done | Yes – CLI commands run on Windows 11 |
| 2 – Speech (SSML, pronunciations, Azure, mock, cache, playback) | Done | Mock provider only. **Azure not verified** (no credentials available) |
| 3 – Browser (Playwright, physical pointer, viewport→screen, typing, allowed hosts) | Done | Yes – local demo tutorial, headless and physical (see below) |
| 4 – Timeline (planning, bookmarks, pre-move, deviations, retries, cancellation, cleanup) | Done | Yes – in the physical browser preview |
| 5 – Recording & video (OBS, subtitles, narration track, FFmpeg composition) | Done | Subtitles/narration track yes. **OBS not verified** (OBS not running), **FFmpeg not verified** (not installed) |
| 6 – Desktop (pywinauto, image matching, overlay) | Done | Partly – window/control lookup and overlay smoke-tested; Notepad demo and **Euro-Office not verified** |
| 7 – Authoring & docs (inspectors, capture, examples, README) | Done | `inspect mouse` and `list` run for real |

## Automated tests

- `pytest`: **110 passed, 6 skipped**. The skipped tests are the opt-in integration tests
  (`--integration` plus the relevant marker/environment): real Azure, real OBS, real FFmpeg,
  desktop Notepad, and the physical (non-headless) browser test.
- `pyflakes src tests`: clean.
- `tutorialgen validate` passes for all three bundled tutorials (`create-case.yaml` needs the
  `OPENCASE_*` variables set; without them validation fails with a clear message).

## What was verified for real on the development machine

- `tutorialgen doctor`: Python, dependencies, Playwright Chromium, UI Automation, interactive
  session, file permissions OK. Reported correctly: missing Azure keys, OBS not reachable,
  FFmpeg missing, mixed DPI (100 % primary + 150 % secondary at negative coordinates), and the
  lock screen when the workstation was locked.
- `tutorialgen speech --mock-speech`, `list`, `cache info/clear`, `inspect mouse --once`.
- `tutorialgen preview tutorials/examples/browser-demo.yaml --mock-speech` in physical mode:
  9/9 steps, 17 actions, real mouse movement and clicks in headed Chromium, viewport origin
  found via the render widget (no fallback), clicks within 0–10 ms of their bookmarks. The one
  late action (`browser.scroll`, 0.82 s) was fixed afterwards by giving scroll actions a
  pre-move; that fix is covered by unit tests but the physical run was not repeated.
- Session mutex refuses a second concurrent run; click-highlight overlay draws on both monitors.
- Desktop controller against a real window (VS Code): window wait, control lookup, ambiguous
  match error ("add found_index") and not-found assertion messages.

## Remaining manual verification

1. **Azure AI Speech**: set `AZURE_SPEECH_KEY` and `AZURE_SPEECH_REGION`, run
   `tutorialgen speech tutorials/examples/browser-demo.yaml` and
   `pytest --integration azure`. Check bookmark offsets and Danish pronunciations.
2. **OBS**: start OBS, enable WebSocket server (Tools → WebSocket Server Settings), set
   `OBS_PASSWORD` (in `.env`), run `tutorialgen doctor` and `pytest --integration obs`.
   Confirm that an already running recording is never stopped and that a canvas/screen
   resolution mismatch is reported.
3. **FFmpeg**: install FFmpeg (with ffprobe) on PATH, run `pytest --integration ffmpeg`, then a
   full `tutorialgen generate` of the browser demo; inspect intro/outro, watermark, subtitles,
   loudness and faststart.
4. **Desktop demo**: `tutorialgen preview tutorials/examples/desktop-demo.yaml`. The Notepad
   edit control is targeted as `control_type: Document` – this is an assumption for the
   Windows 11 Notepad and must be confirmed with `tutorialgen inspect desktop`.
5. **Euro-Office / OpenCase**: not available on the development machine. `create-case.yaml`
   validates but has never run against a real OpenCase instance; its selectors come from the
   specification example and must be checked with `tutorialgen inspect browser`.
6. **Clipboard text input method** (`keyboard.method: clipboard`) is unit-tested with a fake
   clipboard only.

## Known assumptions

- License file is MIT; the specification did not name a license – change if needed.
- Recording uses the OBS scene/profile as configured by the user; TutorialGenerator never
  changes OBS configuration (when `recording.scene` is set it switches to that existing scene and restores the previous one afterwards).
