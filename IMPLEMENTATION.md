# Implementation specification – TutorialGenerator v1.0

## 1. Objective

Implement a standalone application named **TutorialGenerator** for automated production of professional software tutorial videos.

The initial use case is OpenCase, an electronic case and document management system (ESDH) running in Nextcloud and Euro-Office Desktop.

The application must automate:

- Browser interaction.
- Windows desktop application interaction.
- Natural mouse movements and clicks.
- Realistic keyboard input.
- Navigation between applications.
- AI-generated voice narration using Microsoft Azure AI Speech.
- Synchronization of narration and UI actions.
- Screen recording.
- Mouse click visualization.
- Subtitle generation.
- Video post-processing.
- Export of complete tutorial videos in MP4 format.

The application must be generic and must not contain hardcoded OpenCase-specific business logic.

New tutorials must be defined using YAML configuration files without requiring changes to the application source code.

## 2. Technology stack

Use the following technologies:

| Component | Technology |
|---|---|
| Programming language | Python 3.12+ |
| Configuration | YAML |
| Configuration validation | Pydantic |
| CLI | Typer |
| Browser automation | Playwright |
| Mouse and keyboard automation | PyAutoGUI |
| Windows desktop automation | pywinauto |
| Image recognition | OpenCV |
| Text-to-speech | Microsoft Azure AI Speech SDK |
| Screen recording | OBS Studio |
| Recording control | OBS WebSocket 5.x |
| Video processing | FFmpeg and FFprobe |
| Audio playback | Suitable WAV playback library |
| Logging | Python logging and Rich |
| Testing | pytest |
| Initial platform | Windows 11 |

Design the application with separate providers and interfaces to allow future support for Linux and macOS.

Do not introduce a database, web server or graphical user interface in version 1.0.

## 3. Project structure

Create the following project structure:

```text
TutorialGenerator/
├── src/
│   └── tutorial_generator/
│       ├── __init__.py
│       ├── cli.py
│       ├── config.py
│       ├── models.py
│       ├── engine.py
│       ├── timeline.py
│       ├── exceptions.py
│       ├── automation/
│       │   ├── base.py
│       │   ├── browser.py
│       │   ├── desktop.py
│       │   ├── mouse.py
│       │   ├── keyboard.py
│       │   └── image.py
│       ├── speech/
│       │   ├── base.py
│       │   ├── azure.py
│       │   ├── cache.py
│       │   └── playback.py
│       ├── recording/
│       │   ├── base.py
│       │   └── obs.py
│       ├── video/
│       │   ├── ffmpeg.py
│       │   ├── subtitles.py
│       │   └── composer.py
│       └── utils/
│           ├── logging.py
│           ├── timing.py
│           └── environment.py
├── tutorials/
│   ├── examples/
│   │   ├── browser-demo.yaml
│   │   └── desktop-demo.yaml
│   └── opencase/
│       └── create-case.yaml
├── profiles/
│   └── default.yaml
├── assets/
│   ├── branding/
│   ├── images/
│   ├── intro/
│   └── outro/
├── cache/
│   └── speech/
├── output/
├── logs/
├── tests/
├── .vscode/
│   ├── launch.json
│   └── tasks.json
├── .env.example
├── .gitignore
├── pyproject.toml
├── README.md
└── LICENSE
```

Use `pyproject.toml` for dependency management and application packaging.

Make the application installable using:

```bash
pip install -e .
```

Expose a CLI command named:

```bash
tutorialgen
```

## 4. Configuration

Support global configuration profiles, tutorial-specific configuration and environment variables.

Configuration precedence:

1. Command-line arguments.
2. Tutorial configuration.
3. Global configuration profile.
4. Application defaults.

Credentials must be loaded exclusively from environment variables or an untracked `.env` file.

Create `.env.example`:

```dotenv
AZURE_SPEECH_KEY=
AZURE_SPEECH_REGION=westeurope

OBS_HOST=localhost
OBS_PORT=4455
OBS_PASSWORD=

OPEnCASE_BASE_URL=
OPENCASE_USERNAME=
OPENCASE_PASSWORD=
```

