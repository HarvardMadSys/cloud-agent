"""Retained groups written straight into Postgres, for the admin sandbox tests.

:func:`seed` creates an origin thread and a retained runtime without claiming
work, :func:`member` adds a member with or without a slot,
:func:`archive_request` changes a sandbox's visibility as an administrator
does, and :func:`observation` is the Docker observation that names the group.
"""

from datetime import timedelta

from tests.support.agent_jobs import create_job as _create_job
from tests.support.usage import END, START


async def seed(db, store, sandbox_id, *, state="running", host="runner-one", **job_options):
    """Create a real origin thread and a retained runtime without claiming work."""
    job = await _create_job(
        store,
        task_prompt="PRIVATE task prompt",
        metadata={"credential": "PRIVATE token"},
        **job_options,
    )
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_sandboxes
               (id, user_id, origin_thread_id, host, container_id, container_name,
                runtime_id, runtime_version, execution_profile, memory_limit, cpu_limit,
                state, created_at, last_activity_at, idle_deadline, updated_at, last_error)
               VALUES ($1, $2, $3, $4, $5, $6, 'claude-code', '2.1.220',
                       'untrusted-kata-v1', '8g', '4', $7, $8, $9, $10, $9, 'PRIVATE error')""",
            sandbox_id,
            job["user_id"],
            job["thread_id"],
            host,
            f"container-{sandbox_id}",
            f"agent-{sandbox_id}",
            state,
            START,
            END,
            END + timedelta(minutes=30),
        )
    return job


async def member(db, sandbox_id, job, slot, *, attempt=None, fork_from=None):
    """A reserved slot can be starting; a historical member can have no slot."""
    async with db.acquire() as conn:
        await conn.execute(
            """INSERT INTO agent_thread_sandbox_memberships
               (thread_id, user_id, sandbox_id, resident_slot_id, active_attempt_id,
                resident_state, native_session_id, forked_from_thread_id,
                fork_anchor_job_id, last_error)
               VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, 'PRIVATE member error')""",
            job["thread_id"],
            job["user_id"],
            sandbox_id,
            slot,
            attempt,
            "starting" if slot is not None else "stopped",
            f"PRIVATE-session-{job['thread_id']}",
            fork_from["thread_id"] if fork_from else None,
            fork_from["id"] if fork_from else None,
        )


async def archive_request(store, sandbox_id, *, archived=True, **overrides):
    """Change visibility for exactly the sandbox an administrator reviewed."""
    detail = await store.admin_sandboxes.detail(sandbox_id)
    assert detail is not None
    return await store.sandbox.set_admin_archived(
        **(
            {
                "sandbox_id": sandbox_id,
                "generation": detail.sandbox.generation,
                "container_id": detail.sandbox.container_id,
                "last_activity_at": detail.sandbox.last_activity_at,
                "archived": archived,
                "actor_id": "admin:operator",
                "admin_ip": "127.0.0.1",
            }
            | overrides
        )
    )


def observation(job, sandbox_id="asbx_resources", **overrides):
    """An authenticated Docker observation names the exact durable group."""
    return {
        "thread_id": job["thread_id"],
        "host": "runner-one",
        "sandbox_id": sandbox_id,
        "container_id": f"container-{sandbox_id}",
        "sandbox_generation": 1,
        "running": True,
        **overrides,
    }
