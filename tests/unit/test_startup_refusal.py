"""A start refused once the database pool is open starts no Agent work."""

from unittest.mock import AsyncMock

import asyncpg
import pytest
from fastapi import FastAPI
from tests.support.owners import use_session_secret

from cloud_agent.accounts.config import LocalAuthNotConfigured
from cloud_agent.app import lifespan


@pytest.mark.parametrize("background", [True, False])
async def test_a_refused_start_stops_both_listeners_and_closes_the_pool(monkeypatch, background):
    pool = AsyncMock()
    use_session_secret(monkeypatch)
    # Without the credential key no owner could store a model connection.
    monkeypatch.delenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", raising=False)
    monkeypatch.setenv("AGENT_DATABASE_URL", "postgresql://test-only")
    monkeypatch.setattr(asyncpg, "create_pool", AsyncMock(return_value=pool))
    monkeypatch.setattr("cloud_agent.settings.initialize_settings", AsyncMock())
    app = FastAPI()
    with pytest.raises(LocalAuthNotConfigured, match="AGENT_SOURCE_CONTROL_ENCRYPTION_KEY"):
        async with lifespan(app, background=background):
            pytest.fail("A refused start must never serve")
    pool.close.assert_awaited_once()
    assert not hasattr(app.state, "owners")
    assert not hasattr(app.state, "background_loops")