Use consistent uppercase environment variable names, including `OPENCASE_BASE_URL`, in the actual implementation.

Never commit credentials to Git or include credentials in logs, screenshots or generated videos.

Support environment variable substitution in YAML:

```yaml
url: "${OPENCASE_BASE_URL}"
```

Fail validation if a required environment variable is missing.

## 5. Global configuration profile

Implement reusable profiles.

Example `profiles/default.yaml`:

```yaml
language: da-DK

speech:
  provider: azure
  voice: da-DK-ChristelNeural
  rate: "-10%"
  pitch: "0%"
  cache: true

browser:
  engine: chromium
  headless: false
  maximize: true
  zoom: 100

mouse:
  movement_duration: 0.7
  movement_style: ease_in_out
  highlight_clicks: true
  highlight_color: "#FFCC00"
  highlight_radius: 24
  highlight_duration: 0.4

keyboard:
  typing_delay_ms: 65

recording:
  provider: obs
  scene: Tutorial
  width: 1920
  height: 1080
  fps: 30
  format: mkv

video:
  format: mp4
  codec: libx264
  quality: 20
  audio_codec: aac
  audio_bitrate: 192k
  subtitles: true
  burn_subtitles: false

timing:
  default_action_delay: 0.5
  default_step_delay: 0.8
  default_timeout: 30
  initial_delay: 1
  final_delay: 2

output:
  directory: output
  keep_raw_recording: false
```

Validate all configuration using Pydantic models.

Provide meaningful error messages with the tutorial filename, step ID and invalid property.

## 6. Tutorial definition format

Each tutorial must be defined in a YAML file.

Support:

- Tutorial metadata.
- Language.
- Configuration overrides.
- Variables.
- Setup actions.
- Recorded steps.
- Teardown actions.
- Narration.
- SSML bookmarks.
- UI actions.
- Assertions.
- Timing configuration.
- Intro and outro assets.

Example `tutorials/opencase/create-case.yaml`:

```yaml
version: 1

id: create-case
title: "Opret en sag i OpenCase"
description: "Sådan opretter du en ny sag."
language: da-DK
profile: default

variables:
  case_title: "Ansøgning om byggetilladelse"
  case_type: "Borgersag"

speech:
  voice: da-DK-ChristelNeural

setup:
  - action: browser.launch

  - action: browser.goto
    url: "${OPENCASE_BASE_URL}"

  - action: browser.wait_for
    selector: '[data-testid="new-case"]'

steps:
  - id: introduction
    narration: >
      Velkommen til OpenCase.
      I denne video viser vi, hvordan du
      opretter en ny sag.
    wait_after: 1

  - id: open-create-case
    narration: >
      Klik på knappen Ny sag.
      <bookmark mark="open_dialog"/>
    actions:
      - action: browser.click
        at: open_dialog
        selector: '[data-testid="new-case"]'

      - action: browser.wait_for
        selector: '[data-testid="case-title"]'

  - id: enter-title
    narration: >
      Indtast først en titel på sagen.
      <bookmark mark="enter_title"/>
    actions:
      - action: browser.type
        at: enter_title
        selector: '[data-testid="case-title"]'
        text: "${case_title}"
        delay_ms: 65

  - id: select-case-type
    narration: >
      Vælg derefter den relevante sagstype.
      <bookmark mark="select_type"/>
    actions:
      - action: browser.select
        at: select_type
        selector: '[data-testid="case-type"]'
        value: "${case_type}"

  - id: save-case
    narration: >
      Når alle oplysninger er udfyldt,
      klikker du på Opret sag.
      <bookmark mark="save"/>
    actions:
      - action: browser.click
        at: save
        selector: '[data-testid="create-case"]'

      - action: browser.wait_for
        selector: '[data-testid="case-details"]'

  - id: conclusion
    narration: >
      Sagen er nu oprettet, og du kan
      tilføje dokumenter og sagsparter.
    wait_after: 2

teardown:
  - action: browser.close
```

