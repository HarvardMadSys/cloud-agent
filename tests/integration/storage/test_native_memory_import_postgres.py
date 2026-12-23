"""Importing the notes an agent keeps in its sandbox as its repository's memories.

Fenced by the job's live lease, into the repository's scope alone, and each
text once: what the owner does with an imported memory sticks. Each imported
memory waits for its owner's approval, and no task sees it before then.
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
from cloud_agent.memory.agent_memory import (
    ACTIVE_LIMIT,
    PENDING_LIMIT,
    AgentMemoryConflict,
    AgentMemoryFull,
    AgentMemoryNotFound,
)
from cloud_agent.memory.native_memory import native_memory_digest

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_REPO = "owner/api"


def _note(name: str, content: str) -> NativeMemory:
    return NativeMemory(runtime="claude-code", name=name, content=content)


async def _job(
    store,
    *,
    user_id: str = "alice",
    repo: str | None = _REPO,
    native_import: bool = True,
    runtime: str = "claude-code",
):
    """A job with a running attempt, and the fence its worker token carries.

    Its repository imports notes, as one does until its owner chooses, unless
    ``native_import`` is false: then its owner turned the import off.
    """
    if repo is not None and not native_import:
        await store.agent_memory.set_native_import(user_id, repo, False)
    job = await create_job(store, user_id=user_id, repo=repo, runtime=runtime)
    claim = await claim_job(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]
    fence = {
        "job_id": job["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "runtime": "claude-code",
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


async def _pending(store, repo: str | None = _REPO) -> list[dict[str, Any]]:
    return (await store.agent_memory.list_memories("alice", repo))["pending"]


async def _approve(store, memory: dict[str, Any]) -> dict[str, Any]:
    return await store.agent_memory.approve_memory(
        "alice", memory["id"], expected_version=memory["version"]
    )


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
    # Each waits for the owner's approval: listed, and given to no task.
    assert await _active(job_store) == []
    pending = await _pending(job_store)
    assert sorted(
        (m["content"], m["origin"], m["status"], m["source_job_ids"]) for m in pending
    ) == [
        ("Use pnpm.", "native", "pending", [job["id"]]),
        ("Use tabs.", "native", "pending", [job["id"]]),
    ]
    assert (await memories.task_memories("alice", _REPO))["project"] == []
    # Never the owner's user scope.
    assert await _pending(job_store, None) == [] and await _active(job_store, None) == []
    records = await _records(job_pool)
    assert [(r["user_id"], r["repo"], r["runtime"], r["name"]) for r in records] == [
        ("alice", _REPO, "claude-code", "pnpm.md"),
        ("alice", _REPO, "claude-code", "tabs.md"),
    ]
    by_content = {m["content"]: m["id"] for m in pending}
    assert [r["memory_id"] for r in records] == [by_content["Use pnpm."], by_content["Use tabs."]]
    assert records[0]["content_digest"] == native_memory_digest("Use pnpm.")

    # The next turn's notes, and another chat's same text, change nothing.
    assert await memories.import_native_memories(**fence, memories=notes) == _counts(known=2)
    _, other = await _job(job_store)
    assert await memories.import_native_memories(
        **other, memories=[_note("x.md", "use PNPM")]
    ) == _counts(known=1)
    assert len(await _pending(job_store)) == 2


async def test_a_pending_memory_reaches_tasks_only_once_its_owner_approves_it(job_store):
    memories = job_store.agent_memory
    _, fence = await _job(job_store)
    await memories.import_native_memories(**fence, memories=[_note("pnpm.md", "Use pnpm.")])
    [pending] = await _pending(job_store)
    with pytest.raises(AgentMemoryConflict):
        await memories.approve_memory("alice", pending["id"], expected_version=7)
    # Another owner cannot approve it.
    with pytest.raises(AgentMemoryNotFound):
        await memories.approve_memory("bob", pending["id"], expected_version=0)
    approved = await _approve(job_store, pending)
    assert (approved["status"], approved["origin"], approved["version"]) == ("active", "native", 1)
    assert await _pending(job_store) == []
    task = await memories.task_memories("alice", _REPO)
    assert [m["id"] for m in task["project"]] == [pending["id"]]
    # Only a pending memory can be approved.
    with pytest.raises(AgentMemoryNotFound):
        await _approve(job_store, approved)


async def test_a_repository_takes_notes_until_its_owner_turns_importing_off(job_store, job_pool):
    memories = job_store.agent_memory
    _, fence = await _job(job_store)
    # On until the owner chooses: a claim asks for the notes, and they are imported.
    assert await memories.native_import_enabled("alice", _REPO) is True
    assert (await memories.list_memories("alice", _REPO))["native_import"] is True
    assert await memories.import_native_memories(
        **fence, memories=[_note("pnpm.md", "Use pnpm.")]
    ) == _counts(imported=1)
    # Switching the repository's memory makes no choice about the import.
    await memories.set_memory_enabled("alice", _REPO, True)
    assert await memories.native_import_enabled("alice", _REPO) is True
    # Turned off: a claim asks for no notes, any sent are refused, and what was
    # imported stays.
    turned_off = await memories.set_native_import("alice", _REPO, False)
    assert (turned_off["native_import"], turned_off["enabled"]) == (False, True)
    assert await memories.native_import_enabled("alice", _REPO) is False
    assert await memories.import_native_memories(
        **fence, memories=[_note("tabs.md", "Use tabs.")]
    ) == {"state": "import_off"}
    assert [m["content"] for m in await _pending(job_store)] == ["Use pnpm."]
    # The choice outlives the memory switch going off and on again.
    await memories.set_memory_enabled("alice", _REPO, False)
    await memories.set_memory_enabled("alice", _REPO, True)
    assert (await memories.list_memories("alice", _REPO))["native_import"] is False
    # Turned on again; with the repository's memory off, no notes either, and
    # the switch is kept.
    await memories.set_native_import("alice", _REPO, True)
    assert await memories.native_import_enabled("alice", _REPO) is True
    await memories.set_memory_enabled("alice", _REPO, False)
    assert await memories.native_import_enabled("alice", _REPO) is False
    assert (await memories.list_memories("alice", _REPO))["native_import"] is True
    # Another repository imports until its owner chooses; the user scope never does.
    assert await memories.native_import_enabled("alice", "owner/web") is True
    assert await memories.native_import_enabled("alice", None) is False
    assert (await memories.list_memories("alice", None))["native_import"] is False
    async with job_pool.acquire() as conn:
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO agent_memory_settings (user_id, repo, enabled, native_import) "
                "VALUES ('alice', '', TRUE, TRUE)"
            )


async def test_what_the_owner_does_with_an_imported_memory_sticks(job_store, job_pool):
    memories = job_store.agent_memory
    _, fence = await _job(job_store)
    await memories.import_native_memories(
        **fence, memories=[_note("pnpm.md", "Use pnpm."), _note("tabs.md", "Use tabs.")]
    )
    pnpm, tabs = sorted(await _pending(job_store), key=lambda m: m["content"])
    # Removed without approval: the note still in the sandbox does not bring it back.
    await memories.delete_memory("alice", pnpm["id"], expected_version=pnpm["version"])
    assert await memories.import_native_memories(
        **fence, memories=[_note("pnpm.md", "Use pnpm.")]
    ) == _counts(known=1)
    assert [r["memory_id"] for r in await _records(job_pool) if r["name"] == "pnpm.md"] == [None]
    # Approved, then edited: the owner's text is never replaced by the note's
    # next version, which waits for approval beside it.
    approved = await _approve(job_store, tabs)
    edited = await memories.update_memory(
        "alice",
        tabs["id"],
        content="Use tabs, width 4.",
        repo=_REPO,
        expected_version=approved["version"],
    )
    assert edited["origin"] == "manual"
    assert await memories.import_native_memories(
        **fence, memories=[_note("tabs.md", "Use tabs, width 8.")]
    ) == _counts(imported=1)
    assert [m["content"] for m in await _active(job_store)] == ["Use tabs, width 4."]
    assert [m["content"] for m in await _pending(job_store)] == ["Use tabs, width 8."]


async def test_a_notes_new_version_replaces_its_own_earlier_import(job_store, job_pool):
    memories = job_store.agent_memory
    job, fence = await _job(job_store)
    await memories.import_native_memories(**fence, memories=[_note("pm.md", "Use pnpm.")])
    [first] = await _pending(job_store)
    # A new version takes the place of an import that still waits: the old
    # one was never approved, so it is deleted, and its record kept.
    assert await memories.import_native_memories(
        **fence, memories=[_note("pm.md", "Use pnpm 9.")]
    ) == _counts(replaced=1)
    scope = await memories.list_memories("alice", _REPO)
    [second] = scope["pending"]
    assert (second["content"], second["origin"]) == ("Use pnpm 9.", "native")
    async with job_pool.acquire() as conn:
        assert (
            await conn.fetchval("SELECT 1 FROM agent_memories WHERE id = $1", first["id"]) is None
        )
    assert (scope["memories"], scope["archived"]) == ([], [])
    assert [r["memory_id"] for r in await _records(job_pool)] == [None, second["id"]]
    assert await memories.import_native_memories(
        **fence, memories=[_note("pm.md", "Use pnpm.")]
    ) == _counts(known=1)

    # Once approved, a version stays until the owner approves the next one,
    # which archives it in the new one's favour.
    await _approve(job_store, second)
    assert await memories.import_native_memories(
        **fence, memories=[_note("pm.md", "Use pnpm 10.")]
    ) == _counts(imported=1)
    [third] = await _pending(job_store)
    assert [m["id"] for m in await _active(job_store)] == [second["id"]]
    await _approve(job_store, third)
    scope = await memories.list_memories("alice", _REPO)
    assert [m["id"] for m in scope["memories"]] == [third["id"]]
    assert [m["id"] for m in scope["archived"]] == [second["id"]]
    async with job_pool.acquire() as conn:
        superseded = await conn.fetchval(
            "SELECT superseded_by FROM agent_memories WHERE id = $1", second["id"]
        )
    assert superseded == third["id"]

    # A version the repository already holds as an active memory: that memory
    # gains the job as a source, and nothing waits for approval.
    written = await memories.add_memory("alice", _REPO, "Run make check.")
    assert await memories.import_native_memories(
        **fence, memories=[_note("pm.md", "run make check")]
    ) == _counts(linked=1)
    assert await _pending(job_store) == []
    linked = next(m for m in await _active(job_store) if m["id"] == written["id"])
    assert (linked["origin"], linked["source_job_ids"]) == ("manual", [job["id"]])


async def test_approving_a_note_the_owner_has_written_since_keeps_the_owners_memory(
    job_store, job_pool
):
    memories = job_store.agent_memory
    job, fence = await _job(job_store)
    await memories.import_native_memories(**fence, memories=[_note("pm.md", "Use npm.")])
    [first] = await _pending(job_store)
    await _approve(job_store, first)
    notes = [_note("pm.md", "Use pnpm.")]
    await memories.import_native_memories(**fence, memories=notes)
    [second] = await _pending(job_store)
    written = await memories.add_memory("alice", _REPO, "Use pnpm")

    approved = await _approve(job_store, second)

    assert (approved["id"], approved["origin"]) == (written["id"], "manual")
    assert approved["source_job_ids"] == [job["id"]]
    scope = await memories.list_memories("alice", _REPO)
    assert [m["id"] for m in scope["memories"]] == [written["id"]]
    assert scope["pending"] == []
    # The version approved before gives way to the owner's memory, not to the deleted import.
    assert [m["id"] for m in scope["archived"]] == [first["id"]]
    assert (
        await job_pool.fetchval(
            "SELECT superseded_by FROM agent_memories WHERE id = $1", first["id"]
        )
        == written["id"]
    )
    # The note is not proposed again.
    assert await memories.import_native_memories(**fence, memories=notes) == _counts(known=1)


async def test_a_notes_new_version_leaves_the_memory_another_note_still_has(job_store, job_pool):
    memories = job_store.agent_memory
    _, fence = await _job(job_store)
    # One text in two notes: one memory, recorded under the first note's name.
    assert await memories.import_native_memories(
        **fence, memories=[_note("a.md", "Use pnpm."), _note("b.md", "Use pnpm.")]
    ) == _counts(imported=1, known=1)
    changed = [_note("b.md", "Use pnpm."), _note("a.md", "Use npm.")]
    # The first note changes while the other keeps the text. With the most
    # memories waiting, the new version waits too: nothing the turn's notes
    # stand for gives way.
    await _fill(job_pool, "native", PENDING_LIMIT - 1, status="pending")
    assert await memories.import_native_memories(**fence, memories=changed) == _counts(
        known=1, full=1
    )
    await memories.delete_memory("alice", "native-0", expected_version=0)
    assert await memories.import_native_memories(**fence, memories=changed) == _counts(
        known=1, imported=1
    )
    async with job_pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_memories WHERE id LIKE 'native-%'")
    assert sorted(m["content"] for m in await _pending(job_store)) == ["Use npm.", "Use pnpm."]
    # Its next version replaces its own last import, not the memory it shared.
    assert await memories.import_native_memories(
        **fence, memories=[_note("a.md", "Use bun.")]
    ) == _counts(replaced=1)
    assert sorted(m["content"] for m in await _pending(job_store)) == ["Use bun.", "Use pnpm."]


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
    assert await _pending(job_store) == [] and await _records(job_pool) == []


async def test_only_the_jobs_own_agents_notes_are_imported(job_store, job_pool):
    # Notes labelled Claude Code's, sent for a Codex chat, are never imported.
    memories = job_store.agent_memory
    notes = [_note("pnpm.md", "Use pnpm.")]
    _, fence = await _job(job_store, runtime="codex")
    assert await memories.import_native_memories(**fence, memories=notes) == {
        "state": "wrong_runtime"
    }
    assert await memories.import_native_memories(
        **{**fence, "runtime": "codex"}, memories=notes
    ) == {"state": "wrong_runtime"}
    # A stale lease is still a lost lease first.
    stale = {**fence, "lease_generation": fence["lease_generation"] + 1}
    assert await memories.import_native_memories(**stale, memories=notes) is None
    assert await _pending(job_store) == [] and await _records(job_pool) == []


async def _fill(pool, origin: str, count: int = ACTIVE_LIMIT, *, status: str = "active") -> None:
    """``count`` memories of the repository, the first the least recently used."""
    async with pool.acquire() as conn:
        for n in range(count):
            await conn.execute(
                "INSERT INTO agent_memories (id, user_id, repo, content, description, origin, "
                "status, created_at, updated_at) VALUES ($1, 'alice', $2, $3, $3, $4, $6, "
                "NOW() - make_interval(mins => $5), NOW() - make_interval(mins => $5))",
                f"{origin}-{n}",
                _REPO,
                f"Rule {n}",
                origin,
                count - n + 60,
                status,
            )


async def test_an_import_waits_outside_the_limit_and_approving_it_makes_room(job_store, job_pool):
    memories = job_store.agent_memory
    _, fence = await _job(job_store)
    notes = [_note("pnpm.md", "Use pnpm.")]
    # A scope full of the owner's memories still takes the note, waiting.
    await _fill(job_pool, "manual")
    assert await memories.import_native_memories(**fence, memories=notes) == _counts(imported=1)
    [pending] = await _pending(job_store)
    # Approving it never takes the place of a memory the owner wrote.
    with pytest.raises(AgentMemoryFull):
        await _approve(job_store, pending)
    scope = await memories.list_memories("alice", _REPO)
    assert (len(scope["memories"]), len(scope["pending"]), scope["archived"]) == (
        ACTIVE_LIMIT,
        1,
        [],
    )
    # It takes the room of the least recently used memory an agent saved.
    async with job_pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_memories WHERE origin = 'manual'")
    await _fill(job_pool, "agent")
    await _approve(job_store, pending)
    scope = await memories.list_memories("alice", _REPO)
    assert [m["id"] for m in scope["archived"]] == ["agent-0"]
    assert len(scope["memories"]) == ACTIVE_LIMIT


async def test_at_most_the_pending_limit_waits_for_approval(job_store, job_pool):
    memories = job_store.agent_memory
    _, fence = await _job(job_store)
    await _fill(job_pool, "native", PENDING_LIMIT - 2, status="pending")
    notes = [_note(f"n{n}.md", f"Use tool {n}.") for n in range(4)]
    # Room for two: the others wait, unrecorded, for a later turn.
    assert await memories.import_native_memories(**fence, memories=notes) == _counts(
        imported=2, full=2
    )
    assert await memories.import_native_memories(**fence, memories=notes) == _counts(
        known=2, full=2
    )
    assert len(await _pending(job_store)) == PENDING_LIMIT
    # Approving or removing a waiting memory makes room for another.
    await memories.approve_memory("alice", "native-0", expected_version=0)
    assert await memories.import_native_memories(**fence, memories=notes) == _counts(
        known=2, imported=1, full=1
    )


async def test_a_memory_added_to_a_full_scope_archives_an_imported_one_first(job_store, job_pool):
    memories = job_store.agent_memory
    _, fence = await _job(job_store)
    await _fill(job_pool, "agent", ACTIVE_LIMIT - 1)
    await memories.import_native_memories(**fence, memories=[_note("pnpm.md", "Use pnpm.")])
    imported = await _approve(job_store, (await _pending(job_store))[0])
    # The imported memory is the most recently used, and still goes first.
    await memories.add_memory("alice", _REPO, "Run make check.")
    scope = await memories.list_memories("alice", _REPO)
    assert [m["id"] for m in scope["archived"]] == [imported["id"]]
    assert sum(m["origin"] == "agent" for m in scope["memories"]) == ACTIVE_LIMIT - 1


async def test_each_repository_keeps_the_import_records_it_was_sent_last(
    job_store, job_pool, monkeypatch
):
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
    assert len(await _pending(job_store)) == 5


async def test_a_record_its_notes_still_send_is_never_trimmed(job_store, job_pool, monkeypatch):
    monkeypatch.setattr(memory_store, "IMPORT_RECORD_LIMIT", 3)
    memories = job_store.agent_memory
    _, keeper = await _job(job_store)
    _, other = await _job(job_store)
    pnpm = [_note("pnpm.md", "Use pnpm.")]
    await memories.import_native_memories(**keeper, memories=pnpm)
    [removed] = await _pending(job_store)
    await memories.delete_memory("alice", removed["id"], expected_version=removed["version"])
    await memories.import_native_memories(
        **other, memories=[_note("a.md", "Use tabs."), _note("b.md", "Use ruff.")]
    )
    # The chat still holds the note: its next turn, moments later, sends it again.
    assert await memories.import_native_memories(**keeper, memories=pnpm) == _counts(known=1)
    await memories.import_native_memories(**other, memories=[_note("c.md", "Use mypy.")])
    assert sorted(r["name"] for r in await _records(job_pool)) == ["b.md", "c.md", "pnpm.md"]
    # So the memory the owner removed stays removed.
    assert await memories.import_native_memories(**keeper, memories=pnpm) == _counts(known=1)
    assert "Use pnpm." not in [m["content"] for m in await _pending(job_store)]


async def test_every_repository_whose_owner_has_not_chosen_imports_after_the_upgrade(
    upgrade_store: Storage,
):
    config = db_config()
    downgrade_to(config, "0151_native_memory_imports")
    conn = await asyncpg.connect(**config)
    try:
        # Under 0151 importing was off until turned on, and its default was FALSE.
        await conn.execute(
            "INSERT INTO agent_memory_settings (user_id, repo, enabled) "
            "VALUES ('alice', '', FALSE), ('alice', 'owner/api', TRUE)"
        )
        await conn.execute(
            "INSERT INTO agent_memory_settings (user_id, repo, enabled, native_import) "
            "VALUES ('alice', 'owner/web', TRUE, TRUE)"
        )
    finally:
        await conn.close()
    apply_migrations(config, "0152_native_import_default")
    memories = upgrade_store.agent_memory
    assert await memories.native_import_enabled("alice", "owner/api") is True
    assert await memories.native_import_enabled("alice", "owner/web") is True
    assert await memories.native_import_enabled("alice", None) is False
    await memories.set_native_import("alice", "owner/docs", False)
    conn = await asyncpg.connect(**config)
    try:
        rows = await conn.fetch(
            "SELECT repo, native_import FROM agent_memory_settings ORDER BY repo"
        )
        assert [tuple(row) for row in rows] == [
            ("", None),
            ("owner/api", None),
            ("owner/docs", False),
            ("owner/web", True),
        ]
    finally:
        await conn.close()
    # The downgrade turns off what no owner chose, and keeps the owners' choices.
    downgrade_to(config, "0151_native_memory_imports")
    conn = await asyncpg.connect(**config)
    try:
        rows = await conn.fetch(
            "SELECT repo, native_import FROM agent_memory_settings ORDER BY repo"
        )
        assert [tuple(row) for row in rows] == [
            ("", False),
            ("owner/api", False),
            ("owner/docs", False),
            ("owner/web", True),
        ]
        await conn.execute(
            "INSERT INTO agent_memory_settings (user_id, repo, enabled) "
            "VALUES ('bob', 'owner/api', TRUE)"
        )
        assert (
            await conn.fetchval(
                "SELECT native_import FROM agent_memory_settings WHERE user_id = 'bob'"
            )
            is False
        )
        with pytest.raises(asyncpg.NotNullViolationError):
            await conn.execute(
                "INSERT INTO agent_memory_settings (user_id, repo, enabled, native_import) "
                "VALUES ('bob', 'owner/web', TRUE, NULL)"
            )
    finally:
        await conn.close()
    apply_migrations(config)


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
    downgrade_to(config, "0150_mcp_catalog_entry_rows")
    conn = await asyncpg.connect(**config)
    try:
        assert await conn.fetchval("SELECT origin FROM agent_memories") == "agent"
        assert await conn.fetchval("SELECT to_regclass('agent_native_memory_imports')") is None
        assert not await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
            "WHERE table_name = 'agent_memory_settings' AND column_name = 'native_import')"
        )
    finally:
        await conn.close()
    apply_migrations(config)


async def test_the_upgrade_holds_every_active_imported_memory_for_approval(
    upgrade_store: Storage,
):
    config = db_config()
    downgrade_to(config, "0160_side_chat_threads")
    conn = await asyncpg.connect(**config)
    try:
        await conn.execute(
            "INSERT INTO agent_memories (id, user_id, repo, content, description, origin) "
            "VALUES ('native-1', 'alice', $1, 'Use pnpm.', 'Use pnpm.', 'native'), "
            "('agent-1', 'alice', $1, 'Use tabs.', 'Use tabs.', 'agent')",
            _REPO,
        )
    finally:
        await conn.close()
    apply_migrations(config, "0161_pending_native_memories")
    scope = await upgrade_store.agent_memory.list_memories("alice", _REPO)
    assert [(m["id"], m["version"]) for m in scope["pending"]] == [("native-1", 1)]
    assert [m["id"] for m in scope["memories"]] == ["agent-1"]
    # The downgrade archives what still waits: the owner can restore it.
    downgrade_to(config, "0160_side_chat_threads")
    conn = await asyncpg.connect(**config)
    try:
        rows = await conn.fetch("SELECT id, status FROM agent_memories ORDER BY id")
        assert [tuple(row) for row in rows] == [("agent-1", "active"), ("native-1", "archived")]
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute("UPDATE agent_memories SET status = 'pending', archived_at = NULL")
    finally:
        await conn.close()
    apply_migrations(config)
