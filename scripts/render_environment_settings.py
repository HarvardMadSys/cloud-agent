"""Render ENVIRONMENT.md's settings tables from the registries that define them.

Two tables sit between markers and are generated:

- the saved settings an environment variable imports, from ``cloud_agent/settings_pages/``: the
  variable, the admin page and label, the default and the values accepted;
- the host settings, from ``cloud_agent_shared/host_settings.py``: the variable, label, default,
  range and description.

Edit the registry, then run ``uv run python scripts/render_environment_settings.py``.
``tests/unit/test_environment_inventory.py`` fails while a table is out of date.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from cloud_agent.settings import GENERATED_ON_FIRST_START, SETTINGS
from cloud_agent.settings_pages import SETTINGS_PAGES
from cloud_agent_shared.host_settings import HOST_SETTINGS, HostSetting

if TYPE_CHECKING:
    from cloud_agent.setting_definition import Setting

INVENTORY = Path(__file__).resolve().parents[1] / "ENVIRONMENT.md"
BEGIN = "<!-- host-settings:begin: generated, edit the registry instead -->"
END = "<!-- host-settings:end -->"
SAVED_BEGIN = "<!-- saved-settings:begin: generated, edit the registry instead -->"
SAVED_END = "<!-- saved-settings:end -->"

#: The number and the title of the page of each setting under Admin → Settings.
PAGES = {
    setting.key: (number, page.title)
    for number, page in enumerate(SETTINGS_PAGES)
    for group in page.groups
    for setting in group.settings
}


def _table_row(cells: tuple[str, ...]) -> str:
    return "| " + " | ".join(cell.replace("|", r"\|") for cell in cells) + " |"


def _number(value: float) -> str:
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,}"


def _amount(setting: Setting | HostSetting, value: float) -> str:
    if setting.unit == "port":
        return f"{value:.0f}"
    counted = setting.unit in {None, "count"}
    return _number(value) if counted else f"{_number(value)} {setting.unit}"


def _row(setting: HostSetting) -> str:
    return _table_row(
        (
            f"`{setting.env}`",
            setting.label,
            _amount(setting, setting.default),
            f"{setting.minimum:,} to {_amount(setting, setting.maximum)}",
            setting.description,
        )
    )


def _saved_default(setting: Setting) -> str:
    if setting.key in GENERATED_ON_FIRST_START:
        return "Generated on first start"
    if isinstance(setting.default, bool):
        return "`true`" if setting.default else "`false`"
    if isinstance(setting.default, (int, float)):
        return _amount(setting, setting.default)
    return f"`{setting.default}`" if setting.default else "Empty"


def _saved_accepts(setting: Setting) -> str:
    if setting.choices:
        return ", ".join(f"`{choice}`" for choice in setting.choices)
    if setting.kind in {"integer", "number"} and setting.minimum is not None:
        if setting.maximum is None:
            return f"At least {_amount(setting, setting.minimum)}"
        return f"{_number(setting.minimum)} to {_amount(setting, setting.maximum)}"
    if setting.secret:
        return "Secret, encrypted"
    if setting.https_only:
        return "HTTPS URL"
    return "URL" if setting.url else ""


def _saved_row(setting: Setting) -> str:
    return _table_row(
        (
            f"`{setting.env}`",
            PAGES[setting.key][1],
            setting.label,
            _saved_default(setting),
            _saved_accepts(setting),
        )
    )


def saved_settings_table() -> str:
    """The generated saved settings block, markers included."""
    imported = sorted(
        (setting for setting in SETTINGS if setting.env),
        key=lambda s: (PAGES[s.key], s.env or ""),
    )
    rows = [
        SAVED_BEGIN,
        "",
        "| Variable | Admin page | Admin label | Default | Accepts |",
        "|---|---|---|---|---|",
        *(_saved_row(setting) for setting in imported),
        "",
        SAVED_END,
    ]
    return "\n".join(rows)


def host_settings_table() -> str:
    """The generated host settings block, markers included."""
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


def _replace(text: str, begin: str, end: str, block: str) -> str:
    start, stop = text.find(begin), text.find(end)
    if start < 0 or stop < start:
        raise ValueError(f"{INVENTORY.name} has no {begin!r} … {end!r} markers")
    return text[:start] + block + text[stop + len(end) :]


def rendered(text: str) -> str:
    """``text`` with its generated blocks replaced by the current ones."""
    text = _replace(text, SAVED_BEGIN, SAVED_END, saved_settings_table())
    return _replace(text, BEGIN, END, host_settings_table())


def main() -> int:
    """Rewrite the blocks in place."""
    text = INVENTORY.read_text(encoding="utf-8")
    INVENTORY.write_text(rendered(text), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