Setup and teardown actions must execute outside the recorded video.

Tutorial IDs and step IDs must be unique within their respective scopes.

Reject unknown actions, duplicate bookmarks and references to nonexistent bookmarks before recording begins.

## 7. Browser automation

Implement browser automation using Playwright in headed mode.

Support Chromium, Edge and Chrome where available.

Support the following browser actions:

| Action | Description |
|---|---|
| `browser.launch` | Launch browser |
| `browser.connect` | Connect to existing Chromium browser using CDP |
| `browser.goto` | Navigate to URL |
| `browser.click` | Move mouse and click element |
| `browser.double_click` | Double-click element |
| `browser.hover` | Move mouse to element |
| `browser.type` | Type text character by character |
| `browser.fill` | Fill input directly |
| `browser.select` | Select option |
| `browser.press` | Press key or key combination |
| `browser.scroll` | Scroll page or element |
| `browser.wait_for` | Wait for element or state |
| `browser.wait_for_url` | Wait for URL |
| `browser.switch_tab` | Switch browser tab |
| `browser.assert` | Verify expected UI state |
| `browser.screenshot` | Capture screenshot |
| `browser.close` | Close browser |

Support element identification by:

- CSS selector.
- XPath.
- Accessible role and name.
- Visible text.
- Test ID.
- Label.
- Placeholder.
- Frame or iframe.

Example:

```yaml
- action: browser.click
  target:
    role: button
    name: "Ny sag"
```

For recorded interactions, do not rely exclusively on Playwright's standard click method.

Implement the following procedure:

1. Locate the element.
2. Wait until it is visible and enabled.
3. Scroll it into view.
4. Obtain its bounding box.
5. Convert browser viewport coordinates to physical screen coordinates.
6. Move the physical mouse cursor to the element.
7. Display an optional click highlight.
8. Execute the mouse click.
9. Verify the expected result when an assertion is configured.

Handle Windows DPI scaling, browser chrome, window position and multiple monitors correctly.

Do not assume that viewport coordinates are identical to screen coordinates.

Use Playwright directly for non-visible setup operations where appropriate.

Support both native HTML select elements and custom dropdown components.

## 8. Desktop automation

Implement Windows desktop automation using pywinauto and PyAutoGUI.

The primary target is Euro-Office Desktop, but the implementation must support other Windows applications.

Support the following actions:

| Action | Description |
|---|---|
| `desktop.launch` | Launch executable |
| `desktop.connect` | Connect to running application |
| `desktop.activate` | Activate application window |
| `desktop.maximize` | Maximize window |
| `desktop.click` | Click UI element |
| `desktop.double_click` | Double-click UI element |
| `desktop.type` | Type text |
| `desktop.press` | Press key combination |
| `desktop.wait_for` | Wait for window or control |
| `desktop.assert` | Verify UI state |
| `desktop.close` | Close application |

Example:

```yaml
- action: desktop.launch
  executable: "${EURO_OFFICE_EXECUTABLE}"

- action: desktop.wait_for
  window_title_regex: ".*Euro-Office.*"

- action: desktop.activate
  window_title_regex: ".*Euro-Office.*"

- action: desktop.click
  target:
    automation_id: "OpenCaseButton"
```

Support target identification using:

- Window title.
- Window title regular expression.
- Automation ID.
- Control type.
- Control name.
- Process ID.
- Image recognition.
- Absolute screen coordinates.
- Relative window coordinates.

Use Windows UI Automation as the preferred desktop targeting mechanism.

Where controls are not exposed through Windows UI Automation, use image recognition or explicitly configured coordinates.

Investigate whether Euro-Office Desktop exposes a Chromium DevTools endpoint that can be used for automation of embedded web interfaces.

Treat CDP support as optional. Do not make it a requirement for desktop automation.

## 9. Generic mouse and keyboard actions

Implement application-independent actions.

