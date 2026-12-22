"""Render ENVIRONMENT.md's host settings table from the registry that defines them.

The table between the markers is generated: the variable, label, default, range
and description of every setting in ``cloud_agent_shared/host_settings.py``.
Edit the registry, then run ``uv run python scripts/render_environment_settings.py``.
``tests/unit/test_environment_inventory.py`` fails while the table is out of date.
"""

from __future__ import annotations

import sys
from pathlib import Path

from cloud_agent_shared.host_settings import HOST_SETTINGS, HostSetting

INVENTORY = Path(__file__).resolve().parents[1] / "ENVIRONMENT.md"
BEGIN = "<!-- host-settings:begin: generated, edit the registry instead -->"
END = "<!-- host-settings:end -->"

#: How each unit reads after a number.
_UNITS = {
    "seconds": " seconds",
    "MiB": " MiB",
    "KiB": " KiB",
    "count": "",
    "millicores": " millicores",
}


def _amount(setting: HostSetting, value: int) -> str:
    return f"{value:,}{_UNITS[setting.unit]}"


def _row(setting: HostSetting) -> str:
    cells = (
        f"`{setting.env}`",
        setting.label,
        _amount(setting, setting.default),
        f"{setting.minimum:,} to {_amount(setting, setting.maximum)}",
        setting.description,
    )
    return "| " + " | ".join(cell.replace("|", r"\|") for cell in cells) + " |"


def host_settings_table() -> str:
    """The generated block, markers included."""
    rows = [
        BEGIN,
        "",
        "| Variable | Admin label | Default | Range | What it sets |",
        "|---|---|---|---|---|",
        *(_row(setting) for setting in HOST_SETTINGS),
        "",
        END,
    ]
    return "\n".join(rows)


def rendered(text: str) -> str:
    """``text`` with its generated block replaced by the current one."""
    start, end = text.find(BEGIN), text.find(END)
    if start < 0 or end < start:
        raise ValueError(f"{INVENTORY.name} has no host-settings markers")
    return text[:start] + host_settings_table() + text[end + len(END) :]


def main() -> int:
    """Rewrite the block in place."""
    text = INVENTORY.read_text(encoding="utf-8")
    INVENTORY.write_text(rendered(text), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
