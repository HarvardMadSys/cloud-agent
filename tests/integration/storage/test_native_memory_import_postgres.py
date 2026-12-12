"""Importing the notes an agent keeps in its sandbox as its repository's memories.

Fenced by the job's live lease, into the repository's scope alone, and each
text once: what the owner does with an imported memory sticks.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.agent_jobs import claim_job, create_job
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

import cloud_agent.storage.repositories.agent_memory as memory_store
from cloud_agent.domain.agent_memory import NativeMemory
from cloud_agent.memory.agent_memory import ACTIVE_LIMIT
from cloud_agent.memory.native_memory import native_memory_digest

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_REPO = "owner/api"


def _note(name: str, content: str) -> NativeMemory:
    return NativeMemory(runtime="claude-code", name=name, content=content)


async def _job(store, *, user_id: str = "alice", repo: str | None = _REPO):
    """A job with a running attempt, and the fence its worker token carries."""
    job = await create_job(store, user_id=user_id, repo=repo)
    claim = await claim_job(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]
    fence = {
        "job_id": job["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    return job, fence


def _counts(**counts: int) -> dict[str, Any]:
    return {
        "state": "imported",
        **dict.fromkeys(("imported", "replaced", "linked", "known", "full"), 0),
        **counts,
    }


async def _active(store, repo: str | None = _REPO) -> list[dict[str, Any]]:
    return (await store.agent_memory.list_memories("alice", repo))["memories"]


async def _records(pool) -> list[asyncpg.Record]:
    async with pool.acquire() as conn:
        return await conn.fetch(
            "SELECT user_id, repo, content_digest, runtime, name, memory_id "
            "FROM agent_native_memory_imports ORDER BY imported_at, content_digest"
        )


async def test_a_turns_notes_become_its_repositorys_memories_once(job_store, job_pool):
    memories = job_store.agent_memory
    job, fence = await _job(job_store)
    notes = [_note("pnpm.md", "Use pnpm."), _note("tabs.md", "Use tabs.")]
    assert await memories.import_native_memories(**fence, memories=notes) == _counts(imported=2)
    active = await _active(job_store)
    assert sorted((m["content"], m["origin"], m["source_job_ids"]) for m in active) == [
        ("Use pnpm.", "native", [job["id"]]),
        ("Use tabs.", "native", [job["id"]]),
    ]
    # Never the owner's user scope.
    assert await _active(job_store, None) == []
    records = await _records(job_pool)
    assert [(r["user_id"], r["repo"], r["runtime"], r["name"]) for r in records] == [
        ("alice", _REPO, "claude-code", "pnpm.md"),
        ("alice", _REPO, "claude-code", "tabs.md"),
    ]
    by_content = {m["content"]: m["id"] for m in active}
    assert [r["memory_id"] for r in records] == [by_content["Use pnpm."], by_content["Use tabs."]]
    assert records[0]["content_digest"] == native_memory_digest("Use pnpm.")

    # The next turn's notes, and another chat's same text, change nothing.
    assert await memories.import_native_memories(**fence, memories=notes) == _counts(known=2)
    _, other = await _job(job_store)
    assert await memories.import_native_memories(
        **other, memories=[_note("x.md", "use PNPM")]
    ) == _counts(known=1)
    assert len(await _active(job_store)) == 2


async def test_what_the_owner_does_with_an_imported_memory_sticks(job_store, job_pool):
    memories = job_store.agent_memory
    _, fence = await _job(job_store)
    await memories.import_native_memories(
        **fence, memories=[_note("pnpm.md", "Use pnpm."), _note("tabs.md", "Use tabs.")]
    )
    pnpm, tabs = sorted(await _active(job_store), key=lambda m: m["content"])
    # Removed: the note still in the sandbox does not bring it back.
    await memories.delete_memory("alice", pnpm["id"], expected_version=pnpm["version"])
    assert await memories.import_native_memories(
        **fence, memories=[_note("pnpm.md", "Use pnpm.")]
    ) == _counts(known=1)
    assert [r["memory_id"] for r in await _records(job_pool) if r["name"] == "pnpm.md"] == [None]
    # Edited: the owner's text is never replaced by the note's next version.
    edited = await memories.update_memory(
        "alice", tabs["id"], content="Use tabs, width 4.", repo=_REPO, expected_version=0
    )
    assert edited["origin"] == "manual"
    assert await memories.import_native_memories(
        **fence, memories=[_note("tabs.md", "Use tabs, width 8.")]
    ) == _counts(imported=1)
    assert sorted(m["content"] for m in await _active(job_store)) == [
        "Use tabs, width 4.",
        "Use tabs, width 8.",
    ]


async def test_a_notes_new_version_replaces_its_own_earlier_import(job_store, job_pool):
    memories = job_store.agent_memory
    job, fence = await _job(job_store)
    await memories.import_native_memories(**fence, memories=[_note("pm.md", "Use pnpm.")])
    [first] = await _active(job_store)
    assert await memories.import_native_memories(
        **fence, memories=[_note("pm.md", "Use pnpm 9.")]
    ) == _counts(replaced=1)
    scope = await memories.list_memories("alice", _REPO)
    [second] = scope["memories"]
    assert (second["content"], second["origin"]) == ("Use pnpm 9.", "native")
    assert [m["id"] for m in scope["archived"]] == [first["id"]]
    async with job_pool.acquire() as conn:
        superseded = await conn.fetchval(
            "SELECT superseded_by FROM agent_memories WHERE id = $1", first["id"]
        )
    assert superseded == second["id"]

    # A version the repository already holds as an active memory: that memory
    # gains the job as a source, and the note's own import is archived for it.
    written = await memories.add_memory("alice", _REPO, "Run make check.")
    assert await memories.import_native_memories(
        **fence, memories=[_note("pm.md", "run make check")]
    ) == _counts(linked=1)
    [linked] = await _active(job_store)
    assert (linked["id"], linked["origin"], linked["source_job_ids"]) == (
        written["id"],
        "manual",
        [job["id"]],
    )
    async with job_pool.acquire() as conn:
        superseded = await conn.fetchval(
            "SELECT superseded_by FROM agent_memories WHERE id = $1", second["id"]
        )
    assert superseded == written["id"]


async def test_a_job_that_cannot_import_writes_nothing(job_store, job_pool):
    memories = job_store.agent_memory
    notes = [_note("pnpm.md", "Use pnpm.")]
    _, without_repo = await _job(job_store, repo=None)
    assert await memories.import_native_memories(**without_repo, memories=notes) == {
        "state": "no_repository"
    }
    job, fence = await _job(job_store)
    for stale in (
        {**fence, "lease_generation": fence["lease_generation"] + 1},
        {**fence, "attempt_id": fence["attempt_id"] + 1},
        {**fence, "job_id": "ajob_missing"},
    ):
        assert await memories.import_native_memories(**stale, memories=notes) is None
    await memories.set_memory_enabled("alice", _REPO, False)
    assert await memories.import_native_memories(**fence, memories=notes) == {"state": "memory_off"}
    await memories.set_memory_enabled("alice", _REPO, True)
    # The owner pressed Stop, then deleted the chat.
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET cancel_requested = TRUE WHERE id = $1", job["id"])
    assert await memories.import_native_memories(**fence, memories=notes) == {"state": "stopped"}
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_jobs SET cancel_requested = FALSE WHERE id = $1", job["id"]
        )
        await conn.execute(
            "UPDATE agent_threads SET deleted_at = NOW() WHERE id = $1", job["thread_id"]
        )
    assert await memories.import_native_memories(**fence, memories=notes) == {"state": "stopped"}
    assert await _active(job_store) == [] and await _records(job_pool) == []


async def _fill(pool, origin: str) -> None:
    async with pool.acquire() as conn:
        for n in range(ACTIVE_LIMIT):
            await conn.execute(
                "INSERT INTO agent_memories (id, user_id, repo, content, description, origin, "
                "created_at, updated_at) VALUES ($1, 'alice', $2, $3, $3, $4, "
                "NOW() - make_interval(mins => $5), NOW() - make_interval(mins => $5))",
                f"{origin}-{n}",
                _REPO,
                f"Rule {n}",
                origin,
                ACTIVE_LIMIT - n,
            )


async def test_a_full_repository_makes_room_unless_the_owner_wrote_all_of_it(job_store, job_pool):
    memories = job_store.agent_memory
    _, fence = await _job(job_store)
    await _fill(job_pool, "manual")
    notes = [_note("pnpm.md", "Use pnpm.")]
    assert await memories.import_native_memories(**fence, memories=notes) == _counts(full=1)
    # Refused, not recorded: a later turn tries again once there is room.
    assert await _records(job_pool) == []
    await memories.delete_memory("alice", "manual-0", expected_version=0)
    assert await memories.import_native_memories(**fence, memories=notes) == _counts(imported=1)

    async with job_pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_memories")
        await conn.execute("DELETE FROM agent_native_memory_imports")
    await _fill(job_pool, "agent")
    assert await memories.import_native_memories(**fence, memories=notes) == _counts(imported=1)
    scope = await memories.list_memories("alice", _REPO)
    assert len(scope["memories"]) == ACTIVE_LIMIT
    assert [m["id"] for m in scope["archived"]] == ["agent-0"]


async def test_each_repository_keeps_its_newest_import_records(job_store, job_pool, monkeypatch):
    monkeypatch.setattr(memory_store, "IMPORT_RECORD_LIMIT", 3)
    memories = job_store.agent_memory
    _, fence = await _job(job_store)
    for n in range(5):
        await memories.import_native_memories(**fence, memories=[_note(f"n{n}.md", f"Rule {n}.")])
    assert [r["name"] for r in await _records(job_pool)] == ["n2.md", "n3.md", "n4.md"]
    # A text whose record went is linked to its memory, never copied.
    assert await memories.import_native_memories(
        **fence, memories=[_note("n0.md", "Rule 0.")]
    ) == _counts(linked=1)
    assert len(await _active(job_store)) == 5


async def test_a_downgrade_keeps_imported_memories_as_ones_an_agent_saved(
    upgrade_store: Storage,
):
    config = db_config()
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute(
            "INSERT INTO agent_memories (id, user_id, repo, content, description, origin) "
            "VALUES ('native-1', 'alice', $1, 'Use pnpm.', 'Use pnpm.', 'native')",
            _REPO,
        )
    finally:
        await conn.close()
    downgrade_to(config, "0149_email_verification_codes")
    conn = await asyncpg.connect(**config)
    try:
        assert await conn.fetchval("SELECT origin FROM agent_memories") == "agent"
        assert await conn.fetchval("SELECT to_regclass('agent_native_memory_imports')") is None
    finally:
        await conn.close()
    apply_migrations(config)
