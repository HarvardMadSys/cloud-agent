"""Every background loop that the control plane starts says when its passes succeed."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI
from tests.support.db import db_config

from cloud_agent.bootstrap.lifespan import lifespan
from cloud_agent.bootstrap.loops import MAIN_LOOPS
from cloud_agent.domain.loop_passes import PassRecord
from cloud_agent.mcp.catalog import McpCatalog

if TYPE_CHECKING:
    import asyncpg

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_every_loop_takes_the_recorder_of_its_successes(
    db: asyncpg.Pool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One that did not would look as if it had failed since the start, and raise the alert."""
    config = db_config()
    where = f"{config['host']}:{config['port']}/{config['database']}"
    for name, value in (
        ("AGENT_DATABASE_URL", f"postgresql://{config['user']}:{config['password']}@{where}"),
        ("AGENT_LOCAL_SESSION_SECRET", "x" * 40),
        ("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", Fernet.generate_key().decode()),
        ("AGENT_SETTINGS_ENCRYPTION_KEY", "y" * 44),
    ):
        monkeypatch.setenv(name, value)

    async def refresh(_catalog: McpCatalog) -> None:
        """Ask no registry."""

    monkeypatch.setattr(McpCatalog, "refresh", refresh)
    taken: set[PassRecord] = set()
    own = PassRecord.belongs_to_current_task

    def belongs(record: PassRecord) -> bool:
        if mine := own(record):
            taken.add(record)
        return mine

    monkeypatch.setattr(PassRecord, "belongs_to_current_task", belongs)
    app = FastAPI()
    async with lifespan(app):
        loops = app.state.services.background_loops._loops
        assert set(loops) == {loop.name for loop in MAIN_LOOPS}

        def without() -> list[str]:
            return sorted(name for name, loop in loops.items() if loop.passes not in taken)

        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(10):
                while without():
                    await asyncio.sleep(0.02)
        assert without() == []
