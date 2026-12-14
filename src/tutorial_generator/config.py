"""Loading, merging and validating profiles and tutorial files.

Precedence (highest first): command-line overrides, tutorial file, profile,
application defaults (the Pydantic model defaults).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml
from pydantic import ValidationError

from tutorial_generator.exceptions import ConfigurationError, ValidationFailed
from tutorial_generator.models import SETTINGS_SECTIONS, Settings, Tutorial
from tutorial_generator.utils.environment import SubstitutionProblem, VariableResolver
from tutorial_generator.utils.logging import SECRETS

__all__ = [
    "ResolvedTutorial",
    "load_yaml",
    "deep_merge",
    "load_profile",
    "load_tutorial",
    "format_validation_error",
    "build_cli_overrides",
]


# --------------------------------------------------------------------------- YAML


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate mapping keys (a common, silent YAML mistake)."""


def _construct_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                None, None, f"duplicate key '{key}'", key_node.start_mark
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping)


def load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ConfigurationError("file not found", source=str(path))
    try:
        text = path.read_text(encoding="utf-8")
        data = yaml.load(text, Loader=_UniqueKeyLoader)  # noqa: S506 - SafeLoader subclass
    except UnicodeDecodeError as exc:
        raise ConfigurationError(f"file is not valid UTF-8: {exc}", source=str(path)) from exc
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"invalid YAML: {exc}", source=str(path)) from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigurationError("the document must be a YAML mapping", source=str(path))
    return data


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into a copy of ``base`` (lists are replaced)."""
    result = copy.deepcopy(dict(base))
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), Mapping):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


# --------------------------------------------------------------------------- errors


def _loc_to_text(loc: tuple[Any, ...]) -> str:
    text = ""
    for part in loc:
        if isinstance(part, int):
            text += f"[{part}]"
        elif isinstance(part, str) and ("." in part or part.startswith("function-")) and text:
            # discriminated-union tag (e.g. 'browser.click') - show as annotation
            text += f"<{part}>" if not part.startswith("function-") else ""
        else:
            text += f".{part}" if text else str(part)
    return text


def format_validation_error(exc: ValidationError, raw: Mapping[str, Any] | None = None) -> list[str]:
    """Turn Pydantic errors into ``step 'id': actions[0]<browser.click>.selector: message`` lines."""
    problems = []
    for error in exc.errors():
        loc = tuple(error.get("loc", ()))
        step_label = ""
        if raw is not None and len(loc) >= 2 and loc[0] == "steps" and isinstance(loc[1], int):
            steps = raw.get("steps") or []
            if loc[1] < len(steps) and isinstance(steps[loc[1]], Mapping) and steps[loc[1]].get("id"):
                step_label = f"step '{steps[loc[1]]['id']}': "
                loc = loc[2:]
        location = _loc_to_text(loc) or "(document)"
        message = error.get("msg", "invalid value")
        if error.get("type") == "extra_forbidden":
            message = "unknown property"
        elif error.get("type") == "union_tag_invalid":
            tag = (error.get("ctx") or {}).get("tag")
            message = f"unknown action '{tag}'"
        elif error.get("type") == "missing":
            message = "required property is missing"
        problems.append(f"{step_label}{location}: {message}")
    return problems


# --------------------------------------------------------------------------- loading


@dataclass
class ResolvedTutorial:
    """A validated tutorial with its effective settings."""

    path: Path
    tutorial: Tutorial
    settings: Settings
    project_root: Path
    profile_path: Path | None
    raw: dict[str, Any] = field(repr=False, default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def tutorial_dir(self) -> Path:
        return self.path.parent

    def resolve_path(self, value: str | Path) -> Path:
        """Resolve a referenced file: absolute, relative to the tutorial, then project root."""
        path = Path(value)
        if path.is_absolute():
            return path
        for base in (self.tutorial_dir, self.project_root):
            candidate = (base / path).resolve()
            if candidate.exists():
                return candidate
        return (self.project_root / path).resolve()

    def project_path(self, value: str | Path) -> Path:
        path = Path(value)
        return path if path.is_absolute() else (self.project_root / path).resolve()


def builtin_variables(tutorial_path: Path, project_root: Path) -> dict[str, str]:
    tutorial_dir = tutorial_path.parent.resolve()
    return {
        "project_root": str(project_root),
        "project_root_uri": project_root.resolve().as_uri(),
        "tutorial_dir": str(tutorial_dir),
        "tutorial_dir_uri": tutorial_dir.as_uri(),
        "tutorial_file": str(tutorial_path.resolve()),
    }


def _profile_path(name: str, project_root: Path, tutorial_dir: Path) -> Path:
    candidate = Path(name)
    if candidate.suffix in (".yaml", ".yml"):
        for base in (tutorial_dir, project_root):
            path = candidate if candidate.is_absolute() else base / candidate
            if path.is_file():
                return path.resolve()
        return (project_root / candidate).resolve()
    return (project_root / "profiles" / f"{name}.yaml").resolve()


def load_profile(path: Path, resolver: VariableResolver) -> dict[str, Any]:
    raw = load_yaml(path)
    problems: list[SubstitutionProblem] = []
    raw = resolver.substitute(raw, problems=problems)
    if problems:
        raise ValidationFailed(
            str(path), [f"{p.path}: variable '{p.name}' is not defined" for p in problems]
        )
    try:
        Settings.model_validate(raw)
    except ValidationError as exc:
        raise ValidationFailed(str(path), format_validation_error(exc)) from None
    return raw


def build_cli_overrides(
    *,
    voice: str | None = None,
    output: str | None = None,
    no_cache: bool = False,
    narration_mode: str | None = None,
    mock_speech: bool = False,
    browser_engine: str | None = None,
    interaction: str | None = None,
    headless: bool | None = None,
    keep_raw: bool | None = None,
    burn_subtitles: bool | None = None,
) -> dict[str, Any]:
    overrides: dict[str, Any] = {}

    def put(section: str, key: str, value: Any) -> None:
        overrides.setdefault(section, {})[key] = value

    if voice:
        put("speech", "voice", voice)
    if no_cache:
        put("speech", "cache", False)
    if narration_mode:
        put("speech", "mode", narration_mode)
    if mock_speech:
        put("speech", "provider", "mock")
    if output:
        put("output", "directory", output)
    if browser_engine:
        put("browser", "engine", browser_engine)
    if interaction:
        put("browser", "interaction", interaction)
    if headless is not None:
        put("browser", "headless", headless)
    if keep_raw is not None:
        put("output", "keep_raw_recording", keep_raw)
    if burn_subtitles is not None:
        put("video", "burn_subtitles", burn_subtitles)
    return overrides


def load_tutorial(
    path: Path,
    project_root: Path,
    *,
    cli_overrides: Mapping[str, Any] | None = None,
    variable_overrides: Mapping[str, str] | None = None,
    profile_override: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> ResolvedTutorial:
    """Load a tutorial, substitute variables, merge configuration and validate the models."""
    path = path.resolve()
    source = str(path)
    raw = load_yaml(path)
    builtins = builtin_variables(path, project_root)
    env_kwargs = {"environ": environ} if environ is not None else {}

    # 1. Variables may themselves reference environment/built-in variables.
    raw_variables = raw.get("variables") or {}
    if not isinstance(raw_variables, Mapping):
        raise ConfigurationError("'variables' must be a mapping", source=source, prop="variables")
    base_resolver = VariableResolver(variables={}, builtins=builtins, **env_kwargs)
    problems: list[SubstitutionProblem] = []
    variables = base_resolver.substitute(dict(raw_variables), path="variables", problems=problems)
    variables.update(variable_overrides or {})

    # 2. Substitute ${...} everywhere else.
    resolver = VariableResolver(variables=variables, builtins=builtins, **env_kwargs)
    body = {k: v for k, v in raw.items() if k != "variables"}
    body = resolver.substitute(body, problems=problems)
    if problems:
        raise ValidationFailed(source, [_describe_problem(p, raw) for p in problems])
    body["variables"] = variables

    # 3. Validate the tutorial document.
    try:
        tutorial = Tutorial.model_validate(body)
    except ValidationError as exc:
        raise ValidationFailed(source, format_validation_error(exc, raw)) from None

    # 4. Merge profile, tutorial overrides and CLI overrides into the effective settings.
    profile_name = profile_override or tutorial.profile
    profile_path = _profile_path(profile_name, project_root, path.parent)
    if profile_path.is_file():
        profile_raw = load_profile(profile_path, VariableResolver(variables={}, builtins=builtins, **env_kwargs))
    elif profile_name == "default" and not profile_override:
        profile_raw, profile_path = {}, None
    else:
        raise ConfigurationError(f"profile '{profile_name}' not found ({profile_path})", source=source, prop="profile")

    merged: dict[str, Any] = dict(profile_raw)
    tutorial_overrides = tutorial.model_dump(include=set(SETTINGS_SECTIONS), exclude_unset=True)
    merged = deep_merge(merged, tutorial_overrides)
    if tutorial.language:
        merged["language"] = tutorial.language
    merged = deep_merge(merged, dict(cli_overrides or {}))
    try:
        settings = Settings.model_validate(merged)
    except ValidationError as exc:
        raise ValidationFailed(source, ["effective configuration: " + p for p in format_validation_error(exc)]) from None

    # 5. Secrets: sensitive action values must never reach logs.
    SECRETS.add_environment(settings.security.secret_env_patterns)
    for _phase, _step, _index, action in tutorial.all_actions():
        for value in action.secret_values():
            SECRETS.add(value)

    return ResolvedTutorial(
        path=path,
        tutorial=tutorial,
        settings=settings,
        project_root=project_root,
        profile_path=profile_path,
        raw=raw,
    )


def _describe_problem(problem: SubstitutionProblem, raw: Mapping[str, Any]) -> str:
    location = problem.path
    parts = location.split(".")
    if parts and parts[0].startswith("steps["):
        try:
            index = int(parts[0][len("steps[") : parts[0].index("]")])
            step_id = (raw.get("steps") or [])[index].get("id")
            location = f"step '{step_id}': " + ".".join(parts[1:]) if step_id else location
        except (ValueError, IndexError, AttributeError):
            pass
    return f"{location}: variable '{problem.name}' is not defined (tutorial variables, built-ins or environment)"
