"""Render the layers in Code structure from ``apps/backend/architecture.toml``.

The picture and the table between the markers are generated. Edit the map, then run
``uv run python scripts/render_layers.py``. ``tests/unit/test_layers.py`` fails while they are out
of date.
"""

from __future__ import annotations

import sys
import textwrap
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAYERS = ROOT / "apps" / "backend" / "architecture.toml"
PAGE = ROOT / "docs" / "developer" / "code-structure.md"
BEGIN = "<!-- layers:begin: generated, edit apps/backend/architecture.toml instead -->"
END = "<!-- layers:end -->"


def layers_block() -> str:
    """The generated block, markers included."""
    programs = tomllib.loads(LAYERS.read_text(encoding="utf-8")).values()
    picture = []
    table = ["| Program | Layer | What it holds |", "|---|---|---|"]
    for program in programs:
        picture += ["", f"{program['title'].upper()}  {program['package']}/"]
        for layer in program["layers"]:
            names = [name for name in layer["modules"] if name != "__init__"]
            picture += textwrap.wrap(
                "  ".join(names or layer["modules"]),
                width=94,
                initial_indent=f"  {layer['name']:<14}",
                subsequent_indent=" " * 16,
                break_on_hyphens=False,
            )
            table.append(f"| {program['title']} | `{layer['name']}` | {layer['holds']} |")
    return "\n".join([BEGIN, "", "```text", *picture[1:], "```", "", *table, "", END])


def rendered(text: str) -> str:
    """``text`` with its generated block replaced by the current one."""
    start, stop = text.find(BEGIN), text.find(END)
    if start < 0 or stop < start:
        raise ValueError(f"{PAGE.name} has no {BEGIN!r} … {END!r} markers")
    return text[:start] + layers_block() + text[stop + len(END) :]


def main() -> int:
    """Rewrite the block in place."""
    PAGE.write_text(rendered(PAGE.read_text(encoding="utf-8")), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
