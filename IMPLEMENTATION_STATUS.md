# Implementation status – TutorialGenerator v1.0

Last updated: 2026-12-16. Plan and design decisions: `IMPLEMENTATION_PLAN.md`.

Legend: **Done** = implemented and covered by automated tests (mostly with mocks/fakes).
**Verified for real** = also exercised against the real external system on the development
machine. **Not verified** = implemented and mock-tested only; needs manual verification.

## Summary

| Phase | Status | Verified for real |
|---|---|---|
| 1 – Foundation (models, config, validation, CLI, doctor, logging, schema, VS Code) | Done | Yes – CLI commands run on Windows 11 |
| 2 – Speech (SSML, pronunciations, Azure, mock, cache, playback) | Done | Yes – Azure AI Speech in `swedencentral` and `westeurope` (see below) |
| 3 – Browser (Playwright, physical pointer, viewport→screen, typing, allowed hosts) | Done | Yes – local demo tutorial and 17 OpenCase tutorials on test01.opencase.dk |
| 4 – Timeline (planning, bookmarks, pre-move, deviations, retries, cancellation, cleanup) | Done | Yes – in the OpenCase `generate` runs |
| 5 – Recording & video (OBS, subtitles, narration track, FFmpeg composition) | Done | Yes – OBS recording and FFmpeg composition in full `generate` runs |
| 6 – Desktop (pywinauto, image matching, overlay) | Done | Partly – image matching (`image.click`) in the Euro-Office web editor, overlay, window/control lookup; **Notepad desktop demo not verified** |
| 7 – Authoring & docs (inspectors, capture, examples, README) | Done | `inspect mouse` and `list` run for real |

## Automated tests

- `pytest`: **117 passed, 6 skipped**. The skipped tests are the opt-in integration tests
  (`--integration <suites>`): real Azure, real OBS, real FFmpeg, desktop Notepad, and the
  physical (non-headless) browser test.
- `pytest --integration azure,ffmpeg`: **119 passed, 4 skipped** (2026-12-16; the skipped
  tests are OBS, desktop and the physical browser test).
- `pyflakes src tests scripts`: clean.
- `tutorialgen validate` passes for the bundled examples and all OpenCase tutorials when the
  `OPENCASE_*`/`DEMO_*` variables are set (missing variables fail with a clear message).

## What was verified for real on the development machine

- **`tutorialgen doctor`**: Python, dependencies, Playwright, UI Automation, interactive
  session, file permissions, Azure keys, OBS connection (OBS 33.0.3 / WebSocket 5.7.6),
  FFmpeg, mixed DPI and the lock screen are all reported correctly.
- **Azure AI Speech** (`scripts/voice_test.py`, `tutorialgen speech`, `generate`): synthesis,
  SSML, pronunciation dictionary (`alias`) and the speech cache. Measured for Danish voices in
  `swedencentral` and `westeurope`: only `da-DK-ChristelNeural` and `da-DK-JeppeNeural` report
  bookmarks and word timings; the Dragon HD and MAI voices report neither, so they cannot be
  used with bookmarks.
- **OBS**: recordings started and stopped by `generate`, scene `Tutorial` selected; an
  already running recording was not tested.
- **FFmpeg** 9.1: composition of all 17 OpenCase videos (narration, subtitles, loudness
  normalization); the noise floor (`video.noise_floor`) was measured on the decoded output
  (−70 dBFS RMS set → about −74 dBFS after AAC).
- **Browser on a real web application** (OpenCase/Nextcloud on test01.opencase.dk, Chrome
  with a persistent profile): all 17 OpenCase tutorials completed a full `generate` run.
  This covered new tabs (`switch_tab latest`, PDFs), vue-select dropdowns, async lists,
  scrolling into view, and the Euro-Office editor in nested iframes.
- **Image matching**: `image.click` with `dx`/`dy` to place the cursor in the Euro-Office
  document canvas (no DOM text).
- **Local browser demo**: `preview tutorials/examples/browser-demo.yaml` in physical mode;
  clicks within 0–10 ms of their bookmarks.
- Session mutex refuses a second concurrent run; the click highlight draws on both monitors.

### Fixes made after testing against real systems

These were found in the OpenCase runs and are covered by unit or browser tests:

- Playwright events are pumped while the timeline waits. Without this, routed requests
  stalled, and Euro-Office stayed a blank page.
- Pointer targets aim at the visible part of an element and stay inside the viewport, so the
  taskbar never appears.
- `wait_for` accepts several matches.
- `type` with `click` waits `keyboard.click_settle` and re-focuses the field if needed, so
  keystrokes are not lost.
- Chrome runs with its sandbox enabled, so no `--no-sandbox` warning bar appears.
- The `video.noise_floor` option prevents playback devices from clipping first syllables.

## Remaining manual verification

1. **OBS safety cases**: confirm that an already running recording is never stopped
   (`pytest --integration obs`), and that a canvas/screen resolution mismatch is reported.
2. **Desktop demo**: `tutorialgen preview tutorials/examples/desktop-demo.yaml`. The Notepad
   edit control is targeted as `control_type: Document`. This is an assumption for the
   Windows 11 Notepad and must be confirmed with `tutorialgen inspect desktop`.
3. **Euro-Office as a desktop application**: only the web editor inside OpenCase was tested.
4. **Clipboard text input method** (`keyboard.method: clipboard`) is unit-tested with a fake
   clipboard only.

## Known issues and limitations

- **Diagnostic screenshots** (`logs/diagnostics/`) capture the whole desktop, including
  other windows and monitors. Do not share them without checking their content.
- **OBS settings:** the development machine records at 60 fps into `.mp4`, but the profile
  expects 30 fps and `mkv`. Each run logs a warning. The composition still works.
- **Sensitive data typed in recorded steps** is visible in the video (for example the CPR
  number in `17-search-citizen`). The validator warns, but it cannot hide it.

## Known assumptions

- License file is MIT; the specification did not name a license – change if needed.
- Recording uses the OBS scene/profile as configured by the user. TutorialGenerator never
  changes OBS configuration. When `recording.scene` is set, it switches to that existing
  scene and restores the previous one afterwards.
