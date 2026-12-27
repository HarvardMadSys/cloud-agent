"""The deployment's site files: Terms of Service, the Team page and the source link."""

from __future__ import annotations

import base64
import os
from typing import TYPE_CHECKING

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Response

from cloud_agent.api import admin_settings, auth, site_config
from cloud_agent.app import create_app, create_mcp_app
from cloud_agent.deployment import site_content

if TYPE_CHECKING:
    from pathlib import Path

SITE_YAML = """\
source_url: https://github.com/example/cloud-agent
members:
  - name: Ada Lovelace
    website: https://ada.example.org/
    badge: {en: Lead, zh-CN: 负责人}
    roles:
      - {en: Professor, zh-CN: 教授}
      - Visiting scholar
  - name: Grace Hopper
"""


@pytest.fixture
def site_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(site_content, "SITE_CONTENT_DIR", tmp_path)
    return tmp_path


def test_reads_terms_by_locale_and_the_team(site_dir: Path) -> None:
    (site_dir / "terms.en.txt").write_text("Terms.\n\nSecond paragraph.\n")
    (site_dir / "terms.zh-CN.txt").write_text("条款。\n")
    (site_dir / "site.yaml").write_text(SITE_YAML)

    content = site_content.site_content()

    assert content.terms == {"en": "Terms.\n\nSecond paragraph.", "zh-CN": "条款。"}
    assert content.source_url == "https://github.com/example/cloud-agent"
    assert [member.public() for member in content.team] == [
        {
            "name": "Ada Lovelace",
            "website": "https://ada.example.org/",
            "badge": {"en": "Lead", "zh-CN": "负责人"},
            "roles": [
                {"en": "Professor", "zh-CN": "教授"},
                {"en": "Visiting scholar", "zh-CN": "Visiting scholar"},
            ],
        },
        {"name": "Grace Hopper", "website": "", "badge": {}, "roles": []},
    ]


