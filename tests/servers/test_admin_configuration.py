"""The save of the configuration over HTTP: what it takes, and its three answers."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.support.services import use_services
from tests.support.storage import partial_storage

from cloud_agent import settings
from cloud_agent.api import admin_configuration
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.deployment import site_content
from cloud_agent.domain.configuration import (
    ConfigurationChanged,
    Edit,
    SavedDocument,
    SettingConflict,
    SettingsRefused,
)
from cloud_agent.schemas.configuration import ConfigurationChangedAnswer, SettingsRefusedAnswer

if TYPE_CHECKING:
    from pydantic import BaseModel

URL = "/admin/agent/configuration"
ADMIN = {"Authorization": "Bearer configuration-admin-token"}


class _Repository:
    """Saves everything that is not refused, one revision further."""

    def __init__(self) -> None:
        self.saves: list[dict[str, Any]] = []
        self.raises: Exception | None = None

    async def save(self, edits, *, refused=(), **who) -> list[SavedDocument]:
        self.saves.append({"edits": edits, **who})
        if self.raises:
            raise self.raises
        if refused:
            raise SettingsRefused(refused)
        return [
            SavedDocument(edit.document, edit.host, edit.reviewed_revision + 1, edit.changes)
            for edit in edits
        ]


@pytest.fixture(name="repository")
def _repository(monkeypatch) -> _Repository:
    monkeypatch.setenv("ADMIN_TOKEN", "configuration-admin-token")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "configuration-root-key-for-tests-0001")
    settings.reset_settings()
    yield _Repository()
    settings.reset_settings()


@pytest.fixture(name="client")
def _client(repository) -> TestClient:
    app = FastAPI()
    app.include_router(admin_configuration.router)
    install_domain_errors(app)
    use_services(app, storage=partial_storage(configuration=repository))
    return TestClient(app, headers=ADMIN)


def _application(changes: dict[str, Any], reviewed: Any = 4) -> dict[str, Any]:
    return {"document": "application", "reviewed_revision": reviewed, "changes": changes}


def _is_published(answer, model: type[BaseModel]) -> None:
    """The body has the fields that the API publishes for it, and no other."""
    body = answer.json()
    assert model.model_validate(body).model_dump(mode="json", exclude_unset=True) == body


def _server(host: str) -> dict[str, Any]:
    changes = {"slots": 8}
    return {"document": "server", "host": host, "reviewed_revision": 4, "changes": changes}


def test_a_save_takes_several_servers(client, repository) -> None:
    answer = client.put(URL, json={"documents": [_server("cedar"), _server("birch")]})
    assert answer.status_code == 200, answer.text
    assert [one["host"] for one in answer.json()["documents"]] == ["cedar", "birch"]


def test_a_setting_says_the_revision_it_was_reviewed_at(client, repository) -> None:
    changes = _application({"site.app_name": "Example", "max_attempts": 3})
    answer = client.put(URL, json={"documents": [{**changes, "reviewed": {"max_attempts": 6}}]})
    assert answer.status_code == 200, answer.text
    [edit] = repository.saves[0]["edits"]
    assert (edit.reviewed_revision, edit.reviewed) == (4, {"max_attempts": 6})


def test_every_published_setting_is_saved_in_its_document(client, repository) -> None:
    """One that only the older route of the application settings takes would be refused here."""
    pages = client.get(URL).json()["pages"]
    defaults: dict[str, dict[str, Any]] = {}
    for one in (
        setting for page in pages for group in page["groups"] for setting in group["settings"]
    ):
        defaults.setdefault(one["document"], {})[one["key"]] = one.get("default")
    limits = {"accounts.provider_signup_per_hour": 5, "accounts.provider_signup_per_day": 20}
    assert limits.keys() < defaults["application"].keys()
    defaults["application"] |= limits

    answer = client.put(
        URL,
        json={
            "documents": [
                {"document": document, "reviewed_revision": 1, "changes": changes}
                for document, changes in defaults.items()
            ]
        },
    )

    assert answer.status_code == 200, answer.text
    [application] = [one for one in repository.saves[0]["edits"] if one.document == "application"]
    assert application.changes.items() >= limits.items()


def test_a_save_answers_each_document_with_its_revision(client, repository) -> None:
    answer = client.put(
        URL,
        json={
            "note": "  Course week  ",
            "documents": [
                _application({"site.app_name": "Example"}),
                {
                    "document": "server",
                    "host": "cedar",
                    "reviewed_revision": 3_000_001,
                    "changes": {"slots": 8, "agent_timeout_s": None},
                },
            ],
        },
    )
    assert (answer.status_code, answer.json()) == (
        200,
        {
            "documents": [
                {"document": "application", "revision": 5},
                {"document": "server", "host": "cedar", "revision": 3_000_002},
            ]
        },
    )
    assert answer.headers["cache-control"] == "no-store"
    [save] = repository.saves
    assert (save["actor_id"], save["note"]) == ("admin-token", "Course week")
    # The saving process does not wait for its next look at the row.
    assert settings.text_setting("site.app_name") == "Example"


def test_every_refused_setting_is_named_with_its_message(client, monkeypatch) -> None:
    monkeypatch.setattr(site_content, "site_content", lambda: SimpleNamespace(terms={"en": "x"}))
    secret = "a-value-that-is-never-echoed"
    answer = client.put(
        URL,
        json={
            "documents": [
                _application(
                    {
                        "max_attempts": secret,
                        "accounts.terms_url": "https://example.org/terms",
                        "alert_webhook_url": "https://127.0.0.1/hook",
                        "unknown": 1,
                    }
                ),
                {
                    "document": "server",
                    "host": "cedar",
                    "reviewed_revision": 0,
                    "changes": {"slots": 1},
                },
            ]
        },
    )
    assert answer.status_code == 422
    _is_published(answer, SettingsRefusedAnswer)
    error = answer.json()["detail"]["error"]
    assert (error["type"], error["message"]) == ("settings_refused", "5 settings need a change.")
    named = {(one["document"], one.get("host"), one["key"]) for one in error["settings"]}
    assert named == {
        ("application", None, "max_attempts"),
        ("application", None, "accounts.terms_url"),
        ("application", None, "alert_webhook_url"),
        ("application", None, "unknown"),
        ("server", "cedar", "slots"),
    }
    assert all(one["message"] for one in error["settings"])
    assert secret not in answer.text


def test_a_conflict_says_the_value_who_and_when(client, repository) -> None:
    at = datetime(2026, 12, 20, 16, 11, tzinfo=UTC)
    repository.raises = ConfigurationChanged(
        [
            SettingConflict("server", "cedar", "slots", None, "Ben Holt", at),
            SettingConflict("application", None, "serper_api_key", True),
        ]
    )
    answer = client.put(URL, json={"documents": [_application({"serper_api_key": "mine"})]})
    assert answer.status_code == 409
    _is_published(answer, ConfigurationChangedAnswer)
    assert answer.json()["detail"]["error"] == {
        "type": "configuration_changed",
        "message": "Someone changed a setting you reviewed.",
        "settings": [
            {
                "document": "server",
                "host": "cedar",
                "key": "slots",
                "value": None,
                "by": "Ben Holt",
                "at": "2026-12-20T16:11:00Z",
            },
            {"document": "application", "key": "serper_api_key", "value": True},
        ],
    }


def test_a_secret_needs_the_encryption_key(client, repository, monkeypatch) -> None:
    monkeypatch.delenv("AGENT_SETTINGS_ENCRYPTION_KEY")
    answer = client.put(URL, json={"documents": [_application({"serper_api_key": "mine"})]})
    assert answer.status_code == 503
    assert answer.json()["detail"]["error"]["message"].startswith(
        "Settings secrets cannot be read or stored"
    )
    assert repository.saves == []


def test_an_edit_is_logged_without_its_values() -> None:
    edit = Edit("application", {"serper_api_key": "mine"}, reviewed_revision=4)
    assert "application" in repr(edit) and "mine" not in repr(edit)


def test_what_was_saved_and_cannot_be_loaded_is_said_so(client, repository, monkeypatch) -> None:
    def refuse(revision: int, encoded: Any) -> None:
        raise settings.SettingsEncryptionError("unreadable")

    monkeypatch.setattr(settings, "apply_settings", refuse)
    answer = client.put(URL, json={"documents": [_application({"max_attempts": 3})]})
    assert answer.status_code == 503
    error = answer.json()["detail"]["error"]
    assert (error["type"], error["message"]) == (
        "settings_saved_not_loaded",
        "The changes are saved, but settings secrets cannot be loaded. "
        "Check the server encryption key.",
    )
    assert len(repository.saves) == 1


@pytest.mark.parametrize("text", ["Example \ud83d", "Example\x00"])
def test_a_character_that_cannot_be_saved_is_refused_in_plain_words(client, text) -> None:
    changes = {"site.app_name": text, "accounts.terms_url": f"https://example.org/{text}"}
    # The client's own encoder refuses half of a surrogate pair.
    answer = client.put(
        URL,
        content=json.dumps({"documents": [_application(changes)]}),
        headers={"Content-Type": "application/json"},
    )
    assert answer.status_code == 422, answer.text
    refused = answer.json()["detail"]["error"]["settings"]
    assert {one["key"]: one["message"].partition(": ")[2] for one in refused} == dict.fromkeys(
        changes, "it has a character that cannot be saved; enter it again"
    )


@pytest.mark.parametrize(
    "body",
    [
        {"documents": []},
        {"documents": [_application({})]},
        {"documents": [_application({"max_attempts": 3}, reviewed=None)]},
        {"documents": [_application({"max_attempts": 3}, reviewed=-1)]},
        {"documents": [_application({"max_attempts": 3}, reviewed=2**63)]},
        {"documents": [_application({"max_attempts": 3})] * 2},
        {"documents": [{**_application({"max_attempts": 3}), "host": "cedar"}]},
        {"documents": [{**_application({"slots": 3}), "document": "server"}]},
        {"documents": [{**_application({"slots": 3}), "document": "compute"}]},
        {"documents": [_application({"max_attempts\x00": 3})]},
        {"documents": [_application({"max_attempts": {"value": 3}})]},
        {"documents": [_application({"max_attempts": 3})], "note": "x" * 301},
        {"documents": [_application({"max_attempts": 3})], "note": "x\x00"},
        {"documents": [_application({"max_attempts": 3})], "force": True},
        {"documents": [_application({"max_attempts": 3}), _application({"max_attempts": 4})]},
        {"documents": [_server("cedar"), _server("cedar")]},
        # A revision of a setting that the save does not change, and of none.
        {"documents": [{**_application({"max_attempts": 3}), "reviewed": {"unknown": 3}}]},
        {"documents": [{**_application({"max_attempts": 3}), "reviewed": {"max_attempts": -1}}]},
        {"documents": [{**_application({"max_attempts": 3}), "reviewed": {"max_attempts": "3"}}]},
    ],
)
def test_what_is_no_save_reaches_no_store(client, repository, body) -> None:
    assert client.put(URL, json=body).status_code == 422
    assert repository.saves == []


def test_only_an_administrator_saves(client, repository) -> None:
    answer = client.put(
        URL,
        headers={"Authorization": "Bearer someone-else"},
        json={"documents": [_application({"max_attempts": 3})]},
    )
    assert answer.status_code == 401
    assert repository.saves == []
