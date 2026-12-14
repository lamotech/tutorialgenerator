"""JSON Schema generation for tutorial and profile YAML files (VS Code YAML extension)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tutorial_generator.models import Settings, Tutorial

__all__ = ["tutorial_schema", "profile_schema", "write_schemas"]


def _finalize(schema: dict[str, Any], title: str, schema_id: str) -> dict[str, Any]:
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": schema_id, "title": title, **schema}


def tutorial_schema() -> dict[str, Any]:
    schema = Tutorial.model_json_schema(mode="validation")
    return _finalize(schema, "TutorialGenerator tutorial", "tutorialgen://schemas/tutorial.schema.json")


def profile_schema() -> dict[str, Any]:
    schema = Settings.model_json_schema(mode="validation")
    return _finalize(schema, "TutorialGenerator profile", "tutorialgen://schemas/profile.schema.json")


def write_schemas(directory: Path) -> list[Path]:
    directory.mkdir(parents=True, exist_ok=True)
    written = []
    for name, schema in (("tutorial.schema.json", tutorial_schema()), ("profile.schema.json", profile_schema())):
        path = directory / name
        path.write_text(json.dumps(schema, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written.append(path)
    return written
