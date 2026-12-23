"""Every script under ``scripts/`` still imports against the code it drives.

Nothing runs these on a schedule: they are measurement and maintenance tools
an operator reaches for by hand, so a rename in a package they import breaks
them silently. ``measure_admin_usage.py`` imported the store module the
storage-boundary refactor deleted, and stayed broken for a month without
anything noticing. Importing each one is cheap and catches exactly that,
without running what it measures.
"""

from __future__ import annotations

import importlib
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


def test_every_script_imports() -> None:
    broken = {}
    for path in sorted(SCRIPTS.glob("*.py")):
        try:
            importlib.import_module(f"scripts.{path.stem}")
        except Exception as error:  # name every broken script, not the first
            broken[path.name] = repr(error)
    assert not broken
