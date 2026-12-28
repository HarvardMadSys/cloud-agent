"""The command that prints one host's sandbox manager credential."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import asyncpg
import pytest

from cloud_agent import settings
from cloud_agent.deployment import host_manager_token
from cloud_agent.storage import assembly
from cloud_agent.tokens import sandbox_manager_token


class _SavedSettings:
    def __init__(self, signing_key: str) -> None:
        self.values = settings.initial_settings()
        self.values.update(settings.encode_changes({"control_signing_secret": signing_key}))

    async def read_settings(self):
        return 3, self.values

    async def seed_settings(self, values):
        raise AssertionError("a command that only reads must not write settings")


@pytest.fixture
def deployment(monkeypatch: pytest.MonkeyPatch):
    """Run the command against saved settings, with nothing in the environment to fall back on."""
    settings.reset_settings()
    for definition in settings.SETTINGS:
        if definition.env:
            monkeypatch.delenv(definition.env, raising=False)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "k" * 40)
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://host-token-test/agent")
    pool = SimpleNamespace(close=AsyncMock())
    monkeypatch.setattr(asyncpg, "create_pool", AsyncMock(return_value=pool))

    def save(signing_key: str) -> SimpleNamespace:
        repository = _SavedSettings(signing_key)
        monkeypatch.setattr(assembly, "Storage", lambda _: SimpleNamespace(settings=repository))
        return pool

    yield save
    settings.reset_settings()


def test_it_prints_what_the_control_plane_presents_to_that_host(deployment, capsys):
    pool = deployment("s" * 40)

    assert host_manager_token.main(["runner-a"]) == 0

    printed = capsys.readouterr().out.strip()
    assert printed == sandbox_manager_token(host="runner-a")
    assert printed != sandbox_manager_token(host="runner-b")
    pool.close.assert_awaited_once()


def test_it_refuses_without_a_signing_key(deployment, capsys):
    pool = deployment("")

    assert host_manager_token.main(["runner-a"]) == 1

    output = capsys.readouterr()
    assert output.out == ""
    assert "signing key" in output.err
    pool.close.assert_awaited_once()


def test_it_refuses_a_name_no_host_can_have(deployment, capsys):
    deployment("s" * 40)

    assert host_manager_token.main(["runner a"]) == 1
    assert capsys.readouterr().out == ""


def test_it_says_where_to_run_it(deployment, monkeypatch, capsys):
    monkeypatch.delenv("AGENT_DATABASE_URL")

    assert host_manager_token.main(["runner-a"]) == 1
    assert "control-plane container" in capsys.readouterr().err
