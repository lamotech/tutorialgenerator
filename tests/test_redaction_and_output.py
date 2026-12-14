from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from conftest import simple_tutorial
from tutorial_generator.config import load_tutorial
from tutorial_generator.utils.environment import create_run_directory, slugify
from tutorial_generator.utils.logging import SECRETS, RedactingFilter, SecretRegistry, attach_run_log, detach_run_log, get_logger


def test_registry_redacts_longest_first() -> None:
    registry = SecretRegistry()
    registry.add("abc123")
    registry.add("abc123456")
    registry.add("x")  # too short to be registered
    assert registry.redact("key=abc123456 other=abc123 x") == "key=*** other=*** x"
    assert registry.redact_obj({"a": ["abc123"], "n": 1}) == {"a": ["***"], "n": 1}


def test_environment_secrets_are_registered(monkeypatch) -> None:
    registry = SecretRegistry()
    monkeypatch.setenv("AZURE_SPEECH_KEY", "azure-secret-value")
    monkeypatch.setenv("OPENCASE_PASSWORD", "pw-very-secret")
    monkeypatch.setenv("OPENCASE_BASE_URL", "https://demo.example")
    registry.add_environment()
    text = registry.redact("azure-secret-value pw-very-secret https://demo.example")
    assert text == "*** *** https://demo.example"


def test_log_records_and_tracebacks_are_redacted(tmp_path: Path) -> None:
    SECRETS.add("topsecret-pw")
    handler = attach_run_log(tmp_path / "run.log")
    try:
        log = get_logger("test")
        log.info("Typing %s into the field", "topsecret-pw")
        try:
            raise ValueError("failed with topsecret-pw")
        except ValueError:
            log.exception("boom")
    finally:
        detach_run_log(handler)
    content = (tmp_path / "run.log").read_text(encoding="utf-8")
    assert "topsecret-pw" not in content
    assert "Typing *** into the field" in content


def test_redacting_filter_handles_args() -> None:
    SECRETS.add("hunter22")
    record = logging.LogRecord("x", logging.INFO, "f", 1, "value=%s", ("hunter22",), None)
    RedactingFilter().filter(record)
    assert record.getMessage() == "value=***"


def test_sensitive_action_values_are_registered(write_tutorial, project_root) -> None:
    data = simple_tutorial()
    data["steps"][0]["actions"][1].update(text="${PASSWORD_VALUE}", sensitive=True)
    resolved = load_tutorial(write_tutorial(data), project_root, environ={"PASSWORD_VALUE": "s3cr3t-value"})
    action = resolved.tutorial.steps[0].actions[1]
    assert "s3cr3t-value" not in action.summary()
    assert SECRETS.redact("s3cr3t-value") == "***"


def test_run_directory_layout(tmp_path: Path) -> None:
    now = datetime(2026, 12, 14, 9, 0, 0)
    first = create_run_directory(tmp_path, "create-case", now)
    second = create_run_directory(tmp_path, "create-case", now)
    assert first == tmp_path / "create-case" / "2026-12-14_090000"
    assert second.name == "2026-12-14_090000-2"
    assert first.is_dir() and second.is_dir()


def test_slugify() -> None:
    assert slugify("Opret sag / test") == "Opret-sag-test"
    assert slugify("..") == "tutorial"
