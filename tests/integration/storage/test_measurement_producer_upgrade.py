"""Upgrading over profiling records that name the Sandbox Manager ``broker``.

``0148_sandbox_manager_producer`` rewrites the stored records in which the
Sandbox Manager contributed as ``broker``, so they name it ``sandbox_manager``
like the records written since. These tests store such records at the previous
revision, upgrade over them, and read the rows back.
"""

from __future__ import annotations

import copy
import json
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_PREVIOUS_REVISION = "0147_host_archive_namespace"

#: A startup record whose Sandbox Manager fragments arrived as ``broker``: one
#: call answered with sub-stages and was cut short, one never answered.
_STARTUP: dict[str, Any] = {
    "schema_version": 3,
    "measurement_id": "m-startup",
    "operation": "attempt.startup",
    "producer": "runner",
    "producers": ["runner", "broker"],
    "timing_sources": ["runner", "broker"],
    "missing_producers": ["broker"],
    "missing_fragments": ["broker:c2:resident_start"],
    "truncated_fragments": ["broker:c1"],
    "outcome": "failed",
    "failure_stage": "broker_call",
    "stages": [
        {"stage": "validate", "start_offset_us": 0, "duration_us": 10},
        {
            "stage": "supervisor_acquire",
            "start_offset_us": 10,
            "duration_us": 900,
            "children": [
                {"stage": "container_start", "duration_us": 690, "source": "broker"},
                {"stage": "broker.fetch", "duration_us": 12, "source": "broker"},
                {"stage": "brokerage", "duration_us": 1, "source": "brokers"},
            ],
        },
        {"stage": "broker_call", "start_offset_us": 910, "duration_us": 5},
    ],
    "spans": [
        {
            "span_id": 1,
            "name": "broker",
            "start_offset_us": 0,
            "duration_us": 5,
            "attributes": {"name": "broker_call", "source": "broker"},
        }
    ],
    "milestones": [{"name": "runner.claimed", "offset_us": 0, "source": "runner"}],
    "facts": {"host": "broker", "source": "broker"},
}

#: The same record as the upgrade leaves it: every producer ID and every stage
#: or span name of the Sandbox Manager's, and nothing else.
_STARTUP_UPGRADED: dict[str, Any] = {
    **copy.deepcopy(_STARTUP),
    "producers": ["runner", "sandbox_manager"],
    "timing_sources": ["runner", "sandbox_manager"],
    "missing_producers": ["sandbox_manager"],
    "missing_fragments": ["sandbox_manager:c2:resident_start"],
    "truncated_fragments": ["sandbox_manager:c1"],
    "failure_stage": "sandbox_manager_call",
    "stages": [
        {"stage": "validate", "start_offset_us": 0, "duration_us": 10},
        {
            "stage": "supervisor_acquire",
            "start_offset_us": 10,
            "duration_us": 900,
            "children": [
                {"stage": "container_start", "duration_us": 690, "source": "sandbox_manager"},
                {"stage": "sandbox_manager.fetch", "duration_us": 12, "source": "sandbox_manager"},
                {"stage": "brokerage", "duration_us": 1, "source": "brokers"},
            ],
        },
        {"stage": "sandbox_manager_call", "start_offset_us": 910, "duration_us": 5},
    ],
    "spans": [
        {
            "span_id": 1,
            "name": "sandbox_manager",
            "start_offset_us": 0,
            "duration_us": 5,
            "attributes": {"name": "broker_call", "source": "broker"},
        }
    ],
}

#: A file read the control plane roots, as this release writes it.
_FILE_READ: dict[str, Any] = {
    "schema_version": 3,
    "measurement_id": "m-file",
    "operation": "files.open",
    "producer": "control-plane",
    "producers": ["control-plane", "sandbox_manager"],
    "timing_sources": ["control-plane", "sandbox_manager"],
    "outcome": "completed",
    "stages": [
        {
            "stage": "read",
            "start_offset_us": 0,
            "duration_us": 40,
            "children": [
                {"stage": "sandbox_manager_call", "duration_us": 30, "source": "control-plane"},
                {"stage": "admission", "duration_us": 3, "source": "sandbox_manager"},
            ],
        }
    ],
    "facts": {"kind": "file", "host": "broker"},
}


async def _store(conn: asyncpg.Connection, record: dict[str, Any]) -> None:
    await conn.execute(
        """
        INSERT INTO agent_operation_measurements (
            measurement_id, interaction_id, profiling_run_id, schema_version,
            operation, boundary_version, producer, duration_us, outcome,
            collection_complete, observed_at, record, payload_hash
        )
        VALUES ($1, $1, 'run-upgrade', 3, $2, 1, $3, 915, $4, false, NOW(), $5::jsonb, $6)
        """,
        record["measurement_id"],
        record["operation"],
        record["producer"],
        record["outcome"],
        json.dumps(record),
        f"hash-{record['measurement_id']}",
    )


async def _stored(conn: asyncpg.Connection, measurement_id: str) -> asyncpg.Record:
    row = await conn.fetchrow(
        "SELECT record, payload_hash, xmin::text AS version "
        "FROM agent_operation_measurements WHERE measurement_id = $1",
        measurement_id,
    )
    assert row is not None
    return row


async def test_an_upgrade_names_the_sandbox_manager_where_a_record_named_broker(
    upgrade_store: Storage,
):
    """Producer lists, fragments, sources and stage names move; facts and attributes stay."""
    config = db_config()
    downgrade_to(config, _PREVIOUS_REVISION)
    conn = await asyncpg.connect(**config)
    try:
        await _store(conn, _STARTUP)
    finally:
        await conn.close()

    apply_migrations(config)

    conn = await asyncpg.connect(**config)
    try:
        row = await _stored(conn, "m-startup")
    finally:
        await conn.close()
    assert json.loads(row["record"]) == _STARTUP_UPGRADED
    # The hash still identifies what the runner sent, so a redelivery of that
    # payload is a duplicate, not a conflict.
    assert row["payload_hash"] == "hash-m-startup"


async def test_an_upgrade_leaves_a_record_without_the_old_id_untouched(upgrade_store: Storage):
    """A record that names ``broker`` only in its facts is not rewritten at all."""
    config = db_config()
    downgrade_to(config, _PREVIOUS_REVISION)
    conn = await asyncpg.connect(**config)
    try:
        await _store(conn, _FILE_READ)
        before = await _stored(conn, "m-file")
    finally:
        await conn.close()

    apply_migrations(config)

    conn = await asyncpg.connect(**config)
    try:
        after = await _stored(conn, "m-file")
    finally:
        await conn.close()
    assert json.loads(after["record"]) == _FILE_READ
    assert after["version"] == before["version"]
