"""Replacements of moves that ended before the mark existed are told from kept copies."""

from __future__ import annotations

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0190_termination_reported"
_REVISION = "0191_host_moved_in"


async def _server(conn, name: str) -> None:
    await conn.execute(
        """INSERT INTO agent_compute_allocations
               (id,name,provider_id,mode,management_mode,slot_host,observed_state)
           VALUES ($1,$1,'cloudlab','provision','manage','the-host','ready')""",
        name,
    )
    await conn.execute(
        """INSERT INTO agent_compute_nodes(id,allocation_id,name,provider_node_id,instance_identity)
           VALUES ('node-'||$1,$1,$1,'node0',$1)""",
        name,
    )


async def _host_on(conn, server: str, host: str = "the-host") -> None:
    await conn.execute(
        "INSERT INTO agent_runner_hosts(host,credential_hash,compute_node_id) "
        "VALUES ($1,'hash','node-'||$2)",
        host,
        server,
    )


@pytest.fixture
async def conn(storage):
    connection = await asyncpg.connect(**db_config())
    yield connection
    await connection.close()
    apply_migrations(db_config())


@pytest.mark.parametrize(
    ("move", "host_on", "moved_in"),
    [
        pytest.param(("succeeded", True), "new", True, id="finished"),
        pytest.param(("succeeded", True), None, True, id="finished-host-removed"),
        pytest.param(None, "new", True, id="finished-without-the-old-records"),
        pytest.param(None, None, False, id="neither-host-nor-records"),
        pytest.param(("blocked", None), "old", False, id="blocked"),
        pytest.param(("blocked", True), "new", True, id="blocked-after-the-host-moved"),
        # The old server was released, and the cancelled move left the copy as a server.
        pytest.param(("cancelled", None), None, False, id="kept-replacement"),
        pytest.param(("blocked", False), "old", False, id="rolled-back"),
        # Stopped between the two writes of a rollback.
        pytest.param(("waiting", True), "old", False, id="rolling-back"),
    ],
)
async def test_only_a_replacement_that_has_its_host_is_marked(conn, move, host_on, moved_in):
    await _server(conn, "old")
    await _server(conn, "new")
    await conn.execute(
        """INSERT INTO agent_compute_operations
               (id,request_id,fingerprint,kind,allocation_id,state,parameters,result)
           VALUES ('acquire','acquire','f','acquire','new','succeeded',
                   '{"rotation_operation_id":"move"}','{"copy_started":true}'),
                  ('first','first','f','acquire','old','succeeded','{}','{}')"""
    )
    if move is not None:
        state, rebound = move
        await conn.execute(
            """INSERT INTO agent_compute_operations
                   (id,request_id,fingerprint,kind,allocation_id,state,result)
               VALUES ('move','move','f','rotate','old',$1,jsonb_strip_nulls(jsonb_build_object(
                   'candidate',jsonb_build_object('id','new'),
                   'slot',jsonb_build_object('host','the-host'),'rebound',$2::boolean)))""",
            state,
            rebound,
        )
    if host_on:
        await _host_on(conn, host_on)
    read = "SELECT result FROM agent_compute_operations WHERE kind='acquire' ORDER BY id"
    before = await conn.fetch(read)

    downgrade_to(db_config(), _BEFORE)
    apply_migrations(db_config(), _REVISION)

    marks = {
        row["id"]: row["mark"]
        for row in await conn.fetch(
            "SELECT id,result->>'host_moved_in' AS mark FROM agent_compute_operations "
            "WHERE kind='acquire'"
        )
    }
    assert marks == {"acquire": "true" if moved_in else None, "first": None}

    downgrade_to(db_config(), _BEFORE)
    assert await conn.fetch(read) == before


async def test_a_host_enrolled_there_under_another_name_counts(conn):
    await _server(conn, "new")
    await conn.execute(
        """INSERT INTO agent_compute_operations
               (id,request_id,fingerprint,kind,allocation_id,state,parameters,result)
           VALUES ('acquire','acquire','f','acquire','new','succeeded',
                   '{"rotation_operation_id":"gone"}','{"copy_started":true}')"""
    )
    await _host_on(conn, "new", "another-name")
    downgrade_to(db_config(), _BEFORE)
    apply_migrations(db_config(), _REVISION)
    assert await conn.fetchval("SELECT result->>'host_moved_in' FROM agent_compute_operations")