```yaml
- action: mouse.move
  x: 500
  y: 300
  duration: 0.8

- action: mouse.click
  button: left

- action: mouse.double_click

- action: mouse.scroll
  amount: -3

- action: mouse.drag
  x: 800
  y: 500
  duration: 1.2

- action: keyboard.type
  text: "Dette er et eksempel."
  delay_ms: 70

- action: keyboard.press
  keys: ["ctrl", "s"]

- action: wait
  seconds: 2
```

Mouse movements must appear natural and smooth.

Implement easing functions and configurable movement durations.

Support Unicode keyboard input, including Danish characters:

- æ
- ø
- å
- Æ
- Ø
- Å

Do not rely exclusively on `pyautogui.write()` for Unicode input.

Implement a Unicode-compatible input mechanism, such as Windows SendInput or controlled clipboard-based insertion.

Preserve and restore clipboard contents when clipboard-based input is used.

## 10. Image-based automation

Implement optional image recognition using OpenCV.

Example:

```yaml
- action: image.click
  path: assets/images/opencase-plugin.png
  confidence: 0.9
  timeout: 15
```

Support:

- Finding images on the screen.
- Restricting searches to a window or screen region.
- Configurable confidence thresholds.
- Timeouts.
- Clicking the center of a matched image.
- Waiting for an image to appear or disappear.

Use image recognition as a fallback when semantic UI selectors are unavailable.

On failure, save a diagnostic screenshot outside the final video output directory.

## 11. Microsoft Azure AI Speech

Implement an Azure Speech provider using:

```text
azure-cognitiveservices-speech
```

Read credentials from:

```text
AZURE_SPEECH_KEY
AZURE_SPEECH_REGION
```

Support configurable voices, including:

```text
da-DK-ChristelNeural
da-DK-JeppeNeural
```

Support:

- Plain text narration.
- SSML narration.
- Speech rate.
- Pitch.
- Volume.
- Pauses.
- Pronunciation overrides.
- Bookmarks.
- Word boundary events.

Generate narration as PCM WAV files, preferably 48 kHz mono for video production.

Generate all narration before recording starts.

For each narration segment, persist metadata containing:

```json
{
  "step_id": "open-create-case",
  "duration_seconds": 3.42,
  "bookmarks": {
    "open_dialog": 2.81
  },
  "words": [
    {
      "text": "Klik",
      "start": 0.12,
      "duration": 0.31
    }
  ]
}
```

Azure audio offsets are expressed in 100-nanosecond units and must be converted correctly to seconds.

Collect bookmark and word boundary events during synthesis.

Do not use the wall-clock arrival time of synthesis events as the playback timestamp.

Validate the synthesis result and handle cancellation, authentication failures, rate limits and transient network errors.

Use bounded retries with exponential backoff for transient failures.

## 12. SSML generation

Automatically wrap narration in a valid SSML document.

Example input:

```yaml
narration: >
  Klik på knappen Ny sag.
  <bookmark mark="click"/>
```

Generated SSML:

```xml
<speak version="1.0"
       xmlns="http://www.w3.org/2001/10/synthesis"
       xml:lang="da-DK">
  <voice name="da-DK-ChristelNeural">
    <prosody rate="-10%">
      Klik på knappen Ny sag.
      <bookmark mark="click"/>
    </prosody>
  </voice>
</speak>
```

Support inline SSML elements such as:

- `bookmark`
- `break`
- `prosody`
- `phoneme`
- `sub`
- `say-as`

Use XML-aware parsing and escaping.

Do not escape valid supported SSML elements as plain text.

Reject malformed SSML before sending requests to Azure.

Support a configurable pronunciation dictionary for product names and abbreviations such as OpenCase, Nextcloud, Euro-Office, ESDH and KLE.

## 13. Speech caching

Implement persistent caching of generated speech.

Calculate a SHA-256 hash based on:

- Speech provider.
- Voice.
- Language.
- Complete SSML content.
- Speech rate.
- Pitch.
- Audio format.
- Relevant provider configuration.

Store cached audio and metadata:

```text
cache/speech/<hash>.wav
cache/speech/<hash>.json
```

