"""Preactivation seeds a missing settings row and never replaces saved configuration."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from tests.support.storage import partial_storage

from cloud_agent import settings
from cloud_agent.deployment import deploy_readiness
from cloud_agent.storage import assembly

_ENV_KEY = "e" * 40
_SAVED_KEY = "s" * 40
_STALE_KEY = "t" * 40


class _SettingsRepository:
    def __init__(self, *, revision: int = -1, values: dict[str, Any] | None = None) -> None:
        self.revision = revision
        self.values = dict(values or {})
        self.seeds: list[dict[str, Any]] = []

    async def read_settings(self) -> tuple[int, dict[str, Any]]:
        return self.revision, self.values

    async def seed_settings(self, values: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        self.seeds.append(dict(values))
        merged = {**values, **self.values}
        if self.revision < 0 or merged != self.values:
            self.revision = max(1, self.revision + 1)
            self.values = merged
        return self.revision, self.values


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch):
    settings.reset_settings()
    for definition in settings.SETTINGS:
        if definition.env:
            monkeypatch.delenv(definition.env, raising=False)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "readiness-test-encryption-key-32-bytes")
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://readiness-test/agent")
    yield
    settings.reset_settings()


async def _run_readiness(
    monkeypatch: pytest.MonkeyPatch,
    repository: _SettingsRepository,
    *,
    expected_key: str,
) -> None:
    pool = SimpleNamespace(close=AsyncMock())
    storage = partial_storage(settings=repository, host_pool=object())
    create_pool = AsyncMock(return_value=pool)
    monkeypatch.setattr(deploy_readiness.asyncpg, "create_pool", create_pool)
    monkeypatch.setattr(assembly, "Storage", lambda _: storage)
    # No new API exists to seed settings during preactivation, so readiness
    # seeds the row itself: waiting for a writer would hide a 30s deadlock.
    monkeypatch.setattr(
        settings.asyncio,
        "sleep",
        AsyncMock(side_effect=AssertionError("Readiness must not wait for a settings writer")),
    )

    async def probe(store, *, expected_deployment_sha, not_before, draining_host):
        assert store is storage
        assert settings.setting_env("AGENT_CONTROL_TOKEN_SECRET") == expected_key
        assert expected_deployment_sha == "target-sha"
        assert not_before.tzinfo is not None
        assert draining_host is None
        return deploy_readiness.SharedLiveReadiness(
            True, "target host and sandbox manager are ready"
        )

    readiness = AsyncMock(side_effect=probe)
    monkeypatch.setattr(deploy_readiness, "shared_live_readiness", readiness)
    assert await deploy_readiness.wait_for_shared_live(
        timeout_seconds=10,
        interval_seconds=1,
        expected_deployment_sha="target-sha",
    )
    readiness.assert_awaited_once()
    pool.close.assert_awaited_once()
    create_pool.assert_awaited_once_with(
        "postgresql://readiness-test/agent", min_size=1, max_size=1
    )


async def test_preactivation_bootstraps_settings_before_the_new_api_starts(monkeypatch):
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", _ENV_KEY)
    monkeypatch.setenv("GATEWAY_GRANT_DISPATCH_TOKEN", "env-gateway-token")
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "env/repo")
    repository = _SettingsRepository()

    await _run_readiness(monkeypatch, repository, expected_key=_ENV_KEY)

    assert len(repository.seeds) == 1
    assert repository.revision == 1
    assert set(repository.values) == set(settings.SETTINGS_BY_KEY)
    assert settings.setting_env("GATEWAY_GRANT_DISPATCH_TOKEN") == "env-gateway-token"
    assert settings.text_setting("repo_allowlist") == "env/repo"
    assert repository.values["control_signing_secret"] != _ENV_KEY


async def test_preactivation_preserves_saved_settings_over_stale_env(monkeypatch):
    values = settings.initial_settings()
    values.update(
        settings.encode_changes(
            {
                "control_signing_secret": _SAVED_KEY,
                "repo_allowlist": "saved/repo",
            }
        )
    )
    repository = _SettingsRepository(revision=7, values=values)
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", _STALE_KEY)
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "stale/repo")

    await _run_readiness(monkeypatch, repository, expected_key=_SAVED_KEY)

    assert repository.seeds == []
    assert repository.revision == 7
    assert repository.values == values
    assert settings.text_setting("repo_allowlist") == "saved/repo"


async def test_preactivation_stops_without_a_signing_key(monkeypatch, capsys):
    """The control plane could sign in to no host's sandbox manager."""
    repository = _SettingsRepository(revision=7, values=settings.initial_settings())
    monkeypatch.setattr(
        deploy_readiness.asyncpg,
        "create_pool",
        AsyncMock(return_value=SimpleNamespace(close=AsyncMock())),
    )
    monkeypatch.setattr(
        assembly, "Storage", lambda _: SimpleNamespace(settings=repository, host_pool=object())
    )
    repository.values["control_signing_secret"] = ""

    assert not await deploy_readiness.wait_for_shared_live(
        timeout_seconds=10, interval_seconds=1, expected_deployment_sha="target-sha"
    )
    assert "server signing key" in capsys.readouterr().err
