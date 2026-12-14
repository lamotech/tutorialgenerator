"""TutorialGenerator – automated production of software tutorial videos."""

from __future__ import annotations

from pathlib import Path

__all__ = ["__version__", "PACKAGE_ROOT", "find_project_root"]

__version__ = "1.0.0"

PACKAGE_ROOT = Path(__file__).resolve().parent


def find_project_root(start: Path | None = None) -> Path:
    """Locate the project root (directory containing ``pyproject.toml`` or ``profiles``).

    Falls back to the current working directory, so the CLI also works when the
    package is installed outside a checkout.
    """
    candidates = [start or Path.cwd(), PACKAGE_ROOT]
    for base in candidates:
        base = base.resolve()
        for directory in (base, *base.parents):
            if (directory / "profiles").is_dir() and (directory / "pyproject.toml").is_file():
                return directory
    return Path.cwd().resolve()