Reuse cached speech when the input is unchanged.

Provide CLI options to bypass or clear the cache.

Do not include API credentials in cache keys or metadata.

## 14. Timeline and synchronization engine

Implement a timeline engine responsible for coordinating narration, UI actions and recording.

Use a monotonic clock for scheduling.

Each recorded step must follow this lifecycle:

1. Prepare and validate the step.
2. Resolve UI targets where possible.
3. Establish the step start timestamp.
4. Schedule narration.
5. Schedule actions relative to narration bookmarks or explicit offsets.
6. Execute actions in order.
7. Wait for required UI conditions.
8. Wait until narration and all actions are complete.
9. Apply the configured post-step delay.
10. Continue to the next step.

Support the following scheduling formats:

```yaml
actions:
  - action: browser.click
    at: click_button
    selector: "#create"

  - action: browser.type
    at: 2.5
    selector: "#title"
    text: "Eksempel"

  - action: browser.click
    at: after_narration
    selector: "#save"
```

Numeric offsets represent seconds from the beginning of the step.

Actions without an explicit timestamp execute sequentially after the preceding action. If no preceding action exists, execute at the beginning of the step.

Support relative offsets from bookmarks:

```yaml
- action: browser.click
  at: click_button
  offset: 0.3
  selector: "#create"
```

For mouse clicks, support starting the mouse movement before the bookmark so that the actual click occurs at the bookmark timestamp.

Do not execute conflicting UI actions concurrently.

If an action is delayed by application loading or a previous action, record the actual execution time.

Do not silently skip delayed actions.

Implement configurable synchronization tolerance and report timing deviations.

For version 1.0, use a step-based timeline rather than a single continuous narration track. This allows application loading delays to extend individual steps without causing synchronization drift across the entire tutorial.

## 15. Audio playback and final audio track

Support two narration modes:

- `live`: play narration during tutorial execution.
- `postprocess`: schedule narration during execution without audible playback.

Use post-processing mode as the default.

During recording, store the actual start timestamp of every narration segment relative to the recording start.

After recording, construct the final narration track by placing each generated WAV file at its recorded timestamp.

Insert silence between narration segments where necessary.

This ensures that application loading times and UI delays are reflected in the final audio track.

Do not record desktop audio by default.

Avoid duplicate narration if live playback is enabled.

## 16. Screen recording with OBS Studio

Integrate OBS Studio using OBS WebSocket 5.x.

Use an appropriate Python OBS WebSocket client.

Support:

- Connection validation.
- Scene selection.
- Recording configuration inspection.
- Start recording.
- Stop recording.
- Pause and resume recording where supported.
- Recording status.
- Retrieval of the recorded file path.

OBS Studio must capture:

- The configured monitor.
- The physical mouse cursor.
- Browser windows.
- Desktop applications.
- Mouse click highlights.

Use MKV as the initial recording format to reduce the risk of corrupted recordings.

Convert the recording to MP4 during post-processing.

Provide a documented OBS setup procedure.

Do not silently modify the user's existing OBS configuration.

Verify that the OBS canvas and output resolution match the requested tutorial resolution. Report mismatches before recording.

If OBS is already recording, fail safely rather than stopping an unrelated recording.

## 17. Mouse click visualization

Implement an optional Windows overlay that highlights mouse clicks.

The overlay must:

- Be transparent outside the highlighted area.
- Appear above browser and desktop windows.
- Not intercept mouse clicks.
- Not steal keyboard focus.
- Be visible in the OBS screen recording.
- Support multiple monitors and DPI scaling.
- Automatically disappear after the configured duration.

Support configurable:

```yaml
mouse:
  highlight_clicks: true
  highlight_color: "#FFCC00"
  highlight_radius: 24
  highlight_duration: 0.4
```

A simple expanding circle around the mouse cursor is sufficient for version 1.0.

Ensure that the overlay is removed during cleanup, including after exceptions.

## 18. Subtitles

Generate subtitles from Azure word boundary metadata and the actual narration timeline.

Support:

