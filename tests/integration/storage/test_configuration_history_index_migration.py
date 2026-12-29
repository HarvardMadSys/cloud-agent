"""The migration 0202: the history of the configuration reads its own records alone."""

from __future__ import annotations

import runpy
from contextlib import nullcontext
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.migrations import REPO

from cloud_agent.domain.audit import PEOPLE
from cloud_agent.storage._sql.configuration_history import DOCUMENT_OF, read_history
from cloud_agent.storage.repositories.audit_log import PostgresAuditLogRepository

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_VERSIONS = Path(REPO, "apps", "backend", "migrations", "versions")
_MIGRATION = runpy.run_path(str(_VERSIONS / "0206_configuration_history_index.py"))


async def test_the_index_has_every_action_that_saves_a_document() -> None:
    """Without one of them the index answers no history, and a new migration has to name it."""
    assert set(DOCUMENT_OF) <= set(_MIGRATION["ACTIONS"])


class _Explained:
    """A connection that keeps the plan each statement has whatever its parameters are."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn
        self.plans: list[str] = []

    async def fetch(self, statement: str, *args: Any) -> list[Any]:
        await self._conn.execute("SET LOCAL plan_cache_mode = force_generic_plan")
        await self._conn.execute(f"PREPARE history AS {statement}")
        values = ", ".join(["NULL"] * len(args))
        plan = await self._conn.fetch(f"EXPLAIN EXECUTE history ({values})")
        await self._conn.execute("DEALLOCATE history")
        self.plans.append("\n".join(row[0] for row in plan))
        return []


@pytest.fixture(name="explained")
async def _explained(job_pool) -> AsyncIterator[_Explained]:
    """The connection, among many records of another action."""
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute(
            """INSERT INTO agent_admin_audit_log
                   (action, actor_id, admin_ip, target_type, target_id, success, outcome)
               SELECT 'agent.runner_host.drain', 'admin:ada', '192.0.2.1', 'host', 'cedar', TRUE,
                      'applied'
               FROM generate_series(1, 1000)"""
        )
        await conn.execute("ANALYZE agent_admin_audit_log")
        yield _Explained(conn)


@pytest.mark.parametrize(
    "asked",
    [
        {"place": None, "key": None},
        {"place": None, "key": None, "actor_types": PEOPLE},
        # The choice of a server is filed under each chosen one, which no other index finds.
        {"place": ("servers", None), "key": "active_host"},
    ],
    ids=["latest", "latest by people", "server for new sandboxes"],
)
@pytest.mark.parametrize("before_id", [None, 500])
async def test_a_history_reads_its_own_records_alone(explained, asked, before_id) -> None:
    await read_history(explained, before_id=before_id, limit=50, **asked)
    [plan] = explained.plans
    assert _MIGRATION["INDEX"] in plan, plan


@pytest.mark.parametrize("actor_types", [(), PEOPLE], ids=["everyone", "people"])
async def test_the_audit_log_of_a_setting_reads_those_records_alone(explained, actor_types) -> None:
    class Pool:
        def acquire(self):
            return nullcontext(explained)

    await PostgresAuditLogRepository(Pool()).list_admin_actions(
        setting=("servers", None, "active_host"), actor_types=actor_types, limit=50
    )
    [plan] = explained.plans
    assert _MIGRATION["INDEX"] in plan, plan
