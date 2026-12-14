"""Command-line interface (``tutorialgen``)."""

from __future__ import annotations

import sys
from functools import wraps
from pathlib import Path
from typing import Any, Callable, Optional

import typer
from rich.table import Table

from tutorial_generator import __version__, find_project_root
from tutorial_generator.exceptions import ConfigurationError, TutorialGeneratorError, ValidationFailed
from tutorial_generator.utils import win32
from tutorial_generator.utils.logging import configure_console_logging, console

app = typer.Typer(
    name="tutorialgen",
    help="TutorialGenerator - automated production of narrated software tutorial videos.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)
cache_app = typer.Typer(help="Manage the speech cache.", no_args_is_help=True)
inspect_app = typer.Typer(help="Authoring tools for finding targets.", no_args_is_help=True)
app.add_typer(cache_app, name="cache")
app.add_typer(inspect_app, name="inspect")

_STATE: dict[str, Any] = {"project_root": None}


# --------------------------------------------------------------------------- helpers


def _project_root() -> Path:
    if _STATE["project_root"] is None:
        _STATE["project_root"] = find_project_root()
    return _STATE["project_root"]


def handle_errors(func: Callable[..., Any]) -> Callable[..., Any]:
    """Convert application errors into a readable message and a nonzero exit code."""

    @wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return func(*args, **kwargs)
        except typer.Exit:
            raise
        except TutorialGeneratorError as exc:
            console.print(f"[bold red]Error:[/bold red] {exc}", markup=True, highlight=False)
            raise typer.Exit(exc.exit_code) from None
        except KeyboardInterrupt:
            console.print("[yellow]Cancelled.[/yellow]")
            raise typer.Exit(130) from None

    return wrapper


def _parse_vars(values: list[str] | None) -> dict[str, str]:
    result = {}
    for item in values or []:
        if "=" not in item:
            raise ConfigurationError(f"--var expects KEY=VALUE, got '{item}'")
        key, value = item.split("=", 1)
        result[key.strip()] = value
    return result


def _load(tutorial: Path, *, profile: str | None = None, overrides: dict[str, Any] | None = None,
          variables: list[str] | None = None):  # type: ignore[no-untyped-def]
    from tutorial_generator.config import load_tutorial

    return load_tutorial(
        tutorial, _project_root(), cli_overrides=overrides or {}, variable_overrides=_parse_vars(variables),
        profile_override=profile,
    )


ProfileOpt = typer.Option(None, "--profile", "-p", help="Profile name or file (overrides the tutorial's profile).")
VoiceOpt = typer.Option(None, "--voice", help="Override the narration voice, e.g. da-DK-JeppeNeural.")
OutputOpt = typer.Option(None, "--output", "-o", help="Output root directory.")
NoCacheOpt = typer.Option(False, "--no-cache", help="Bypass the speech cache.")
ModeOpt = typer.Option(None, "--narration-mode", help="'postprocess' (default) or 'live' playback.")
MockOpt = typer.Option(False, "--mock-speech", help="Use silent mock narration (no Azure).")
VarOpt = typer.Option(None, "--var", help="Override a tutorial variable: KEY=VALUE (repeatable).")
InteractionOpt = typer.Option(None, "--interaction", help="Browser interaction: 'physical' or 'playwright'.")
KeepRawOpt = typer.Option(None, "--keep-raw/--no-keep-raw", help="Keep the raw OBS recording.")


def _overrides(voice: str | None = None, output: str | None = None, no_cache: bool = False,
               narration_mode: str | None = None, mock_speech: bool = False, interaction: str | None = None,
               keep_raw: bool | None = None) -> dict[str, Any]:
    from tutorial_generator.config import build_cli_overrides

    if narration_mode and narration_mode not in ("postprocess", "live"):
        raise ConfigurationError("--narration-mode must be 'postprocess' or 'live'")
    if interaction and interaction not in ("physical", "playwright"):
        raise ConfigurationError("--interaction must be 'physical' or 'playwright'")
    return build_cli_overrides(voice=voice, output=output, no_cache=no_cache, narration_mode=narration_mode,
                               mock_speech=mock_speech, interaction=interaction, keep_raw=keep_raw)


def _print_result(result: Any) -> None:
    report = result.report
    colour = {"success": "green", "failed": "red", "cancelled": "yellow"}.get(result.status, "white")
    console.print(f"[bold {colour}]{result.status.upper()}[/bold {colour}] {report['tutorial_id']} "
                  f"({report.get('duration_seconds', 0):.1f}s, {report.get('steps_completed', 0)}/"
                  f"{report.get('steps_total', 0)} steps, {report.get('actions_completed', 0)} actions)")
    if result.output:
        console.print(f"  Video: {result.output}")
    console.print(f"  Run folder: {result.run_dir}")
    for warning in report.get("warnings", [])[:15]:
        console.print(f"  [yellow]warning:[/yellow] {warning}", highlight=False)
    for error in report.get("errors", []):
        console.print(f"  [red]error:[/red] {error}", highlight=False)


def _run(tutorial: Path, mode: str, **kwargs: Any) -> int:
    from tutorial_generator.engine import RunMode, TutorialEngine

    resolved = _load(tutorial, profile=kwargs.pop("profile"), variables=kwargs.pop("var"),
                     overrides=_overrides(**kwargs))
    result = TutorialEngine(resolved).run(RunMode(mode))
    _print_result(result)
    return result.exit_code


# --------------------------------------------------------------------------- commands


@app.callback()
def main_callback(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Show debug output."),
    project_root: Optional[Path] = typer.Option(None, "--project-root", help="Project root (default: auto-detect)."),
    env_file: Optional[Path] = typer.Option(None, "--env-file", help="Load environment variables from this file."),
) -> None:
    from tutorial_generator.utils.environment import load_environment

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    win32.enable_dpi_awareness()
    configure_console_logging(verbose)
    _STATE["project_root"] = project_root.resolve() if project_root else find_project_root()
    load_environment(_STATE["project_root"], env_file)


@app.command()
def version() -> None:
    """Show the version."""
    console.print(f"TutorialGenerator {__version__}")


@app.command()
@handle_errors
def validate(
    tutorial: Path = typer.Argument(..., help="Tutorial YAML file.", exists=True, dir_okay=False),
    profile: Optional[str] = ProfileOpt,
    var: Optional[list[str]] = VarOpt,
    strict: bool = typer.Option(False, "--strict", help="Treat warnings as errors."),
) -> None:
    """Validate configuration, actions, variables, SSML, bookmarks and referenced assets."""
    from tutorial_generator.validation import validate_tutorial

    resolved = _load(tutorial, profile=profile, variables=var)
    report = validate_tutorial(resolved)
    t = resolved.tutorial
    for warning in report.warnings:
        console.print(f"[yellow]warning:[/yellow] {warning}", highlight=False)
    if report.errors or (strict and report.warnings):
        raise ValidationFailed(str(resolved.path), report.errors + (report.warnings if strict else []))
    actions = len(t.all_actions())
    bookmarks = sum(len(v) for v in report.bookmarks.values())
    console.print(f"[green]OK[/green] {tutorial}: '{t.id}' is valid - {len(t.steps)} steps, {actions} actions, "
                  f"{bookmarks} bookmarks, profile {resolved.profile_path.name if resolved.profile_path else 'defaults'}")


@app.command()
@handle_errors
def doctor(
    tutorial: Optional[Path] = typer.Option(None, "--tutorial", "-t", help="Check using this tutorial's settings."),
    profile: Optional[str] = ProfileOpt,
    offline: bool = typer.Option(False, "--offline", help="Skip network checks (Azure, OBS)."),
) -> None:
    """Check the environment (dependencies, browsers, Azure, OBS, FFmpeg, screens, permissions)."""
    from tutorial_generator.config import deep_merge, load_profile
    from tutorial_generator.doctor import run_doctor
    from tutorial_generator.models import Settings
    from tutorial_generator.utils.environment import VariableResolver

    root = _project_root()
    if tutorial:
        settings = _load(tutorial, profile=profile).settings
    else:
        path = root / "profiles" / f"{profile or 'default'}.yaml"
        raw = load_profile(path, VariableResolver()) if path.is_file() else {}
        settings = Settings.model_validate(deep_merge({}, raw))
    results = run_doctor(settings, root, offline=offline)
    table = Table(title=f"TutorialGenerator {__version__} - environment check")
    table.add_column("Check")
    table.add_column("Status")
    table.add_column("Details", overflow="fold")
    styles = {"ok": "[green]OK[/green]", "warn": "[yellow]WARN[/yellow]", "fail": "[red]FAIL[/red]", "skip": "[dim]SKIP[/dim]"}
    for result in results:
        table.add_row(result.name, styles[result.status], result.detail)
    console.print(table)
    if any(r.status == "fail" for r in results):
        raise typer.Exit(1)


@app.command()
@handle_errors
def speech(
    tutorial: Path = typer.Argument(..., exists=True, dir_okay=False, help="Tutorial YAML file."),
    profile: Optional[str] = ProfileOpt,
    voice: Optional[str] = VoiceOpt,
    output: Optional[str] = OutputOpt,
    no_cache: bool = NoCacheOpt,
    mock_speech: bool = MockOpt,
    var: Optional[list[str]] = VarOpt,
) -> None:
    """Generate narration WAV files and timing metadata only (no UI actions)."""
    code = _run(tutorial, "speech", profile=profile, var=var, voice=voice, output=output, no_cache=no_cache,
                mock_speech=mock_speech)
    raise typer.Exit(code)


@app.command()
@handle_errors
def preview(
    tutorial: Path = typer.Argument(..., exists=True, dir_okay=False, help="Tutorial YAML file."),
    profile: Optional[str] = ProfileOpt,
    voice: Optional[str] = VoiceOpt,
    output: Optional[str] = OutputOpt,
    no_cache: bool = NoCacheOpt,
    narration_mode: Optional[str] = ModeOpt,
    mock_speech: bool = MockOpt,
    interaction: Optional[str] = InteractionOpt,
    var: Optional[list[str]] = VarOpt,
) -> None:
    """Run the tutorial with narration and automation, without recording or video composition."""
    code = _run(tutorial, "preview", profile=profile, var=var, voice=voice, output=output, no_cache=no_cache,
                narration_mode=narration_mode, mock_speech=mock_speech, interaction=interaction)
    raise typer.Exit(code)


@app.command()
@handle_errors
def generate(
    tutorial: Path = typer.Argument(..., exists=True, dir_okay=False, help="Tutorial YAML file."),
    profile: Optional[str] = ProfileOpt,
    voice: Optional[str] = VoiceOpt,
    output: Optional[str] = OutputOpt,
    no_cache: bool = NoCacheOpt,
    narration_mode: Optional[str] = ModeOpt,
    mock_speech: bool = MockOpt,
    keep_raw: Optional[bool] = KeepRawOpt,
    var: Optional[list[str]] = VarOpt,
) -> None:
    """Generate narration, run the automation, record with OBS and compose the final MP4."""
    code = _run(tutorial, "generate", profile=profile, var=var, voice=voice, output=output, no_cache=no_cache,
                narration_mode=narration_mode, mock_speech=mock_speech, keep_raw=keep_raw)
    raise typer.Exit(code)


def _tutorial_files(directory: Path) -> list[Path]:
    if directory.is_file():
        return [directory]
    return sorted(p for p in directory.rglob("*.y*ml") if p.suffix in (".yaml", ".yml"))


@app.command("generate-all")
@handle_errors
def generate_all(
    directory: Path = typer.Argument(..., exists=True, file_okay=False, help="Directory with tutorial YAML files."),
    profile: Optional[str] = ProfileOpt,
    voice: Optional[str] = VoiceOpt,
    output: Optional[str] = OutputOpt,
    no_cache: bool = NoCacheOpt,
    mock_speech: bool = MockOpt,
    stop_on_error: bool = typer.Option(False, "--stop-on-error", help="Stop after the first failing tutorial."),
    var: Optional[list[str]] = VarOpt,
) -> None:
    """Generate every tutorial in a directory sequentially."""
    files = _tutorial_files(directory)
    if not files:
        console.print(f"No tutorials found in {directory}")
        raise typer.Exit(1)
    summary: list[tuple[str, str]] = []
    for path in files:
        console.rule(str(path))
        try:
            code = _run(path, "generate", profile=profile, var=var, voice=voice, output=output, no_cache=no_cache,
                        mock_speech=mock_speech)
            status = "success" if code == 0 else ("cancelled" if code == 130 else "failed")
        except TutorialGeneratorError as exc:
            console.print(f"[red]Error:[/red] {exc}", highlight=False)
            status, code = "invalid", exc.exit_code
        summary.append((str(path), status))
        if code == 130 or (code != 0 and stop_on_error):
            break
    table = Table(title="generate-all summary")
    table.add_column("Tutorial")
    table.add_column("Result")
    for path_text, status in summary:
        table.add_row(path_text, status)
    console.print(table)
    raise typer.Exit(0 if all(s == "success" for _, s in summary) and len(summary) == len(files) else 1)


@app.command("list")
@handle_errors
def list_tutorials(
    directory: Path = typer.Argument(Path("tutorials"), exists=True, help="Directory to search."),
) -> None:
    """List tutorials with their validation status."""
    from tutorial_generator.validation import validate_tutorial

    table = Table(title=f"Tutorials in {directory}")
    for column in ("ID", "Title", "Steps", "Status", "File"):
        table.add_column(column, overflow="fold")
    failures = 0
    for path in _tutorial_files(directory):
        try:
            resolved = _load(path)
            report = validate_tutorial(resolved, check_environment=False)
            t = resolved.tutorial
            status = "[green]valid[/green]" if report.ok else f"[red]{len(report.errors)} error(s)[/red]"
            failures += 0 if report.ok else 1
            table.add_row(t.id, t.title, str(len(t.steps)), status, str(path))
        except TutorialGeneratorError as exc:
            failures += 1
            first = exc.problems[0] if isinstance(exc, ValidationFailed) and exc.problems else str(exc).splitlines()[0]
            table.add_row("?", "", "", f"[red]invalid[/red] {first[:100]}", str(path))
    console.print(table)
    if failures:
        raise typer.Exit(2)


@app.command()
@handle_errors
def schema(
    output: Path = typer.Option(Path("schemas"), "--output", "-o", help="Directory for the JSON schemas."),
) -> None:
    """Write JSON Schemas for tutorial and profile YAML files (used by VS Code)."""
    from tutorial_generator.schema import write_schemas

    target = output if output.is_absolute() else _project_root() / output
    for path in write_schemas(target):
        console.print(f"Wrote {path}")


# --------------------------------------------------------------------------- cache


@cache_app.command("clear")
@handle_errors
def cache_clear(profile: Optional[str] = ProfileOpt) -> None:
    """Delete all cached narration."""
    from tutorial_generator.speech.cache import SpeechCache

    directory = _cache_dir(profile)
    removed = SpeechCache(directory).clear()
    console.print(f"Removed {removed} file(s) from {directory}")


@cache_app.command("info")
@handle_errors
def cache_info(profile: Optional[str] = ProfileOpt) -> None:
    """Show speech cache statistics."""
    from tutorial_generator.speech.cache import SpeechCache

    directory = _cache_dir(profile)
    entries, size = SpeechCache(directory).stats()
    console.print(f"{directory}: {entries} narration segment(s), {size / 1_048_576:.1f} MiB")


def _cache_dir(profile: str | None) -> Path:
    from tutorial_generator.config import load_profile
    from tutorial_generator.models import Settings
    from tutorial_generator.utils.environment import VariableResolver

    root = _project_root()
    path = root / "profiles" / f"{profile or 'default'}.yaml"
    raw = load_profile(path, VariableResolver()) if path.is_file() else {}
    return (root / Settings.model_validate(raw).speech.cache_dir).resolve()


# --------------------------------------------------------------------------- inspect


@inspect_app.command("mouse")
@handle_errors
def inspect_mouse_cmd(once: bool = typer.Option(False, "--once", help="Print one snapshot and exit.")) -> None:
    """Show cursor position, monitor, active window, relative coordinates and DPI scaling."""
    from tutorial_generator.authoring import inspect_mouse

    inspect_mouse(console, once=once)


@inspect_app.command("desktop")
@handle_errors
def inspect_desktop_cmd(
    delay: int = typer.Option(3, "--delay", help="Seconds to hover over the control."),
    window_title_regex: Optional[str] = typer.Option(None, "--window-title-regex", "-w",
                                                     help="Dump the control tree of this window instead."),
    depth: int = typer.Option(3, "--depth", help="Tree depth for --window-title-regex."),
) -> None:
    """Display UI Automation properties of the control under the cursor (or a window's tree)."""
    from tutorial_generator.authoring import inspect_desktop

    inspect_desktop(console, delay=delay, window_title_regex=window_title_regex, depth=depth)


@inspect_app.command("browser")
@handle_errors
def inspect_browser_cmd(
    url: Optional[str] = typer.Argument(None, help="Page to open."),
    inspector: bool = typer.Option(False, "--inspector", help="Use the Playwright Inspector instead of Codegen."),
    engine: str = typer.Option("chromium", "--engine", help="chromium, chrome or msedge."),
) -> None:
    """Interactively identify stable browser selectors with Playwright Codegen/Inspector."""
    from tutorial_generator.authoring import inspect_browser

    raise typer.Exit(inspect_browser(console, url=url, mode="inspector" if inspector else "codegen", engine=engine))


@inspect_app.command("capture")
@handle_errors
def inspect_capture_cmd(
    output: Path = typer.Option(Path("assets/images/capture.png"), "--output", "-o", help="Image file to write."),
    region: Optional[str] = typer.Option(None, "--region", help="x,y,width,height (skips interactive selection)."),
    delay: int = typer.Option(3, "--delay", help="Seconds before the screenshot is taken."),
) -> None:
    """Select a screen region and save it as an image for image-based automation."""
    from tutorial_generator.authoring import capture_image

    parsed = None
    if region:
        try:
            x, y, w, h = (int(v) for v in region.split(","))
        except ValueError:
            raise ConfigurationError("--region must be x,y,width,height") from None
        parsed = (x, y, w, h)
    target = output if output.is_absolute() else _project_root() / output
    capture_image(console, target, region=parsed, delay=delay)


def main() -> None:
    try:
        app()
    except KeyboardInterrupt:
        console.print("[yellow]Cancelled.[/yellow]")
        sys.exit(130)


if __name__ == "__main__":
    main()