def test_a_changed_file_is_read_again(site_dir: Path) -> None:
    terms = site_dir / "terms.en.txt"
    terms.write_text("First.")
    assert site_content.site_content().terms == {"en": "First."}
    terms.write_text("Second, longer.")
    stat = terms.stat()
    os.utime(terms, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert site_content.site_content().terms == {"en": "Second, longer."}


async def test_site_config_publishes_a_configured_portrait(site_dir: Path) -> None:
    (site_dir / "site.yaml").write_text(
        "members:\n  - name: Ada\n    photo_url: https://example.org/ada.jpg\n"
    )
    published = (await site_config.site_config(Response()))["content"]
    assert published["team"][0]["photoUrl"] == "https://example.org/ada.jpg"


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


def _write_photos(site_dir: Path, *photos: str) -> None:
    members = "".join(f"  - name: M{i}\n    photo_url: {url}\n" for i, url in enumerate(photos))
    (site_dir / "site.yaml").write_text("members:\n" + members)


@pytest.mark.parametrize("media_type", ["image/jpeg", "image/png", "image/webp"])
async def test_an_inline_photo_is_served_as_a_file_browsers_keep(
    site_dir: Path, media_type: str
) -> None:
    """Every page reads the site configuration, so the bytes are never in it."""
    raw = b"\xff\xd8\xff" + bytes(range(256)) * 20
    encoded = base64.b64encode(raw).decode()
    _write_photos(site_dir, f"data:{media_type};base64,{encoded}")

    async with _client(create_app()) as client:
        config = await client.get("/v1/agent/site-config")
        path = config.json()["content"]["team"][0]["photoUrl"]
        photo = await client.get(path)

    assert encoded not in config.text
    assert photo.status_code == 200
    assert photo.content == raw
    assert photo.headers["Content-Type"] == media_type
    assert photo.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    assert photo.headers["X-Content-Type-Options"] == "nosniff"
    assert photo.headers["Content-Security-Policy"] == "default-src 'none'; sandbox"


def test_a_photo_address_changes_with_its_bytes_and_its_type(site_dir: Path) -> None:
    _write_photos(
        site_dir,
        "data:image/jpeg;base64,/9j/2Q==",
        "data:image/jpeg;base64,/9j/2g==",
        "data:image/png;base64,/9j/2Q==",
    )
    team = site_content.site_content().team
    assert len({member.public()["photoUrl"] for member in team}) == 3


async def test_only_a_photo_the_site_shows_now_is_served(site_dir: Path) -> None:
    _write_photos(site_dir, "data:image/jpeg;base64,/9j/2Q==", "https://example.org/ada.jpg")
    team = (await site_config.site_config(Response()))["content"]["team"]
    address = team[0]["photoUrl"]
    unknown = "<img src=x onerror=alert(1)>"

    async with _client(create_app()) as client:
        answers = [
            await client.get(f"{site_content.PHOTO_PATH}{digest}")
            for digest in ("0" * 64, unknown, "example.org", address.rsplit("/", 1)[1][:-1])
        ]
        _write_photos(site_dir, "https://example.org/ada.jpg")
        answers.append(await client.get(address))

    for answer in answers:
        assert answer.status_code == 404
        assert answer.json()["detail"]["error"] == {
            "type": "not_found",
            "message": "No such photo.",
        }
        assert answer.headers["Cache-Control"] == "no-store"
    async with _client(create_mcp_app()) as client:
        assert (await client.get(address)).status_code == 404


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org/a.jpg",
        "javascript:alert(1)",
        "https://user:pass@example.org/a.jpg",
        "data:image/svg+xml;base64,PHN2Zy8+",
        "data:image/jpeg;base64,not-base64!",
        "data:image/jpeg;base64,",
    ],
)
def test_portraits_reject_unsafe_or_malformed_sources(url: str) -> None:
    with pytest.raises(site_content.SiteContentError, match=r"members\[0\].photo_url"):
        site_content.parse_site_yaml(f"members:\n  - name: Ada\n    photo_url: {url}\n")


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("- just a list", "must be a mapping"),
        ("owner: someone", "unknown keys: owner"),
        ("source_url: javascript:alert(1)", "absolute http(s) URL"),
        ("members:\n  - website: https://x.example/", "members[0].name"),
        ("members:\n  - name: A\n    email: a@example.org", "unknown keys: email"),
        ("members:\n  - name: A\n    badge: {fr: Chef}", "unknown locales: fr"),
        ("members:\n  - name: A\n    website: ftp://x.example/", "members[0].website"),
        ("members: [", "not valid YAML"),
        ("affiliation: 2026-02-30", "not valid YAML"),
        ("source_url: https://[lab.example/", "source_url is not a URL"),
        (r'source_url: "https://a.example/\ud800"', "source_url has a character"),
        (r'members: [{name: "A\ud800"}]', "members[0].name has a character"),
    ],
)
def test_invalid_site_yaml_is_refused_with_where(raw: str, message: str) -> None:
    with pytest.raises(site_content.SiteContentError) as refused:
        site_content.parse_site_yaml(raw)
    assert message in str(refused.value)


