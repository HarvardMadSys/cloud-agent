"""MCP connections that run in the sandbox, against a real database.

What only Postgres settles: the location check constraint admits ``sandbox``,
and the relay's fenced identity read never names a sandbox binding, which the
relay could not dial.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import asyncpg
import pytest
from tests.support.credential_queries import OWNER as _OWNER, live as _live

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage
    from cloud_agent.storage.repositories.credential_queries import PostgresCredentialQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_LAUNCH = {
    "command": "npx",
    "args": ["-y", "@playwright/mcp@0.0.83"],
    "env": {},
    "cwd": None,
    "mounts": [],
}


async def _connection(store: Storage, location: str, label: str) -> dict:
    remote = location == "remote"
    return await store.mcp.create_mcp_connection(
        user_id=_OWNER,
        label=label,
        transport="streamable-http" if remote else "stdio",
        location=location,
        url=f"https://{label}.example.com/mcp" if remote else None,
        launch_spec=None if remote else dict(_LAUNCH),
        auth_kind="none",
        auth_config={},
    )


async def test_the_location_constraint_admits_the_sandbox_only(
    credential_store: Storage, credential_db
) -> None:
    created = await _connection(credential_store, "sandbox", "browser")
    assert created["location"] == "sandbox"

    async with credential_db.acquire() as conn:
        names = await conn.fetch(
            "SELECT conname FROM pg_constraint WHERE conrelid = 'agent_mcp_connections'::regclass "
            "AND contype = 'c' AND position('location' in pg_get_constraintdef(oid)) > 0"
        )
        assert [row["conname"] for row in names] == ["agent_mcp_connections_location_check"]
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_mcp_connections SET location = 'elsewhere' WHERE id = $1",
                created["id"],
            )


async def test_the_relay_identity_names_no_sandbox_binding(
    credential_store: Storage, credentials: PostgresCredentialQueries
) -> None:
    job, claim = await _live(credential_store)
    await _connection(credential_store, "remote", "docs")
    await _connection(credential_store, "sandbox", "browser")
    bound = await credential_store.mcp.list_mcp_bindings(thread_id=job["thread_id"])
    assert sorted(row["location"] for row in bound if row["enabled"]) == ["remote", "sandbox"]

    resolved = await credentials.resolve_model_credential(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
    )

    assert resolved is not None
    assert [row["location"] for row in resolved["mcp_bindings"]] == ["remote"]
