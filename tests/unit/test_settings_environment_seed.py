"""A new database imports the environment once; the saved row decides afterwards.

The live-stream ceiling and the API documentation switch are settings like any
other: once a row exists, neither reads its environment variable again.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from cloud_agent import settings
from cloud_agent.api._stream_slots import DEFAULT_MAX_STREAMS_PER_USER, max_streams_per_user
from cloud_agent.app import create_app


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch):
    settings.reset_settings()
    for definition in settings.SETTINGS:
        if definition.env:
            monkeypatch.delenv(definition.env, raising=False)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "test-settings-session-key-32-bytes-long")
    yield
    settings.reset_settings()


def test_a_new_database_refuses_an_invalid_value(monkeypatch) -> None:
    monkeypatch.setenv("WEB_SEARCH_PROVIDER", "not-a-provider")
    with pytest.raises(ValueError, match="Web search provider"):
        settings.initial_settings()


@pytest.mark.parametrize(("raw", "expected"), [("40", 40), ("", 24)])
def test_the_stream_ceiling_imports_its_environment_value(monkeypatch, raw, expected):
    monkeypatch.setenv("AGENT_MAX_STREAMS_PER_USER", raw)
    row = settings.initial_settings()
    settings.apply_settings(1, row)
    assert max_streams_per_user() == expected


@pytest.mark.parametrize("raw", ["0", "-3", "many"])
def test_a_new_database_refuses_an_unusable_stream_ceiling(monkeypatch, raw) -> None:
    monkeypatch.setenv("AGENT_MAX_STREAMS_PER_USER", raw)
    with pytest.raises(ValueError, match="Live streams per account"):
        settings.initial_settings()


def test_the_stream_ceiling_follows_the_saved_value_not_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_MAX_STREAMS_PER_USER", "40")
    row = settings.initial_settings()
    settings.apply_settings(1, row)
    assert max_streams_per_user() == 40
    row.update(settings.encode_changes({"streams.max_per_user": 10}))
    settings.apply_settings(2, row)
    monkeypatch.setenv("AGENT_MAX_STREAMS_PER_USER", "77")
    assert max_streams_per_user() == 10
    settings.reset_settings()
    monkeypatch.setenv("AGENT_MAX_STREAMS_PER_USER", "nonsense")
    # Before a snapshot, an unusable environment value is the default.
    assert max_streams_per_user() == DEFAULT_MAX_STREAMS_PER_USER


def test_api_docs_follow_the_saved_setting_without_rebuilding_the_app(monkeypatch) -> None:
    row = settings.initial_settings()
    settings.apply_settings(1, row)
    client = TestClient(create_app())
    for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
        assert client.get(path).status_code == 404
    row.update(settings.encode_changes({"api_docs": True}))
    settings.apply_settings(2, row)
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200
    assert "/healthz" in client.get("/openapi.json").json()["paths"]
    # The documentation routes do not describe themselves.
    assert "/openapi.json" not in client.get("/openapi.json").json()["paths"]
    row.update(settings.encode_changes({"api_docs": False}))
    settings.apply_settings(3, row)
    assert client.get("/openapi.json").status_code == 404


def test_the_stream_ceiling_and_api_docs_declare_how_they_take_effect() -> None:
    definitions = {setting.key: setting.definition() for setting in settings.SETTINGS}
    assert definitions["streams.max_per_user"]["apply_mode"] == "next_operation"
    assert definitions["api_docs"]["apply_mode"] == "next_operation"
    assert all("apply_mode" in definition for definition in definitions.values())
