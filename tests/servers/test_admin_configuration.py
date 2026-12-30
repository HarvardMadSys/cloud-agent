"""The save of the configuration over HTTP: what it takes, and its three answers."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.support.services import use_services
from tests.support.storage import partial_storage

from cloud_agent import settings
from cloud_agent.api import admin_configuration
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.deployment import site_content
from cloud_agent.domain.audit import PEOPLE
from cloud_agent.domain.audited_changes import RecordedChange, recorded_value
from cloud_agent.domain.compute_values import CloudLabAutoscalingPolicy
from cloud_agent.domain.configuration import (
    ConfigurationChanged,
    CurrentDocument,
    Edit,
    RecordedSave,
    RelatedChange,
    SavedDocument,
    ServerReport,
    SettingConflict,
    SettingsRefused,
)
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent.schemas.configuration import ConfigurationChangedAnswer, SettingsRefusedAnswer
from cloud_agent.source_control.source_control_runtime import GitHubAppProvider
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.types import PrivateKeyTypes
    from pydantic import BaseModel

URL = "/admin/agent/configuration"
ADMIN = {"Authorization": "Bearer configuration-admin-token"}
#: What names a document there are several of.
_NAMELESS = {"host": None, "allocation_id": None}


class _Repository:
    """Saves everything that is not refused, one revision further."""

    def __init__(self) -> None:
        self.saves: list[dict[str, Any]] = []
        self.raises: Exception | None = None
        self.current: tuple[list[CurrentDocument], list[ServerReport]] = ([], [])
        self.recorded: list[RecordedSave] = []
        self.changes: list[RecordedChange] = []
        self.asked: dict[str, Any] = {}

    async def read(self):
        return self.current

    async def history(self, **asked) -> tuple[CurrentDocument | None, list[RecordedSave]]:
        self.asked = asked
        current = asked["place"] and CurrentDocument(asked["place"][0], 9, {})
        return current, self.recorded[: asked["limit"]]

    async def save(self, edits, *, refused=(), **who) -> list[SavedDocument]:
        self.saves.append({"edits": edits, **who})
        if self.raises:
            raise self.raises
        if refused:
            raise SettingsRefused(refused)
        return [
            SavedDocument(
                edit.document,
                edit.target,
                edit.reviewed_revision + 1,
                edit.changes,
                self.changes,
            )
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


def _lease(**names: str) -> dict[str, Any]:
    changes = {"reason": "A long evaluation"}
    return {"document": "lease", **names, "reviewed_revision": 1, "changes": changes}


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


@pytest.mark.parametrize("provider", ["cloudlab", "chameleon"])
def test_every_published_setting_is_saved_in_its_document(client, repository, provider) -> None:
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
    # Auto-scaling has values for the provider it uses.
    of_another = {"cloudlab": "chameleon.", "chameleon": "cloudlab."}[provider]
    defaults["autoscaling"] = {
        key: value for key, value in defaults["autoscaling"].items() if of_another not in key
    } | {"provider_id": provider}
    policy = CloudLabAutoscalingPolicy().model_dump(mode="json")
    commands = SimpleNamespace(
        cloudlab_autoscaling=AsyncMock(return_value={"policy": {**policy, "revision": 1}}),
        repository=SimpleNamespace(compute_defaults_revision=AsyncMock(return_value=1)),
        registry=build_registry(resolver=SimpleNamespace(), transport=SimpleNamespace()),
    )
    use_services(client.app, compute_commands=commands)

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


def test_the_page_of_a_server_has_its_turns_at_once_and_its_lease(client) -> None:
    answer = client.get(URL).json()
    [turns] = answer["server"]
    [slots] = turns["settings"]
    assert slots == {
        "document": "server",
        "key": "slots",
        "label": "Turns at once",
        "kind": "integer",
        "unset": "The number from its installation",
        "minimum": 2,
        "maximum": 128,
        "applies_to": "New turns",
        "consequence": {"text": "Turns above the new limit finish first.", "when": "lowered"},
        "comma_separated": False,
        "ordered": False,
        "multiline": False,
        "secret": False,
    }
    lease = {one["key"]: one for group in answer["lease"] for one in group["settings"]}
    assert {
        one["value"]: bool(one["consequence"]) for one in lease["management_mode"]["choices"]
    } == {
        "observe": True,
        "manage": True,
    }
    assert "consequence" not in lease["management_mode"]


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
                {**_NAMELESS, "document": "application", "revision": 5, "changes": []},
                {
                    **_NAMELESS,
                    "document": "server",
                    "host": "cedar",
                    "revision": 3_000_002,
                    "changes": [],
                },
            ]
        },
    )
    assert answer.headers["cache-control"] == "no-store"
    [save] = repository.saves
    assert (save["actor_id"], save["note"]) == ("admin-token", "Course week")
    # The saving process does not wait for its next look at the row.
    assert settings.text_setting("site.app_name") == "Example"


def test_a_save_answers_what_it_changed_with_the_values_from_before(client, repository) -> None:
    """What the page needs to take it back, and to say beforehand what it cannot."""
    text = "x" * 4100
    repository.changes = [
        RecordedChange("slots", True, None, 8, secret=False),
        RecordedChange("serper_api_key", True, False, True, secret=True),
        RecordedChange("accounts.terms_text", True, recorded_value(text), "", secret=False),
    ]
    answer = client.put(URL, json={"documents": [_application({"site.app_name": "Example"})]})
    assert answer.status_code == 200, answer.text
    [saved] = answer.json()["documents"]
    slots, secret, terms = saved["changes"]
    assert (slots["key"], slots["previous"], slots["value"]) == ("slots", None, 8)
    assert (secret["secret"], secret["previous"]) == (True, False)
    assert terms["final"] == "Only the start of this text was recorded."
    assert terms["previous_cut"] == {"start": "x" * 4096, "length": 4100}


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


@pytest.mark.parametrize("place", [{"document": "servers"}, {"document": "server", "host": "a"}])
@pytest.mark.parametrize(
    "changes", [{"agent_timeout_s": 59}, {"no_such_setting": 1}, {"terminal_max_sessions": True}]
)
def test_a_setting_of_the_servers_outside_its_bounds_is_refused(client, place, changes) -> None:
    servers = {**place, "reviewed_revision": 0, "changes": changes}
    answer = client.put(URL, json={"documents": [servers]})
    assert answer.status_code == 422
    refused = answer.json()["detail"]["error"]["settings"]
    assert [(one["document"], one["key"]) for one in refused] == [(place["document"], *changes)]


def test_a_conflict_says_the_value_who_and_when(client, repository) -> None:
    at = datetime(2026, 12, 20, 16, 11, tzinfo=UTC)
    repository.raises = ConfigurationChanged(
        [
            SettingConflict("server", "cedar", "slots", None, 7, "Ben Holt", at),
            SettingConflict("application", None, "serper_api_key", True, 12),
            SettingConflict(
                "application",
                None,
                "accounts.smtp_password",
                False,
                12,
                destinations=[
                    RelatedChange(
                        "application",
                        "accounts.smtp_host",
                        "other.example.org",
                        "Ben Holt",
                        at,
                        "smtp.example.org",
                    )
                ],
            ),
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
                "revision": 7,
                "by": "Ben Holt",
                "at": "2026-12-20T16:11:00Z",
            },
            {"document": "application", "key": "serper_api_key", "value": True, "revision": 12},
            {
                "document": "application",
                "key": "accounts.smtp_password",
                "value": False,
                "revision": 12,
                "destinations": [
                    {
                        "document": "application",
                        "key": "accounts.smtp_host",
                        "value": "other.example.org",
                        "by": "Ben Holt",
                        "at": "2026-12-20T16:11:00Z",
                        "previous": "smtp.example.org",
                    }
                ],
            },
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
        {"documents": [_lease()]},
        {"documents": [_lease(host="cedar")]},
        {"documents": [_lease(host="cedar", allocation_id="a1")]},
        {"documents": [{**_server("cedar"), "allocation_id": "a1"}]},
        {"documents": [_lease(allocation_id="a1"), _lease(allocation_id="a1")]},
        {"documents": [{**_application({"slots": 3}), "document": "nothing"}]},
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


def _read(client) -> dict[str, Any]:
    answer = client.get(URL)
    assert answer.status_code == 200, answer.text
    return answer.json()["documents"]


def test_each_setting_says_its_value_and_a_secret_whether_it_is_set(client, repository) -> None:
    values = settings.encode_changes({"serper_api_key": "secret-value", "max_attempts": 7})
    repository.current = (
        [CurrentDocument("application", 41, values, {"max_attempts": "Not now."})],
        [],
    )

    answer = client.get(URL)

    application = answer.json()["documents"]["application"]
    assert application["revision"] == 41
    assert application["settings"]["max_attempts"] == {"value": 7, "read_only": "Not now."}
    assert application["settings"]["serper_api_key"] == {"configured": True}
    assert application["settings"]["accounts.smtp_password"] == {"configured": False}
    default = settings.SETTINGS_BY_KEY["accounts.signup_per_hour"].default
    assert application["settings"]["accounts.signup_per_hour"] == {"value": default}
    assert "secret-value" not in answer.text
    assert values["serper_api_key"]["ciphertext"] not in answer.text


def _state(client, document: str, key: str) -> dict[str, Any]:
    return _read(client)[document]["settings"][key]


def _pem(key: PrivateKeyTypes) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


@pytest.fixture(scope="module")
def private_pem() -> str:
    return _pem(rsa.generate_private_key(public_exponent=65537, key_size=2048))


def test_a_mounted_key_says_where_it_is(
    client, repository, monkeypatch, tmp_path, private_pem
) -> None:
    """The control plane uses it while none is saved, so the setting is not one without a value."""
    file = tmp_path / "github-app.pem"
    file.write_text(private_pem)
    assert _loads(file)
    monkeypatch.setenv("AGENT_GITHUB_APP_PRIVATE_KEY_PATH", str(file))
    given = {
        "value": "From a file",
        "source": "Set by this deployment's key file. Change it there, or save another one here.",
    }
    key = ("application", "github_app_private_key")
    repository.current = ([CurrentDocument("application", 4, {})], [])
    assert _state(client, *key) == {"configured": False, "deployment": given}
    # It is what is left when the saved one is removed.
    encoded = settings.encode_changes({"github_app_private_key": "saved"})
    repository.current = ([CurrentDocument("application", 4, encoded)], [])
    assert _state(client, *key) == {"configured": True, "deployment": given}
    answer = client.get(URL).text
    assert str(file) not in answer
    assert private_pem.splitlines()[1] not in answer


def _loads(file) -> bool:
    """Whether the control plane itself signs with the key in ``file``."""
    env = {"AGENT_GITHUB_APP_ID": "7", "AGENT_GITHUB_APP_PRIVATE_KEY_PATH": str(file)}
    return GitHubAppProvider(env).load_status == "ready"


@pytest.mark.parametrize(
    "held",
    [
        pytest.param(None, id="no file"),
        pytest.param("folder", id="a folder"),
        pytest.param(b"", id="empty"),
        pytest.param(b"\n", id="blank"),
        pytest.param(b"this is not a key", id="a text"),
        pytest.param(b"-----BEGIN PRIVATE KEY-----\nMIIC\n-----END PRIVATE KEY-----", id="cut"),
        pytest.param(b"\xff\xfe", id="no text"),
        pytest.param(_pem(ec.generate_private_key(ec.SECP256R1())).encode(), id="not RSA"),
    ],
)
def test_a_file_without_a_usable_key_is_none(
    client, repository, monkeypatch, tmp_path, held
) -> None:
    """The setting has a key where the control plane can load it, and nowhere else."""
    file = tmp_path / "github-app.pem"
    if held == "folder":
        file.mkdir()
    elif held is not None:
        file.write_bytes(held)
    assert not _loads(file)
    monkeypatch.setenv("AGENT_GITHUB_APP_PRIVATE_KEY_PATH", str(file))
    encoded = settings.encode_changes({"github_app_id": "7"})
    repository.current = ([CurrentDocument("application", 4, encoded)], [])
    assert _state(client, "application", "github_app_private_key") == {"configured": False}
    assert "github_app_private_key" in _missing_for_github(client)


def test_a_file_is_checked_again_once_it_has_changed(
    client, repository, monkeypatch, tmp_path, private_pem
) -> None:
    file = tmp_path / "github-app.pem"
    monkeypatch.setenv("AGENT_GITHUB_APP_PRIVATE_KEY_PATH", str(file))
    encoded = settings.encode_changes({"github_app_id": "7"})
    repository.current = ([CurrentDocument("application", 4, encoded)], [])
    # A key pasted into one line has its newlines escaped.
    for held, has_key in [("", False), (private_pem.replace("\n", "\\n"), True), ("no key", False)]:
        file.write_text(held)
        assert _loads(file) is has_key
        assert ("github_app_private_key" not in _missing_for_github(client)) is has_key


def _missing_for_github(client) -> list[str]:
    groups = client.get(URL).json()["setup"]["groups"]
    [github] = [one for one in groups if one["key"] == "github"]
    return [one["key"] for one in github["missing"]]


def test_the_address_that_the_deployment_names_is_told(client, repository, monkeypatch) -> None:
    key = "server_setup.control.address"
    repository.current = ([CurrentDocument("compute", 4, {})], [])
    assert _state(client, "compute", key) == {"value": ""}
    monkeypatch.setenv("AGENT_CONTROL_PLANE_SSH_HOST", " service-node.example.org ")
    given = {
        "value": "service-node.example.org",
        "source": "Set by this deployment's environment. Change it there, or save another one here.",
    }
    assert _state(client, "compute", key) == {"value": "", "deployment": given}


def test_the_terms_of_the_site_files_are_what_applies(client, repository, monkeypatch) -> None:
    repository.current = ([CurrentDocument("application", 1, {}, {})], [])
    monkeypatch.setattr(
        site_content, "site_content", lambda: SimpleNamespace(terms={"en": "Our terms"})
    )
    shown = _read(client)["application"]["settings"]
    reason = "Set by this deployment's site files. Change it there."
    assert shown["accounts.terms_text"] == {"value": "Our terms", "read_only": reason}
    assert shown["accounts.terms_url"] == {"value": "", "read_only": reason}


def test_a_value_says_which_servers_use_it(client, repository) -> None:
    memory = "sandbox_memory_mib"
    repository.current = (
        [
            CurrentDocument("servers", 3, {memory: 8192, "active_host": "birch"}, {}),
            CurrentDocument(
                "sandbox-archive", 5, {"aws_secret_access_key": {"ciphertext": "x"}}, {}
            ),
        ],
        [
            ServerReport("birch", {}, {memory: 8192}, 5),
            ServerReport("cedar", {memory: 1024}, {memory: 1024}, 5),
            ServerReport("elm", {}, {memory: 4096}, 4),
            ServerReport("fir", {}, None, None),
        ],
    )
    documents = _read(client)
    servers = documents["servers"]["settings"]
    assert servers[memory] == {
        "value": 8192,
        "servers": {"using": 1, "online": 4, "not_yet": ["elm", "fir"], "own": {"cedar": 1024}},
    }
    assert servers["active_host"] == {"value": "birch"}
    archive = documents["sandbox-archive"]
    assert archive["servers"] == {
        "using": 2,
        "online": 4,
        "not_yet": ["elm", "fir"],
        "own": {},
    }
    assert archive["settings"]["aws_secret_access_key"] == {"configured": True}
    assert archive["settings"]["checkpoints_enabled"] == {"value": True}


def test_a_value_that_cannot_be_used_says_why_beside_the_others(client, repository) -> None:
    broken = {"serper_api_key": {"ciphertext": "broken"}, "max_attempts": -1, "log_level": "DEBUG"}
    memory = "sandbox_memory_mib"
    repository.current = (
        [
            CurrentDocument("application", 1, broken),
            CurrentDocument("servers", 3, {memory: 1}, problems={memory: "Too low."}),
        ],
        [ServerReport("birch", {}, {memory: HOST_SETTINGS_BY_KEY[memory].default}, None)],
    )
    documents = _read(client)
    shown = documents["application"]["settings"]
    assert shown["serper_api_key"] == {
        "configured": True,
        "problem": "Stored secret for Serper API key (serper_api_key) could not be decrypted",
    }
    assert shown["max_attempts"]["value"] == settings.SETTINGS_BY_KEY["max_attempts"].default
    assert shown["max_attempts"]["problem"].endswith("using the default instead")
    assert shown["log_level"] == {"value": "DEBUG"}
    # What servers use, which is not what is saved.
    assert documents["servers"]["settings"][memory] == {
        "value": HOST_SETTINGS_BY_KEY[memory].default,
        "problem": "Too low.",
        "servers": {"using": 1, "online": 1, "not_yet": [], "own": {}},
    }


def _setup(client) -> dict[str, Any]:
    answer = client.get(URL)
    assert answer.status_code == 200, answer.text
    return answer.json()["setup"]


def test_the_setup_is_what_the_older_route_says(client, repository) -> None:
    """Pages read it from either while both routes are served."""
    stored = settings.encode_changes({"github_app_client_secret": "hidden-client-secret"})
    repository.current = ([CurrentDocument("application", 1, stored)], [])
    setup = _setup(client)
    assert setup == settings.settings_response(1, stored)["setup"]
    assert setup["required"] is True
    [github] = [group for group in setup["groups"] if group["key"] == "github"]
    assert (github["required"], github["needs_setup"]) == (False, True)
    assert {"key": "github_app_id", "label": "App ID"} in github["missing"]
    assert "hidden-client-secret" not in client.get(URL).text


def test_a_secret_that_cannot_be_decrypted_is_missing_in_the_setup(client, repository) -> None:
    """Beside the setting it still counts as set, with the problem."""
    stored = settings.encode_changes({"github_app_id": "12345"})
    broken = {"github_app_client_secret": {"ciphertext": "broken"}}
    repository.current = ([CurrentDocument("application", 1, stored | broken)], [])
    [github] = [group for group in _setup(client)["groups"] if group["key"] == "github"]
    missing = {one["key"] for one in github["missing"]}
    assert "github_app_client_secret" in missing
    assert "github_app_id" not in missing
    shown = _read(client)["application"]["settings"]["github_app_client_secret"]
    assert shown["configured"] is True


def test_the_setup_names_a_missing_root_key(client, repository, monkeypatch) -> None:
    monkeypatch.delenv("AGENT_SETTINGS_ENCRYPTION_KEY")
    repository.current = ([CurrentDocument("application", 1, {})], [])
    assert _setup(client)["bootstrap_missing"] == [
        {"key": "AGENT_SETTINGS_ENCRYPTION_KEY", "label": "Settings encryption root key"}
    ]


def test_a_secret_of_the_archive_needs_the_encryption_key_too(client, repository, monkeypatch):
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "short")
    changes = {"aws_access_key_id": "AKIAIOSFODNN7EXAMPLE", "aws_secret_access_key": "x" * 40}
    archive = {"document": "sandbox-archive", "reviewed_revision": 0, "changes": changes}
    answer = client.put(URL, json={"documents": [archive]})
    assert answer.status_code == 503, answer.text
    assert answer.json()["detail"]["error"]["type"] == "unavailable"
    assert repository.saves == []


def _recorded(number: int, *changes: RecordedChange) -> RecordedSave:
    at = datetime(2026, 12, 20, tzinfo=UTC)
    actor = {"actor_id": "admin:ben", "actor_type": "admin", "actor_label": "ben"}
    return RecordedSave(number, "application", None, None, number, actor, at, "Why", changes)


def test_the_history_says_what_cannot_be_undone(client, repository) -> None:
    long = "x" * 4096 + "… (5,000 characters, SHA-256 0123456789abcdef)"
    repository.recorded = [
        _recorded(
            9,
            RecordedChange("max_attempts", True, 3, 7, secret=False),
            RecordedChange("serper_api_key", True, True, False, secret=True),
            RecordedChange("accounts.terms_text", True, long, "", secret=False),
            RecordedChange("gone", True, 1, 2, secret=False),
            RecordedChange("site.app_name", False, None, "New", secret=False),
        ),
        _recorded(8),
    ]
    answer = client.get(f"{URL}/history", params={"document": "application", "limit": 1})
    assert answer.status_code == 200, answer.text
    assert repository.asked == {
        "place": ("application", None),
        "key": None,
        "actor_types": PEOPLE,
        "before_id": None,
        "limit": 2,
    }
    assert answer.json()["next_before"] == 9
    changes = answer.json()["changes"]
    assert {(one["id"], one["revision"], one["note"]) for one in changes} == {(9, 9, "Why")}
    assert {one["by"]["actor_label"] for one in changes} == {"ben"}
    assert [(one["key"], one["previous"], one["final"]) for one in changes] == [
        ("max_attempts", 3, None),
        ("serper_api_key", True, "A secret is not recorded. Enter it again."),
        ("accounts.terms_text", long, "Only the start of this text was recorded."),
        ("gone", 1, "This release has no such setting."),
        ("site.app_name", None, "The value before was not recorded."),
    ]


@pytest.mark.parametrize(
    "query",
    [
        {"document": "server"},
        {"document": "server", "allocation_id": "a1"},
        {"document": "lease"},
        {"document": "lease", "host": "cedar"},
        {"document": "servers", "host": "cedar"},
        {"allocation_id": "a1"},
        {"host": "cedar"},
        {"key": "slots"},
        {"document": "other"},
        {"limit": 0},
        {"before": 0},
    ],
)
def test_a_history_of_nothing_is_refused(client, query) -> None:
    assert client.get(f"{URL}/history", params=query).status_code == 422
