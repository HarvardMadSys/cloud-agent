"""What the settings pages tell an administrator about each setting.

A setting's description is a one-line summary in plain words; the rest is in
the guide section its ``guide`` names, which the page links to as "Learn more".
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from cloud_agent import settings
from cloud_agent.domain import subscriptions
from cloud_agent.schemas.admin_hosts import host_setting_definitions
from cloud_agent_shared.host_settings import HOST_SETTINGS

REPO = Path(__file__).resolve().parents[2]
GUIDES = REPO / "docs" / "developer"
#: About two lines in the settings page's help column at its narrowest.
SUMMARY_CHARACTERS = 140
#: A guide section as the frontend builds its address: a page, then its anchor.
GUIDE = re.compile(r"([a-z0-9-]+)\.md#([a-z0-9-]+)")
#: An environment variable's name, such as ``AGENT_SMTP_HOST``.
ENVIRONMENT_NAME = re.compile(r"\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b")
_INCLUDE = re.compile(r"^```\{include\} (\S+)$")
_HEADING = re.compile(r"^#{1,4} (.+)$")

EVERY_SETTING = [*settings.SETTINGS, *HOST_SETTINGS]


def _ids(setting) -> str:
    return setting.key


def _lines(page: Path) -> list[str]:
    """A page's lines, with each file it includes in its place."""
    lines: list[str] = []
    for line in page.read_text(encoding="utf-8").splitlines():
        included = _INCLUDE.match(line)
        if included:
            lines.extend(_lines((page.parent / included.group(1)).resolve()))
        else:
            lines.append(line)
    return lines


def _anchors(page: Path) -> list[str]:
    """The anchors of a page's headings, made as MyST makes them for the site.

    Headings in code fences are not headings. Inline code and emphasis marks
    are not part of the text an anchor is made from.
    """
    anchors: list[str] = []
    fenced = False
    for line in _lines(page):
        if line.startswith("```"):
            fenced = not fenced
            continue
        heading = None if fenced else _HEADING.match(line)
        if heading:
            text = re.sub(r"[`*]", "", heading.group(1))
            text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
            anchors.append(re.sub(r"[^\w\- ]", "", text.lower()).replace(" ", "-"))
    return anchors


def _summary(setting) -> str:
    """The description less the vendor's terms a subscription switch quotes.

    The design record has each such switch quote its vendor's terms, so that
    an administrator reads them where the switch is.
    """
    description = setting.description
    for terms in subscriptions._TERMS.values():
        description = description.replace(terms, "")
    return description.strip()


@pytest.mark.parametrize("setting", [s for s in EVERY_SETTING if s.guide], ids=_ids)
def test_a_guide_names_a_section_the_published_guides_have(setting) -> None:
    shape = GUIDE.fullmatch(setting.guide)
    assert shape, f"{setting.key}: use page.md#section, not {setting.guide!r}"
    page, anchor = shape.groups()
    path = GUIDES / f"{page}.md"
    assert path.is_file(), f"{setting.key}: docs/developer has no {page}.md"
    # Once: a second heading of the same name gets another anchor.
    assert _anchors(path).count(anchor) == 1, f"{setting.key}: {page}.md has no #{anchor}"


@pytest.mark.parametrize("setting", EVERY_SETTING, ids=_ids)
def test_a_summary_fits_beside_its_field(setting) -> None:
    assert len(_summary(setting)) <= SUMMARY_CHARACTERS, setting.description


@pytest.mark.parametrize("setting", EVERY_SETTING, ids=_ids)
def test_what_an_administrator_reads_names_no_variable_or_other_service(setting) -> None:
    for field in ("label", "description", "hint", "apply_description"):
        text = getattr(setting, field, "")
        assert not ENVIRONMENT_NAME.search(text), (setting.key, field, text)
        assert "hybridinference" not in text.lower(), (setting.key, field, text)


def test_the_settings_pages_receive_each_guide() -> None:
    application = {
        definition["key"]: definition.get("guide")
        for definition in (setting.definition() for setting in settings.SETTINGS)
    }
    assert application["accounts.admin_emails"] == "local-accounts.md#the-first-administrator"
    # A setting no guide explains sends none.
    assert application["accounts.signup_notify_emails"] is None

    hosts = {definition.key: definition.guide for definition in host_setting_definitions()}
    assert hosts == {setting.key: setting.guide for setting in HOST_SETTINGS}
    assert all(hosts.values())


def test_the_guide_reader_finds_included_and_formatted_headings() -> None:
    """``configuration.md`` includes ENVIRONMENT.md; a heading's code marks go."""
    anchors = _anchors(GUIDES / "configuration.md")
    assert "web-search" in anchors
    assert "control-plane-cloud_agent" in anchors