def test_invalid_site_yaml_hides_the_team_but_keeps_the_terms(
    site_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (site_dir / "terms.en.txt").write_text("Terms.")
    (site_dir / "site.yaml").write_text("owner: someone")

    content = site_content.site_content()

    assert content.terms == {"en": "Terms."}
    assert content.team == ()
    assert "site_content_ignored" in caplog.text


def test_oversized_terms_file_is_ignored(site_dir: Path) -> None:
    (site_dir / "terms.en.txt").write_bytes(b"x" * (256 * 1024 + 1))
    assert site_content.site_content().terms == {}


async def test_site_config_publishes_the_team_and_source(site_dir: Path) -> None:
    (site_dir / "site.yaml").write_text(SITE_YAML)

    published = (await site_config.site_config(Response()))["content"]

    assert published["sourceUrl"] == "https://github.com/example/cloud-agent"
    assert [member["name"] for member in published["team"]] == ["Ada Lovelace", "Grace Hopper"]


def test_terms_files_replace_the_admin_settings(site_dir: Path) -> None:
    (site_dir / "terms.zh-CN.txt").write_text("条款。")
    (site_dir / "terms.en.txt").write_text("Terms.")

    assert auth._terms() == {
        "terms_url": "",
        "terms_by_locale": {"en": "Terms.", "zh-CN": "条款。"},
    }


def test_without_terms_files_the_admin_settings_apply(
    site_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(auth, "terms_url", lambda: "https://lab.example.edu/terms")
    monkeypatch.setattr(auth, "text_setting", lambda key: " Admin text. ")

    assert auth._terms() == {
        "terms_url": "https://lab.example.edu/terms",
        "terms_text": "Admin text.",
    }


def _view(revision: int, encoded: dict[str, object]) -> dict[str, object]:
    return {
        "revision": revision,
        "definitions": [
            {"key": "accounts.terms_url", "description": "URL", "read_only": False},
            {"key": "accounts.terms_text", "description": "Text", "read_only": False},
            {"key": "site.app_name", "description": "Name", "read_only": False},
        ],
        "values": dict(encoded),
    }


def test_admin_shows_file_terms_read_only(site_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(admin_settings.settings, "settings_response", _view)
    (site_dir / "terms.en.txt").write_text("File terms.")

    view = admin_settings._settings_view(
        3, {"accounts.terms_url": "https://old.example/", "accounts.terms_text": "Old."}
    )

    read_only = {d["key"]: d["read_only"] for d in view["definitions"]}
    assert read_only == {
        "accounts.terms_url": True,
        "accounts.terms_text": True,
        "site.app_name": False,
    }
    assert view["values"] == {"accounts.terms_url": "", "accounts.terms_text": "File terms."}
    with pytest.raises(HTTPException) as refused:
        admin_settings._refuse_managed({"accounts.terms_text": "Edited."})
    assert refused.value.status_code == 409
    admin_settings._refuse_managed({"site.app_name": "Renamed"})


def test_admin_terms_stay_editable_without_files(
    site_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(admin_settings.settings, "settings_response", _view)

    view = admin_settings._settings_view(3, {"accounts.terms_text": "Admin."})

    assert not any(d["read_only"] for d in view["definitions"])
    assert view["values"] == {"accounts.terms_text": "Admin."}
    admin_settings._refuse_managed({"accounts.terms_text": "Edited."})


CONFIRMATIONS = """\
- id: age
  label: {en: I am an adult., zh-CN: 我已成年。}
- id: research
  label: I take part.
"""


def test_sign_up_needs_every_statement_the_deployment_asks_for(site_dir: Path) -> None:
    auth.require_confirmations([])
    (site_dir / "confirmations.yaml").write_text(CONFIRMATIONS)

    assert [(item.id, item.label) for item in site_content.site_content().confirmations] == [
        ("age", {"en": "I am an adult.", "zh-CN": "我已成年。"}),
        ("research", {"en": "I take part.", "zh-CN": "I take part."}),
    ]
    auth.require_confirmations(["research", "age"])
    for accepted in ([], ["age"], ["age", "other"]):
        with pytest.raises(HTTPException) as refused:
            auth.require_confirmations(accepted)
        assert refused.value.status_code == 400
        assert refused.value.detail["error"]["type"] == "confirmations_required"


def test_a_statement_may_be_longer_than_a_team_label() -> None:
    (item,) = site_content.parse_confirmations(f"- {{id: age, label: {'x' * 1000}}}")
    assert len(item.label["en"]) == 1000


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("age: yes", "must be a list"),
        ("- id: age", "must have an id and a label"),
        ("- {id: age, label: A, title: B}", "nothing else"),
        ("- {id: Age 1, label: A}", "confirmations[0].id"),
        ("- {id: age, label: A}\n- {id: age, label: B}", "repeats age"),
        ("- {id: age, label: {fr: Oui}}", "unknown locales: fr"),
        (f"- {{id: age, label: {'x' * 1001}}}", "longer than 1000 characters"),
        ("- {id: age, label: ''}", "confirmations[0].label"),
        ("- [", "not valid YAML"),
        ("- {id: age, label: 2026-02-30}", "not valid YAML"),
        (r'- {id: age, label: "\ud800"}', "confirmations[0].label has a character"),
    ],
)
def test_invalid_confirmations_are_refused_with_where(raw: str, message: str) -> None:
    with pytest.raises(site_content.SiteContentError) as refused:
        site_content.parse_confirmations(raw)
    assert message in str(refused.value)