- SRT.
- WebVTT.
- Optional embedded subtitle track in MP4.
- Optional burned-in subtitles.

Group words into readable subtitle segments.

Use reasonable defaults:

- Maximum two lines.
- Approximately 42 characters per line.
- Minimum display duration of approximately one second.
- Natural sentence and phrase boundaries.
- No overlapping subtitle segments.

Preserve Danish characters using UTF-8.

Example output:

```text
1
00:00:01,000 --> 00:00:03,500
Velkommen til OpenCase.

2
00:00:03,500 --> 00:00:07,200
I denne video viser vi, hvordan du
opretter en ny sag.
```

Adjust subtitle timestamps if an intro video is inserted.

## 19. Video post-processing

Use FFmpeg and FFprobe for video composition.

Support:

- Conversion from MKV to MP4.
- Narration audio insertion.
- Audio normalization.
- Optional intro video.
- Optional outro video.
- Optional logo watermark.
- Optional background music.
- Optional subtitle embedding.
- Optional burned-in subtitles.
- Configurable video resolution.
- Configurable frame rate.
- H.264 video.
- AAC audio.
- Web-compatible MP4 output using faststart.

Example branding configuration:

```yaml
branding:
  intro: assets/intro/opencase-intro.mp4
  outro: assets/outro/opencase-outro.mp4

  watermark:
    enabled: false
    image: assets/branding/logo.png
    position: bottom-right
    opacity: 0.7
    margin: 20
```

Normalize intro, recording and outro assets to compatible video and audio formats before concatenation.

Handle missing audio streams in intro and outro assets.

Background music must be disabled by default.

Invoke FFmpeg using subprocess argument arrays rather than shell command strings.

Validate the resulting video using FFprobe.

## 20. Command-line interface

Implement the following CLI commands.

### Validate a tutorial

```bash
tutorialgen validate tutorials/opencase/create-case.yaml
```

Validate configuration, actions, variables, SSML, bookmarks and referenced assets.

### Check environment

```bash
tutorialgen doctor
```

Check:

- Python version.
- Installed dependencies.
- Playwright browser installation.
- Azure Speech configuration.
- Azure Speech connectivity.
- OBS WebSocket connectivity.
- OBS recording configuration.
- FFmpeg and FFprobe availability.
- Windows desktop automation availability.
- Active interactive desktop session.
- Screen resolution.
- DPI scaling.
- Output directory permissions.

Do not print secrets.

### Generate narration only

```bash
tutorialgen speech tutorials/opencase/create-case.yaml
```

Generate WAV files and timing metadata without executing UI actions.

### Preview tutorial

```bash
tutorialgen preview tutorials/opencase/create-case.yaml
```

Execute the tutorial with narration and UI automation without recording or video composition.

### Generate complete tutorial

```bash
tutorialgen generate tutorials/opencase/create-case.yaml
```

Generate narration, execute automation, record and compose the final video.

### Generate all tutorials

```bash
tutorialgen generate-all tutorials/opencase/
```

Execute tutorials sequentially.

### Override configuration

```bash
tutorialgen generate tutorials/opencase/create-case.yaml --voice da-DK-JeppeNeural --output output/ --no-cache
```

### Clear speech cache

```bash
tutorialgen cache clear
```

### List tutorials

```bash
tutorialgen list tutorials/
```

Provide useful CLI help and nonzero exit codes on failure.

## 21. Diagnostic and authoring tools

Implement commands that simplify creation of tutorial YAML files.

### Mouse coordinate inspector

```bash
tutorialgen inspect mouse
```

Display:

- Current mouse position.
- Monitor.
- Active window.
- Relative window coordinates.
- DPI scaling.

### Desktop control inspector

```bash
tutorialgen inspect desktop
```

Display available UI Automation properties for the selected window or control.

### Browser inspector

```bash
tutorialgen inspect browser
```

Provide a Playwright-based interactive inspection workflow for identifying stable browser selectors.

Document how to use Playwright Inspector and Playwright Codegen to identify elements.

