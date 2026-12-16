from __future__ import annotations

import re

from pathlib import Path

import pytest

from conftest import simple_tutorial
from tutorial_generator.config import build_cli_overrides, deep_merge, load_tutorial, load_yaml
from tutorial_generator.exceptions import ConfigurationError, MissingVariableError, ValidationFailed
from tutorial_generator.utils.environment import VariableResolver


def test_yaml_rejects_duplicate_keys(tmp_path: Path) -> None:
    path = tmp_path / "dup.yaml"
    path.write_text("id: a\nid: b\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="duplicate key 'id'"):
        load_yaml(path)


def test_yaml_must_be_mapping(tmp_path: Path) -> None:
    path = tmp_path / "list.yaml"
    path.write_text("- a\n- b\n", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="mapping"):
        load_yaml(path)


def test_deep_merge_replaces_lists_and_merges_dicts() -> None:
    base = {"a": {"x": 1, "y": [1, 2]}, "b": 1}
    merged = deep_merge(base, {"a": {"y": [3]}, "c": 2})
    assert merged == {"a": {"x": 1, "y": [3]}, "b": 1, "c": 2}
    assert base["a"]["y"] == [1, 2]  # not mutated


def test_precedence_cli_over_tutorial_over_profile(write_tutorial, project_root, test_overrides) -> None:
    data = simple_tutorial(speech={"voice": "da-DK-JeppeNeural", "rate": "+5%"})
    path = write_tutorial(data)
    resolved = load_tutorial(path, project_root, cli_overrides=test_overrides)
    # tutorial overrides the profile ...
    assert resolved.settings.speech.voice == "da-DK-JeppeNeural"
    assert resolved.settings.speech.rate == "+5%"
    # ... untouched profile values stay ...
    assert resolved.settings.mouse.highlight_color == "#FFCC00"
    assert resolved.settings.speech.pronunciations  # from profiles/default.yaml
    # ... and the CLI wins over both.
    cli = deep_merge(test_overrides, build_cli_overrides(voice="da-DK-ChristelNeural", no_cache=True))
    resolved = load_tutorial(path, project_root, cli_overrides=cli)
    assert resolved.settings.speech.voice == "da-DK-ChristelNeural"
    assert resolved.settings.speech.cache is False


def test_application_defaults_without_profile(write_tutorial, project_root, tmp_path) -> None:
    path = write_tutorial(simple_tutorial(profile=str(tmp_path / "empty.yaml")))
    (tmp_path / "empty.yaml").write_text("{}\n", encoding="utf-8")
    resolved = load_tutorial(path, project_root)
    assert resolved.settings.speech.rate == "0%"
    assert resolved.settings.recording.width == 1920


def test_missing_profile_is_an_error(write_tutorial, project_root) -> None:
    path = write_tutorial(simple_tutorial(profile="does-not-exist"))
    with pytest.raises(ConfigurationError, match="profile 'does-not-exist' not found"):
        load_tutorial(path, project_root)


def test_environment_substitution(write_tutorial, project_root) -> None:
    data = simple_tutorial(variables={"base": "${DEMO_URL}/app", "title": "Sag"})
    data["setup"] = [{"action": "browser.launch"}, {"action": "browser.goto", "url": "${base}?q=${title}"}]
    path = write_tutorial(data)
    resolved = load_tutorial(path, project_root, environ={"DEMO_URL": "https://demo.example"})
    assert resolved.tutorial.setup[1].url == "https://demo.example/app?q=Sag"
    assert resolved.tutorial.variables["base"] == "https://demo.example/app"


def test_variable_override_from_cli(write_tutorial, project_root) -> None:
    data = simple_tutorial(variables={"word": "a"})
    data["steps"][0]["narration"] = 'Ord ${word} <bookmark mark="click"/>'
    path = write_tutorial(data)
    resolved = load_tutorial(path, project_root, variable_overrides={"word": "b"}, environ={})
    assert "Ord b" in resolved.tutorial.steps[0].narration


def test_missing_variable_fails_with_location(write_tutorial, project_root) -> None:
    data = simple_tutorial()
    data["steps"][0]["actions"][1]["text"] = "${NOT_DEFINED_ANYWHERE}"
    path = write_tutorial(data)
    with pytest.raises(ValidationFailed) as info:
        load_tutorial(path, project_root, environ={})
    message = str(info.value)
    assert "step 'one'" in message and "NOT_DEFINED_ANYWHERE" in message and "actions[1].text" in message


def test_literal_dollar_brace_escape() -> None:
    resolver = VariableResolver(variables={}, builtins={}, environ={})
    assert resolver.substitute_text("cost $${x}") == "cost ${x}"
    with pytest.raises(MissingVariableError):
        resolver.substitute_text("${x}")


def test_builtin_variables(write_tutorial, project_root) -> None:
    data = simple_tutorial()
    data["setup"] = [{"action": "browser.launch"}, {"action": "browser.goto", "url": "${tutorial_dir_uri}/page.html"}]
    path = write_tutorial(data)
    resolved = load_tutorial(path, project_root, environ={})
    assert resolved.tutorial.setup[1].url.startswith("file:///")


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda d: d["steps"][0]["actions"].append({"action": "browser.clik", "selector": "#a"}),
         "step 'one': actions[2]: unknown action 'browser.clik'"),
        (lambda d: d["steps"][0]["actions"][0].update(colour="red"),
         "step 'one': actions[0]<mouse.click>.colour: unknown property"),
        (lambda d: d["steps"][1].pop("id"), "steps[1].id: required property is missing"),
        (lambda d: d.update(speech={"rate": "very fast"}), "speech.rate: Value error, invalid speech rate"),
        (lambda d: d["steps"][0]["actions"][0].update(at=-1), "actions[0]<mouse.click>.at"),
    ],
)
def test_validation_messages_name_file_step_and_property(write_tutorial, project_root, mutate, expected) -> None:
    data = simple_tutorial()
    mutate(data)
    path = write_tutorial(data)
    with pytest.raises(ValidationFailed) as info:
        load_tutorial(path, project_root)
    assert str(path) in str(info.value)
    assert expected in str(info.value)


def test_browser_target_requires_exactly_one_locator(write_tutorial, project_root) -> None:
    data = simple_tutorial()
    data["setup"] = [
        {"action": "browser.launch"},
        {"action": "browser.click", "target": {"role": "button", "text": "x"}},
    ]
    with pytest.raises(ValidationFailed, match="exactly one of"):
        load_tutorial(write_tutorial(data), project_root)


def test_build_cli_overrides() -> None:
    overrides = build_cli_overrides(voice="v", output="out", no_cache=True, narration_mode="live", mock_speech=True)
    assert overrides == {
        "speech": {"voice": "v", "cache": False, "mode": "live", "provider": "mock"},
        "output": {"directory": "out"},
    }


def test_example_tutorials_are_valid(project_root: Path) -> None:
    for path in sorted((project_root / "tutorials").rglob("*.yaml")):
        # Environment variables (upper-case ${NAME}) get a dummy value; the base URL must be an allowed host.
        names = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)\}", path.read_text(encoding="utf-8")))
        env = {name: "123" for name in names} | {"OPENCASE_BASE_URL": "http://localhost:8080"}
        from tutorial_generator.validation import validate_tutorial

        resolved = load_tutorial(path, project_root, environ=env)
        report = validate_tutorial(resolved, check_environment=False)
        assert report.ok, (path, report.errors)
