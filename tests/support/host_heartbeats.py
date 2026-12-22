"""A host's retained census written and reported, for the heartbeat tests.

:func:`enrolled` registers :data:`HOST`, :func:`member` and :func:`membership`
write and read a group member straight in Postgres, and :func:`hot` is a
member whose residency is held. :func:`reported`, :func:`retained_group` and
:func:`observed` are members and groups as the host lists them and as the
store receives them, and :func:`beat` sends one heartbeat through the real
handler and store.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from cloud_agent.api import hosts
from cloud_agent.schemas.hosts import HostHeartbeatRequest

HOST = "runner-one"
CREDENTIAL = "runner-one-credential-hash"


async def member(db, sandbox_id: str, job: dict, *, slot: int = 0, **columns: Any) -> None:
    """A member of ``sandbox_id``: settled, stopped, its residency released."""
    values: dict[str, Any] = {
        "resident_state": "stopped",
        "native_state": "ready",
        "context_status": "live",
        "activation_generation": 1,
        "process_generation": 1,
        "residency_generation": 1,
        "residency_status": "none",
        "residency_lease_expires_at": None,
        **columns,
    }
    names = ", ".join(values)
    placeholders = ", ".join(f"${index}" for index in range(5, 5 + len(values)))
    async with db.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_thread_sandbox_memberships "
            f"(thread_id, user_id, sandbox_id, resident_slot_id, {names}) "
            f"VALUES ($1, $2, $3, $4, {placeholders})",
            job["thread_id"],
            job["user_id"],
            sandbox_id,
            slot,
            *values.values(),
        )


def hot(*, lease_s: float = 60, **columns: Any) -> dict[str, Any]:
    """A live member whose residency is held, for ``lease_s`` more seconds."""
    return {
        "resident_state": "live",
        "residency_status": "hot",
        "residency_lease_expires_at": datetime.now(UTC) + timedelta(seconds=lease_s),
        **columns,
    }


def reported(thread_id: str, **changes: Any) -> dict[str, Any]:
    """A member as the host lists it: stopped, at the generations ``member`` writes."""
    return {
        "thread_id": thread_id,
        "native_state": "ready",
        "context_status": "live",
        "activation_generation": 1,
        "process_generation": 1,
        "residency_generation": 1,
        "resident_state": "stopped",
        **changes,
    }


def observed(job: dict, sandbox_id: str, *, running: bool, **changes: Any) -> dict[str, Any]:
    """One listed group, as the heartbeat hands it to the store."""
    return {
        "thread_id": job["thread_id"],
        "sandbox_id": sandbox_id,
        "container_id": f"container-{sandbox_id}",
        "sandbox_generation": 1,
        "running": running,
        "activity_active": True if running else None,
        "idle_remaining_seconds": None,
        "members": [reported(job["thread_id"], resident_state="live" if running else "stopped")],
        **changes,
    }


def retained_group(job: dict, sandbox_id: str, *, running: bool, **changes: Any) -> dict[str, Any]:
    """One listed group, as the host sends it."""
    return {
        "thread_id": job["thread_id"],
        "sandbox_id": sandbox_id,
        "container_id": f"container-{sandbox_id}",
        "generation": 1,
        "activation_generation": 1,
        "running": running,
        "members": [reported(job["thread_id"], resident_state="live" if running else "stopped")],
        **changes,
    }


async def membership(db, thread_id: str) -> dict[str, Any]:
    async with db.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT *, xmin::text AS version FROM agent_thread_sandbox_memberships "
            "WHERE thread_id = $1",
            thread_id,
        )
    assert row is not None
    return dict(row)


async def enrolled(store) -> None:
    await store.host_pool.register_host(
        host=HOST, credential_hash=CREDENTIAL, capabilities=[], slots_total=4
    )


async def beat(store, retained: list[dict[str, Any]], **body: Any) -> Any:
    """One heartbeat through the real handler and the real store."""
    return await hosts.heartbeat_host(
        HostHeartbeatRequest.model_validate({"retained_sandboxes": retained, **body}),
        host={"host": HOST, "credential_hash": CREDENTIAL},
        store=store,
    )