### Image capture

```bash
tutorialgen inspect capture
```

Allow the user to select a screen region and save it as an image for image-based automation.

## 22. Error handling and recovery

Implement robust error handling.

On failure:

1. Stop executing tutorial actions.
2. Stop only recordings started by TutorialGenerator.
3. Stop narration playback.
4. Remove mouse overlays.
5. Release pressed keyboard keys and mouse buttons.
6. Capture a diagnostic screenshot when safe.
7. Preserve the raw recording for troubleshooting.
8. Write a detailed execution log.
9. Close only applications owned by the current tutorial run, unless explicitly configured otherwise.
10. Return a nonzero exit code.

Support configurable action timeouts and retry policies.

Do not automatically retry potentially destructive actions, such as submitting a form, unless explicitly configured.

Support cancellation using Ctrl+C and a documented emergency-stop mechanism.

Keep PyAutoGUI's fail-safe mechanism enabled.

## 23. Logging and execution reports

Create a separate log for every tutorial run.

Log:

- Tutorial ID.
- Start and end time.
- Step ID.
- Action type.
- Expected execution timestamp.
- Actual execution timestamp.
- Action duration.
- Synchronization deviations.
- Azure speech cache hits and misses.
- OBS recording status.
- FFmpeg execution status.
- Errors and warnings.

Create a machine-readable execution report:

```json
{
  "tutorial_id": "create-case",
  "status": "success",
  "duration_seconds": 42.8,
  "steps_completed": 6,
  "actions_completed": 12,
  "speech_cache_hits": 6,
  "warnings": [],
  "output": "create-case.mp4"
}
```

Redact secrets and sensitive action values from logs.

Support a `sensitive: true` property for actions containing credentials.

## 24. Output structure

Store each tutorial run in a separate output directory.

```text
output/
└── create-case/
    └── 2026-12-14_090000/
        ├── create-case.mp4
        ├── create-case.srt
        ├── create-case.vtt
        ├── execution.json
        ├── timeline.json
        ├── tutorial.log
        └── raw-recording.mkv
```

Only delete raw recordings after successful video composition and validation, and only if configured to do so.

Preserve failed recordings for troubleshooting.

## 25. VS Code integration

Create `.vscode/launch.json` with debugging configurations for:

- Validate current tutorial.
- Generate narration.
- Preview current tutorial.
- Generate current tutorial.
- Run environment diagnostics.
- Run tests.

Create `.vscode/tasks.json` with corresponding tasks.

Configure Python debugging so the current YAML file can be passed as a tutorial argument.

Generate a JSON Schema for the tutorial YAML format.

Configure the VS Code YAML extension to use the generated schema, enabling:

- Autocompletion.
- Property descriptions.
- Validation.
- Action suggestions.
- Detection of invalid properties.

Include recommended VS Code extensions in `.vscode/extensions.json`.

## 26. Security and demo environment

TutorialGenerator must be intended for use against dedicated demo and test environments.

Implement optional allowed-host configuration:

```yaml
security:
  allowed_hosts:
    - demo.opencase.dk
    - localhost
```

When configured, validate browser navigation destinations and block unauthorized hosts.

Use fictional demo data.

Login, credential entry and authentication must occur during setup, before recording starts.

Do not include real citizen information, CPR numbers, production documents or credentials in generated videos.

Provide optional setup and teardown hooks for resetting demo data, but do not implement destructive reset operations by default.

Prevent concurrent tutorial runs on the same interactive desktop session.

## 27. Testing

Implement automated unit tests for:

- YAML parsing.
- Configuration merging.
- Environment variable substitution.
- Configuration validation.
- SSML generation.
- Bookmark parsing.
- Speech cache keys.
- Timeline scheduling.
- Synchronization offsets.
- Subtitle generation.
- FFmpeg argument generation.
- Error handling.
- Credential redaction.
- Output directory generation.

Use mock providers for Azure Speech, OBS and UI automation.

Create a local HTML test page containing:

