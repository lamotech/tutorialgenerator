# TutorialGenerator

TutorialGenerator produces narrated software tutorial videos from YAML files. It drives a
browser (Playwright) and Windows desktop applications (pywinauto/UI Automation) with the
**real, visible mouse cursor**, generates Danish (or any) narration with **Azure AI Speech**,
synchronizes UI actions to SSML bookmarks in the narration, records the screen with
**OBS Studio**, and composes an MP4 with **FFmpeg**, including subtitles, intro/outro and branding.

The engine is generic: nothing about OpenCase (the first use case) is hard-coded. A new
tutorial is a new YAML file.

```
YAML ──► validate ──► Azure TTS (cached WAV + bookmarks + word timings)
                         │
setup (not recorded) ──► OBS start ──► steps: narration ▸ actions at bookmarks ──► OBS stop
                                                                                     │
teardown (not recorded) ◄────────────────────────────────────────────────────────────┘
        │
        └──► narration track + SRT/VTT + intro/outro/watermark ──► FFmpeg ──► MP4 (validated)
```

---

## Contents

1. [Installation](#1-installation)
2. [Quick start](#2-quick-start)
3. [Configuration](#3-configuration)
4. [Writing tutorials](#4-writing-tutorials)
5. [Action reference](#5-action-reference)
6. [Narration, SSML and synchronization](#6-narration-ssml-and-synchronization)
7. [OBS Studio setup](#7-obs-studio-setup)
8. [Command-line reference](#8-command-line-reference)
9. [Authoring tools](#9-authoring-tools)
10. [Output, logs and reports](#10-output-logs-and-reports)
11. [Safety, security and emergency stop](#11-safety-security-and-emergency-stop)
12. [VS Code](#12-vs-code)
13. [Testing](#13-testing)
14. [Architecture](#14-architecture)
15. [Troubleshooting](#15-troubleshooting)

---

## 1. Installation

Requirements: Windows 11, Python 3.12+, an interactive (unlocked) desktop session.

```powershell
cd C:\Projects\TutorialGenerator
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
python -m playwright install chromium      # or use browser.engine: chrome / msedge
winget install Gyan.FFmpeg                 # FFmpeg + FFprobe 5.1 or newer, on PATH
copy .env.example .env                     # then fill in credentials
tutorialgen doctor
```

External software:

| Component | Needed for | Notes |
|---|---|---|
| Azure AI Speech resource | `speech`, `preview`, `generate` | `AZURE_SPEECH_KEY`, `AZURE_SPEECH_REGION`. Use `--mock-speech` without Azure. |
| OBS Studio 28+ (WebSocket 5.x built in) | `generate` | See [OBS setup](#7-obs-studio-setup). |
| FFmpeg/FFprobe ≥ 5.1 | `generate` | On PATH or `video.ffmpeg_path`/`video.ffprobe_path`. |
| Chromium/Chrome/Edge | browser tutorials | Playwright Chromium, or installed Chrome/Edge via `browser.engine`. |

### Credentials

Credentials are read **only** from environment variables or the untracked `.env` file
(`.env` is git-ignored). Values of variables whose names contain `KEY`, `PASSWORD`,
`SECRET`, `TOKEN` or `CREDENTIAL` are automatically redacted from logs and reports.

```dotenv
AZURE_SPEECH_KEY=...
AZURE_SPEECH_REGION=westeurope
OBS_HOST=localhost
OBS_PORT=4455
OBS_PASSWORD=...
OPENCASE_BASE_URL=https://demo.opencase.dk
OPENCASE_USERNAME=demo-user
OPENCASE_PASSWORD=...
```

## 2. Quick start

```powershell
# 1. Validate (YAML, actions, variables, SSML, bookmarks, assets)
tutorialgen validate tutorials/examples/browser-demo.yaml

# 2. Narration only (WAV + timing JSON), no UI automation
tutorialgen speech tutorials/examples/browser-demo.yaml

# 3. Dry run: narration + automation, no recording   (--mock-speech works offline)
tutorialgen preview tutorials/examples/browser-demo.yaml --mock-speech

# 4. Full production: record with OBS and compose the MP4
tutorialgen generate tutorials/examples/browser-demo.yaml
```

`tutorials/examples/browser-demo.yaml` runs against a local test page
(`tests/fixtures/demo-app/`) and needs no network. `tutorials/examples/desktop-demo.yaml`
uses Windows Notepad. `tutorials/opencase/create-case.yaml` is the OpenCase example and
needs the `OPENCASE_*` variables.

> While `preview`/`generate` run, **do not touch the mouse or keyboard**. Stop with
> **Ctrl+Shift+F12** (works while another window has focus), by moving the cursor into a
> corner of the primary screen (PyAutoGUI fail-safe), or with Ctrl+C in the terminal.

## 3. Configuration

Precedence (highest first):

1. Command-line options (`--voice`, `--output`, `--no-cache`, `--narration-mode`, `--mock-speech`, `--var`, ...)
2. Tutorial file (top-level sections `speech:`, `browser:`, `mouse:`, ...)
3. Profile (`profiles/<name>.yaml`, selected by the tutorial's `profile:` or `--profile`)
4. Application defaults

Every value is validated with Pydantic; errors name the file, step ID and property, e.g.

```
tutorials/x.yaml: 2 validation problem(s):
  - step 'save-case': actions[0]<browser.click>.selectr: unknown property
  - step 'enter-title': actions[0]: 'at' references unknown bookmark 'title' (defined: enter_title)
```

### Profile sections

| Section | Important keys (defaults) |
|---|---|
| `language` | `da-DK` |
| `speech` | `provider: azure` (`mock`), `voice: da-DK-ChristelNeural`, `rate`, `pitch`, `volume`, `cache: true`, `cache_dir: cache/speech`, `mode: postprocess` (`live`), `sample_rate: 48000`, `max_retries: 4`, `pronunciations: {}` |
| `browser` | `engine: chromium` (`chrome`, `msedge`), `headless: false`, `maximize: true`, `zoom: 100`, `interaction: physical` (`playwright`), `typing: playwright` (`os`), `test_id_attribute: data-testid`, `locale`, `args`, `user_data_dir`, `ignore_https_errors` |
| `mouse` | `movement_duration: 0.7`, `movement_style: ease_in_out`, `curvature: 0.08`, `highlight_clicks: true`, `highlight_color: "#FFCC00"`, `highlight_radius: 24`, `highlight_duration: 0.4`, `pre_move_margin: 0.15` |
| `keyboard` | `typing_delay_ms: 65`, `jitter: 0.25`, `unicode_method: sendinput`, `click_settle: 0.3` (pause between clicking into a field and typing) (`clipboard`) |
| `desktop` | `backend: uia` (`win32`), `close_owned_on_failure: true` |
| `recording` | `provider: obs` (`none`), `scene: Tutorial`, `restore_scene: true`, `width: 1920`, `height: 1080`, `fps: 30`, `format: mkv`, `strict_resolution: false` |
| `video` | `codec: libx264`, `quality: 20` (CRF), `preset: medium`, `audio_bitrate: 192k`, `subtitles: true`, `embed_subtitles: true`, `burn_subtitles: false`, `normalize_audio: true`, `loudness_target: -16`, `noise_floor: null` (e.g. `-70`), `width/height/fps` (default = recording) |
| `subtitles` | `max_chars_per_line: 42`, `max_lines: 2`, `min_duration: 1.0`, `max_duration: 7.0`, `font_size: 22` |
| `timing` | `default_action_delay: 0.5`, `default_step_delay: 0.8`, `default_timeout: 30`, `initial_delay: 1`, `final_delay: 2`, `sync_tolerance: 0.25`, `retries: 0`, `retry_delay: 1` |
| `output` | `directory: output`, `keep_raw_recording: false`, `diagnostics_directory: logs/diagnostics` |
| `branding` | `intro`, `outro`, `watermark: {enabled, image, position, opacity, margin, width}`, `music: {enabled: false, path, volume}` |
| `security` | `allowed_hosts: []`, `allow_file_urls: true`, `secret_env_patterns` |

The complete, documented schema is in `schemas/profile.schema.json` (regenerate with
`tutorialgen schema`).

### Variables

`${NAME}` is substituted everywhere in a tutorial. Lookup order: tutorial `variables:`,
built-ins, environment. A missing variable fails validation. `$${` produces a literal `${`.

Built-ins: `project_root`, `project_root_uri`, `tutorial_dir`, `tutorial_dir_uri`, `tutorial_file`.

```yaml
variables:
  case_title: "Ansøgning om byggetilladelse"
  login_url: "${OPENCASE_BASE_URL}/login"     # variables may use environment variables
```

Override from the command line: `--var case_title="Ny titel"`.

## 4. Writing tutorials

```yaml
# yaml-language-server: $schema=../../schemas/tutorial.schema.json
version: 1
id: create-case                      # unique; used for output folders
title: "Opret en sag i OpenCase"
description: "Sådan opretter du en ny sag."
language: da-DK
profile: default
variables: { case_title: "Ansøgning om byggetilladelse" }
speech: { voice: da-DK-ChristelNeural }   # any profile section can be overridden
branding:
  intro: assets/intro/opencase-intro.mp4
  outro: assets/outro/opencase-outro.mp4

setup:                               # runs BEFORE recording (login, navigation, data)
  - action: browser.launch
  - action: browser.goto
    url: "${OPENCASE_BASE_URL}"

steps:                               # recorded
  - id: open-create-case
    narration: >
      Klik på knappen Ny sag.
      <bookmark mark="open_dialog"/>
    actions:
      - action: browser.click
        at: open_dialog              # click happens exactly when the narrator says it
        target: { role: button, name: "Ny sag" }
      - action: browser.wait_for     # sequential: runs right after the click
        target: { test_id: case-title }
    wait_after: 1

teardown:                            # runs AFTER recording stops
  - action: browser.close
```

Rules checked before anything runs: unique step IDs, known actions, no unknown properties,
valid SSML, unique bookmarks, every `at:` bookmark exists, referenced files exist,
`hook.run` only in setup/teardown, browser actions only after `browser.launch/connect`,
navigation targets allowed by `security.allowed_hosts`.

**Credentials and login belong in `setup`** (they are never recorded). Mark such actions
`sensitive: true` so their values are redacted.

Common action properties:

| Property | Meaning |
|---|---|
| `at` | Bookmark name, seconds from step start (`2.5`), `after_narration` or `step_start`. Omit to run after the previous action. |
| `offset` | Seconds added to `at` (may be negative). |
| `delay_before` | Pause before a sequential action (default `timing.default_action_delay`). |
| `timeout` | Seconds for waits/lookups (default `timing.default_timeout`). |
| `retries`, `retry_delay` | Retry policy. Without `retries`, only non-destructive actions (waits, asserts, hover, goto, ...) use `timing.retries`; clicks/typing/submits are never retried automatically. |
| `sensitive` | Redact the action's text/value in logs and reports. |
| `pre_move` | Pointer actions: start moving early so the click lands on `at` (default `true`). |
| `description` | Free text for logs. |

## 5. Action reference

### Browser (`browser.*`)

Element targets (`target:`; `selector:` is a CSS shorthand) – give exactly one locator:

| Locator | Example |
|---|---|
| `selector` / `css` | `selector: '[data-testid="new-case"]'` |
| `xpath` | `xpath: "//button[.='Gem']"` |
| `role` + `name` | `{ role: button, name: "Ny sag" }` (accessible role and name – preferred) |
| `text` | `{ text: "Opret sag", exact: true }` |
| `test_id` | `{ test_id: case-title }` (attribute from `browser.test_id_attribute`) |
| `label` | `{ label: "Titel" }` |
| `placeholder` | `{ placeholder: "Søg" }` |
| `alt_text`, `title` | image alt text / title attribute |
| modifiers | `frame: "#editor-iframe"` (or a list for nested frames), `has_text`, `nth` (0-based, -1 = last), `exact` |

| Action | Properties |
|---|---|
| `browser.launch` | `engine`, `url` |
| `browser.connect` | `cdp_url` (default `http://localhost:9222`), `page_url_contains` |
| `browser.goto` | `url`, `wait_until` (`load`, `domcontentloaded`, `networkidle`, `commit`) |
| `browser.click` / `browser.double_click` | target, `button`, `position: {x, y}`, `expect: {...}` |
| `browser.hover` | target, `position` |
| `browser.type` | target, `text`, `delay_ms`, `clear`, `click` (default true) |
| `browser.fill` | target, `value` (instant, for setup) |
| `browser.select` | target, `value` / `label` / `index` (native `<select>`), or `value`/`label`/`option: {target}` (custom dropdowns: opens the dropdown, then clicks the option; default option locator is `role=option` with that name) |
| `browser.press` | `keys` (`Enter`, `Control+S`, `["ctrl", "s"]`), optional target, `presses` |
| `browser.scroll` | optional target, `delta_y`, `delta_x`, `duration`, `into_view` (smooth wheel scroll just far enough to show the whole target, e.g. a list below the window edge) |
| `browser.wait_for` | target + `state` (`visible`, `hidden`, `attached`, `detached`) and/or `load_state`. Without `nth` several matches are fine: `visible`/`attached` wait for any match, `hidden`/`detached` until no match is left |
| `browser.wait_for_url` | `url` (glob, e.g. `**/cases/*`) or `url_regex` |
| `browser.switch_tab` | `index`, `url_contains`, `title_contains` or `latest: true` (the newest tab opened since the last switch; with `wait_timeout` it waits for that tab to appear, e.g. after a click that opens a PDF in a new tab); `wait_timeout` |
| `browser.assert` | optional target + `visible`, `enabled`, `checked`, `text`, `contains_text`, `value`, `count`, `url_contains`, `url_regex`, `title_contains` |
| `browser.screenshot` | `path`, `full_page`, optional target (saved in the run's `screenshots/`) |
| `browser.close` | – (closes only a browser launched by this run; CDP connections are just disconnected) |

How a recorded click works: locate → wait visible and enabled → scroll into view → wait
until the bounding box is stable → convert viewport to physical screen coordinates →
bring the window to the front → move the physical cursor along an eased curve → (optional)
click highlight → click → verify `expect`. The conversion uses the actual screen position
of Chromium's render widget and `devicePixelRatio`, so browser chrome, window position,
multiple monitors, mixed DPI and browser zoom are handled. Native `<select>` popups are
drawn by the OS and cannot be automated reliably: the cursor moves to the control, the
click is highlighted and the option is selected through the DOM.

Without `position`, the cursor aims at the centre of the element's *visible* part, so hovering
a panel taller than the window points at the middle of what is on screen. Every target point
(also one given by `position`) is kept at least 8 px inside the page area, so the cursor never
reaches the screen edge and never brings up an auto-hidden Windows taskbar; when a point is
moved inside, the log says so. To point at a specific spot of a large element, use a more
specific selector or `position`.

`interaction: playwright` uses Playwright's synthetic mouse instead (headless/CI use;
not visible in recordings).

### Reusing a login (persistent browser profile)

`browser.launch` normally starts an empty browser profile. With `browser.user_data_dir` it
uses a profile folder that keeps cookies between runs, so you log in once by hand and the
tutorial needs no credentials. `tutorials/opencase/create-case.yaml` works this way:

```yaml
browser:
  engine: chrome                                    # same browser as used for the login below
  user_data_dir: "${project_root}/.browser-profile" # in .gitignore - it holds login cookies
```

Log in once (and again whenever the session has expired):

```powershell
& "C:\Program Files\Google\Chrome\Application\chrome.exe" --user-data-dir=C:\Projects\TutorialGenerator\.browser-profile
```

Log in to OpenCase, then close **all** windows of that browser – the profile is locked while
it is open, and `browser.launch` then fails. Notes:

- Your everyday browser profile cannot be used (it is locked while open, and Chrome blocks
  automation of the default profile). Keep this profile clean: its bookmarks bar and
  extensions are visible in recordings.
- If the application only uses session cookies (deleted when the browser closes), the login
  does not survive; use `browser.connect` to a browser you started with
  `--remote-debugging-port=9222 --user-data-dir=...` instead, or log in with `browser.fill`
  and `sensitive: true` in `setup:`.
- The setup ends with a `browser.wait_for` on an element that only exists when logged in, so
  an expired session fails fast, before recording starts.

### Desktop (`desktop.*`)

Window selection (on the action): `window_title`, `window_title_regex`, `process_id`.
Without these the last used window is used.

Control targets (`target:`) – one kind per target:

| Kind | Properties |
|---|---|
| UI Automation (preferred) | `automation_id`, `control_type`, `name`, `name_regex`, `class_name`, `found_index` |
| Image | `image`, `confidence` |
| Absolute screen coordinates | `x`, `y` (physical pixels) |
| Window-relative coordinates | `rel_x`, `rel_y` |

| Action | Properties |
|---|---|
| `desktop.launch` | `executable`, `args`, `cwd`, window selection (waited for), `wait_for_window` |
| `desktop.connect` | window selection or `path` of the running executable |
| `desktop.activate`, `desktop.maximize` | window selection |
| `desktop.click`, `desktop.double_click` | window selection, `target`, `button` |
| `desktop.type` | `text`, optional `target` (clicked first), `delay_ms` |
| `desktop.press` | `keys` (`ctrl+s`, `["alt", "f4"]`), `presses` |
| `desktop.wait_for` | window and/or `target`, `state` (`exists`, `visible`, `enabled`, `ready`, `gone`) |
| `desktop.assert` | window/`target` + `exists`, `visible`, `enabled`, `text`, `contains_text` |
| `desktop.close` | window selection, `force` (terminate if it does not close) |

### Generic input

```yaml
- { action: mouse.move, x: 500, y: 300, duration: 0.8, style: ease_in_out }
- { action: mouse.click, x: 500, y: 300, button: left }     # x/y optional
- { action: mouse.double_click }
- { action: mouse.scroll, amount: -3 }                      # wheel notches, negative = down
- { action: mouse.drag, x: 800, y: 500, duration: 1.2 }     # from the cursor or from_x/from_y
- { action: keyboard.type, text: "Dette er et eksempel - æøå ÆØÅ.", delay_ms: 70 }
- { action: keyboard.press, keys: ["ctrl", "s"] }
- { action: wait, seconds: 2 }
```

Unicode text is typed with Windows `SendInput` + `KEYEVENTF_UNICODE` (keyboard-layout
independent). `keyboard.unicode_method: clipboard` pastes character by character instead
and restores the previous clipboard text afterwards.

### Images (`image.*`, OpenCV)

```yaml
- action: image.click
  path: assets/images/opencase-plugin.png
  confidence: 0.9
  timeout: 15
  window_title_regex: ".*Euro-Office.*"      # or region: {left, top, width, height}
  scales: [1.0, 1.25, 1.5]                   # optional, for other DPI settings
```

`image.click` (`button`, `double`), `image.hover`, `image.wait_for` (`state: appear|disappear`).
`image.click` and `image.hover` take `dx`/`dy`: pixels right/down from the centre of the match,
e.g. `dy: 34` to click in the line below a captured piece of text (canvas-based editors such as
Euro-Office have no selectable text elements).
On failure a screenshot is written to `logs/diagnostics/...`. Prefer UI Automation or
browser selectors; images are a fallback. Capture templates with `tutorialgen inspect capture`.

### Hooks

```yaml
setup:
  - action: hook.run
    command: ["powershell", "-File", "scripts/reset-demo.ps1"]   # no shell; argument list
    cwd: .
    timeout: 120
```

Only allowed in setup/teardown. TutorialGenerator ships no destructive reset logic.

## 6. Narration, SSML and synchronization

Narration is plain text with optional inline SSML: `bookmark`, `break`, `prosody`,
`phoneme`, `sub`, `say-as`, `emphasis`, `lang`, `p`, `s`. Text is XML-escaped
automatically (write `&` and `<` freely); unknown elements and malformed SSML are rejected
before anything is sent to Azure. The narration is wrapped like this:

```xml
<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="da-DK">
  <voice name="da-DK-ChristelNeural">
    <prosody rate="-10%">
      Klik på knappen Ny sag. <bookmark mark="click"/>
    </prosody>
  </voice>
</speak>
```

**Pronunciation dictionary** (`speech.pronunciations`): a string value becomes
`<sub alias>`, or give `{phoneme: "...", alphabet: ipa}`. Matching is whole-word and
case-sensitive unless `case_sensitive: false`. Subtitles always show the written form.

**Per-step voice**: `speech: { voice: da-DK-JeppeNeural, rate: "-5%" }` on a step.

**Caching**: audio + metadata are stored in `cache/speech/<sha256>.wav|json`. The key
covers provider, voice, language, full SSML, rate, pitch, volume, audio format and
provider settings – never credentials. `--no-cache` bypasses, `tutorialgen cache clear` empties.

**Timing model** (step-based, monotonic clock):

1. All narration is synthesized before recording; bookmark and word offsets come from
   Azure's audio offsets (100 ns ticks → seconds), never from event arrival time.
2. Each step starts its narration and schedules its actions relative to the step start:
   bookmark time (+`offset`), numeric seconds, `after_narration` or sequential.
3. Pointer actions start moving `movement_duration + pre_move_margin` early so the click
   itself lands on the bookmark.
4. Actions never run concurrently. If an action is delayed (slow page, previous action), it
   runs as soon as possible; the deviation is recorded and reported when it exceeds
   `timing.sync_tolerance`. Nothing is skipped.
5. The step ends when the narration and all actions are done, plus `wait_after`.
6. The actual start of each narration segment (relative to the recording start) is
   recorded; after recording the narration track is built by placing each WAV at that time.
   Loading delays therefore lengthen the video instead of drifting the audio.

`speech.mode: postprocess` (default) plays nothing during execution. `live` also plays the
narration through the speakers (useful for previews); the final video still uses the
generated WAV files and the recording's own audio is discarded unless
`video.keep_recording_audio: true`, so narration is never duplicated.

### Trying voices

`scripts/voice_test.py` synthesizes a sample text with several voices, rates and pitches,
using the profile's pronunciations, saves the WAV files in `output/voice-test/<timestamp>/`
and plays them one after another:

```powershell
.venv\Scripts\python scripts\voice_test.py --list                     # voices for da-DK
.venv\Scripts\python scripts\voice_test.py                            # all voices, sample text
.venv\Scripts\python scripts\voice_test.py --voice da-DK-JeppeNeural --rate -10% --rate 0% --pitch -2st
.venv\Scripts\python scripts\voice_test.py --tutorial tutorials\opencase\01-overview.yaml --step introduction
```

For each voice it reports whether bookmarks and word timings come back. Tutorials need
bookmarks for timed actions (`at: <bookmark>`); without word timings subtitle timing is only
estimated (spread evenly over each sentence). On
2026-12-14 the `da-DK-ChristelNeural` and `da-DK-JeppeNeural` voices reported both, while
the newer `…:DragonLatestNeural` and `…:MAI-Voice-2.1` voices reported neither. Those voices
fail with tutorials that use bookmarks.

## 7. OBS Studio setup

TutorialGenerator never changes OBS settings. It only switches the program scene (and
switches back afterwards) and starts/stops a recording it started itself. If OBS is already
recording, the run fails instead of interfering.

1. Install OBS Studio 28 or newer (WebSocket 5.x is built in).
2. **Tools → WebSocket Server Settings**: enable the server, port `4455`, set a password and
   put it in `.env` as `OBS_PASSWORD`.
3. **Settings → Video**: Base (canvas) and Output resolution `1920x1080` (or your
   `recording.width/height`), FPS `30`. `tutorialgen doctor` reports mismatches.
4. **Settings → Output → Recording**: format **Matroska (.mkv)** (crash-safe), encoder of
   your choice (x264/NVENC), a recording path with enough space.
5. **Settings → Audio**: disable Desktop Audio and Mic/Aux for the scene (narration is added
   afterwards).
6. Create a scene named **`Tutorial`** (or set `recording.scene`) with a **Display Capture**
   source for the monitor the tutorial runs on, with **Capture Cursor** enabled. Use Display
   Capture (not Window Capture) so that browser windows, desktop applications, tab
   switches and the click highlight overlay are all captured.
7. Run the browser and applications on that monitor (the primary monitor is the default
   for new windows).
8. `tutorialgen doctor` should show OBS as OK.

## 8. Command-line reference

| Command | Purpose |
|---|---|
| `tutorialgen validate FILE [--strict]` | Validate configuration, actions, variables, SSML, bookmarks and assets |
| `tutorialgen doctor [--offline] [--tutorial FILE]` | Environment checks (Python, packages, Playwright, Azure, OBS, FFmpeg, UI Automation, session, screens, DPI, permissions) |
| `tutorialgen speech FILE` | Narration WAV + timing metadata only |
| `tutorialgen preview FILE` | Narration + automation, no recording/video |
| `tutorialgen generate FILE` | Everything: narration, automation, OBS recording, MP4 |
| `tutorialgen generate-all DIR [--stop-on-error]` | Generate all tutorials in a directory sequentially |
| `tutorialgen list [DIR]` | List tutorials and their validity |
| `tutorialgen cache clear` / `cache info` | Speech cache maintenance |
| `tutorialgen inspect mouse\|desktop\|browser\|capture` | Authoring tools |
| `tutorialgen schema` | Regenerate the JSON schemas for VS Code |

Common options: `--profile`, `--voice`, `--output`, `--no-cache`, `--narration-mode
postprocess|live`, `--mock-speech`, `--var KEY=VALUE`, `--interaction physical|playwright`
(preview), `--keep-raw/--no-keep-raw` (generate), and global `-v/--verbose`,
`--project-root`, `--env-file`.

Exit codes: `0` success, `1` run failure, `2` configuration/validation error, `130` cancelled.

## 9. Authoring tools

* **`tutorialgen inspect mouse`** – live cursor position, monitor, DPI scaling, active window
  and window-relative coordinates, with YAML snippets. `--once` prints one snapshot.
* **`tutorialgen inspect desktop`** – hover over a control; after 3 s its UI Automation
  properties (AutomationId, ControlType, Name, ClassName, rectangle, process) and a
  suggested `desktop.click` are printed. `-w ".*Euro-Office.*" --depth 4` dumps a window's
  control tree.
* **`tutorialgen inspect browser [URL]`** – opens **Playwright Codegen**: click through the
  application and the inspector window shows the locator for each interaction. Prefer
  `get_by_role(...)`/`get_by_test_id(...)` and translate them to `target:`:
  `page.get_by_role("button", name="Ny sag")` → `target: {role: button, name: "Ny sag"}`.
  `--inspector` opens the **Playwright Inspector** instead (use *Pick locator* to hover
  elements). Both are standard Playwright tools (`python -m playwright codegen URL`).
* **`tutorialgen inspect capture [-o assets/images/x.png] [--region x,y,w,h]`** – takes a
  screenshot after 3 s, lets you drag a rectangle (Enter saves) and stores it as a template
  for `image.*` actions.

Selector advice: use accessible roles/names or dedicated `data-testid` attributes; avoid
generated CSS classes and positional XPath.

## 10. Output, logs and reports

```
output/
└── create-case/
    └── 2026-12-14_090000/
        ├── create-case.mp4        # H.264/AAC, faststart, soft subtitles (optional)
        ├── create-case.srt
        ├── create-case.vtt
        ├── execution.json         # machine-readable report
        ├── timeline.json          # planned vs actual time of every action and narration
        ├── tutorial.log           # detailed log (secrets redacted)
        ├── narration/             # <step>.wav + <step>.json, narration.json
        ├── screenshots/           # browser.screenshot output
        └── raw-recording.mkv      # kept on failure or with keep_raw_recording
logs/diagnostics/<tutorial>/<run>/ # failure and image-matching screenshots
```

`execution.json` contains `tutorial_id`, `status` (`success`/`failed`/`cancelled`),
`duration_seconds`, `steps_completed`, `actions_completed`, `speech_cache_hits/misses`,
`warnings`, `errors`, `timing_deviations`, `output`, `raw_recording` and recording/FFmpeg
status. The raw recording is deleted only after a successful, validated composition and only
if `output.keep_raw_recording` is false.

## 11. Safety, security and emergency stop

* Use dedicated demo/test environments and fictional data only – never real citizen data,
  CPR numbers, production documents or real credentials.
* `security.allowed_hosts` limits `browser.goto` and *every* top-level navigation (including
  link clicks) to the listed hosts (`*.example.com` wildcards supported).
* Login happens in `setup` (not recorded). `sensitive: true` and secret-looking environment
  variables are redacted from logs, `timeline.json` and `execution.json`. Password fields are
  masked by the browser in screenshots.
* Only one run per interactive desktop session (named mutex); a run refuses to start on a
  locked workstation.
* **Emergency stop**: Ctrl+Shift+F12 (global), PyAutoGUI fail-safe (cursor into a corner of
  the primary screen), or Ctrl+C. On any failure the engine stops actions, stops *its own*
  OBS recording and keeps it, stops playback, removes the overlay, releases pressed keys and
  buttons, takes a diagnostic screenshot, writes the log and report, closes only
  applications launched by the run and exits non-zero.

## 12. VS Code

Open the folder in VS Code and install the recommended extensions (Python, YAML, Playwright).

* `.vscode/settings.json` selects `.venv` and maps `schemas/tutorial.schema.json` to
  `tutorials/**/*.yaml` and `schemas/profile.schema.json` to `profiles/*.yaml`: you get
  completion of action names and properties, descriptions on hover and validation.
* **Run and Debug** configurations act on the *currently open YAML file*: validate,
  narration, preview (Azure or mock speech), generate, doctor, tests.
* **Terminal → Run Task** offers the same commands.
* After changing `models.py`, run `tutorialgen schema` (or the task) to refresh the schema.

## 13. Testing

```powershell
pytest -q                                   # unit + headless browser tests, no external services
pytest --integration ffmpeg                 # real FFmpeg composition
pytest --integration azure                  # real Azure Speech (needs credentials)
pytest --integration obs                    # real OBS recording (needs OBS running)
pytest --integration desktop                # moves the mouse: Notepad demo, clipboard
pytest --integration browser,desktop        # physical browser demo
```

Mock providers (`MockSpeechProvider`, `MockRecorder`, recording mouse/keyboard drivers,
fake FFmpeg) cover the engine end to end. `tests/fixtures/demo-app/` is the local test
application (buttons, inputs, native and custom dropdowns, modal dialog, scrollable list,
delayed loading, Unicode input and a second tab); `tutorials/examples/browser-demo.yaml` is
the complete tutorial for it and runs headless in the default test suite.

## 14. Architecture

```
src/tutorial_generator/
├── cli.py            Typer CLI
├── config.py         YAML loading, profile/tutorial/CLI merging, ${VAR} substitution
├── models.py         Pydantic models (settings, targets, 40 action types, steps)
├── validation.py     semantic validation (bookmarks, assets, hosts, ...)
├── engine.py         run orchestration, failure cleanup, reports
├── timeline.py       step scheduling, action runner (timeouts/retries), timing records
├── doctor.py         environment checks          ├── authoring.py  inspectors
├── schema.py         JSON Schema export
├── automation/       base (driver protocols, Win32 + test drivers), mouse, keyboard,
│                     browser (Playwright), desktop (pywinauto), image (OpenCV),
│                     overlay (click highlight), session (dispatch + cleanup)
├── speech/           ssml, base (provider protocol), azure, mock, cache, playback, service
├── recording/        base (Recorder protocol, null/mock), obs (WebSocket 5.x)
├── video/            ffmpeg (argument builders, runner, probe), subtitles, composer
└── utils/            logging (Rich, redaction), timing (clocks, cancellation),
                      environment (.env, variables, locks, emergency stop), win32 (ctypes)
```

External integrations sit behind small protocols (`SpeechProvider`, `Recorder`,
`MouseDriver`, `KeyboardDriver`, `Highlighter`, `Clock`) and are injected into the engine
(`EngineDependencies`), which keeps the core testable and leaves room for Linux/macOS
drivers later. See `IMPLEMENTATION_PLAN.md` for design decisions and
`IMPLEMENTATION_STATUS.md` for what has been verified.

## 15. Troubleshooting

| Symptom | Fix |
|---|---|
| `the workstation is locked` | Unlock Windows; keep the session active (disable screen lock during runs). Remote Desktop sessions must stay open and unminimized. |
| Clicks land next to elements | Check `tutorialgen doctor` (DPI); keep browser zoom at 100% unless needed; avoid moving the browser during runs. Mixed-DPI setups work, but record on one monitor. |
| `element may be covered` warning | Another element (overlay, toast, sticky header) is on top of the target – wait for it to disappear first (`browser.wait_for state: hidden`). |
| Timing deviation warnings | The application was slow; add explicit `browser.wait_for` steps before scheduled actions or increase `pre_move_margin`. A bookmark at the very start of a step's narration also gives a pointer action no time to move: put it after the first word or two. |
| `timed out` on an element that a previous step showed | The previous step left the page in another state (another tab or view, a closed dialog, a navigation). Check the failure screenshot in `logs/diagnostics/`, and end the previous step where the next one expects to start. |
| Azure `authentication failed` | Check `AZURE_SPEECH_KEY`/`AZURE_SPEECH_REGION` (`tutorialgen doctor`). |
| OBS `already recording` | Stop the existing recording manually; TutorialGenerator never stops recordings it did not start. |
| Resolution mismatch warning | Align OBS canvas/output with `recording.width/height`, or set `recording.strict_resolution: true` to make it an error. |
| `ffmpeg not found` | Install FFmpeg ≥ 5.1 and add it to PATH, or set `video.ffmpeg_path`. |
| First syllable of sentences cut off when playing the video | Usually the playback device (Bluetooth headset, HDMI/DisplayPort speakers, power-saving sound card) sleeping during the silence between sentences. Set `video.noise_floor: -70` to keep an inaudible noise floor under the audio (applies to the main video, not to intro/outro clips). |
| Danish characters wrong in a desktop app | Try `keyboard.unicode_method: clipboard`. |
| Unicode in the console looks garbled | Use Windows Terminal (UTF-8); files are always written as UTF-8. |