- Buttons.
- Input fields.
- Native and custom dropdowns.
- Modal dialogs.
- Scrollable content.
- Delayed loading.
- Unicode text input.
- Multiple browser tabs.

Create a complete browser tutorial against this page.

Provide separate integration tests for real Azure Speech, OBS and desktop automation.

Integration tests requiring external services must be opt-in.

## 28. Implementation phases

Implement the application incrementally.

### Phase 1 – Foundation

- Project structure.
- CLI.
- Configuration models.
- YAML parsing.
- Validation.
- Logging.
- Environment diagnostics.
- VS Code integration.

### Phase 2 – Speech generation

- Azure Speech provider.
- SSML generation.
- Bookmarks.
- Word boundaries.
- WAV generation.
- Speech caching.
- Narration playback.

### Phase 3 – Browser automation

- Playwright integration.
- Physical mouse movements.
- Keyboard input.
- Element targeting.
- Wait conditions.
- Assertions.
- Coordinate conversion.

### Phase 4 – Timeline engine

- Step execution.
- Bookmark scheduling.
- Narration synchronization.
- Actual execution timestamps.
- Error recovery.
- Preview mode.

### Phase 5 – Recording and video production

- OBS integration.
- Screen recording.
- FFmpeg composition.
- Narration track.
- Subtitles.
- Intro and outro.
- Output validation.

### Phase 6 – Desktop automation

- Windows UI Automation.
- Application switching.
- Image recognition.
- Euro-Office Desktop compatibility.
- Mouse click overlays.

### Phase 7 – Authoring tools and documentation

- Mouse inspector.
- Desktop inspector.
- Browser inspection workflow.
- Image capture.
- YAML schema.
- Example tutorials.
- Complete README.

## 29. Acceptance criteria

Version 1.0 is considered complete when:

1. The application can be installed and executed from VS Code on Windows 11.
2. A tutorial can be defined entirely using YAML.
3. Danish narration can be generated using Azure AI Speech.
4. Generated narration is cached.
5. SSML bookmarks can trigger synchronized UI actions.
6. The browser can be controlled using semantic selectors.
7. The physical mouse cursor is visible and moves naturally.
8. Danish characters can be entered correctly.
9. Windows desktop applications can be controlled.
10. A tutorial can switch between browser and desktop applications.
11. OBS recordings can be started and stopped automatically.
12. A complete MP4 video can be generated with synchronized narration.
13. SRT and WebVTT subtitles can be generated.
14. Intro, outro and branding can be configured.
15. Errors produce useful diagnostic information.
16. Tutorials can be previewed without recording.
17. Multiple tutorials can be generated sequentially.
18. The application can be tested using mock providers without Azure or OBS.
19. Credentials are not exposed in logs or videos.
20. A complete installation and usage guide is available.

## 30. Instructions for implementation

Before implementation:

- Inspect the existing repository.
- Identify any existing code or configuration.
- Do not overwrite unrelated files.
- Create an `IMPLEMENTATION_PLAN.md` describing the implementation phases.
- Create an `IMPLEMENTATION_STATUS.md` for tracking progress.
- Verify dependency compatibility and current SDK APIs.
- Document architectural decisions and assumptions.

During implementation:

- Use type hints throughout the codebase.
- Use small, focused classes and modules.
- Prefer composition over inheritance.
- Use provider interfaces for external integrations.
- Use dependency injection where it improves testability.
- Avoid unnecessary abstractions.
- Do not hardcode OpenCase-specific selectors or business logic in the engine.
- Do not use placeholder implementations for required functionality.
- Do not silently ignore exceptions.
- Run relevant tests after completing each phase.
- Update implementation status continuously.

If an external dependency, credential or application is unavailable, implement and test the integration using mocks and clearly document the remaining manual verification.

Do not claim that real Azure, OBS or Euro-Office integration has been verified unless it has actually been tested.

Start with Phase 1 and continue incrementally through the implementation phases.

Do not stop after generating an implementation plan. Implement the actual application.

The final deliverable must be a working, documented and maintainable Python application named TutorialGenerator.