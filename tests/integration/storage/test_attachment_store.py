"""Real Postgres quotas, ownership, claiming, and lifetime for uploads."""

from __future__ import annotations

import pytest
from tests.support.agent_jobs import (
    claim_job as _claim,
    create_job as _create_job,
    expire_attempt as _expire_attempt,
)
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import ARCHIVE_HOST, claim_on_host, settled_stopped_group
from tests.support.uploads import thread_uploads

from cloud_agent.attachments import models
from cloud_agent.attachments.models import (
    MAX_ATTACHMENT_FILE_BYTES,
    AttachmentError,
    AttachmentLeaseLost,
)
from cloud_agent.attachments.selection import resolve_attachments
from cloud_agent.storage.repositories import attachments as attachment_repository
from cloud_agent_shared.git.source_archive import build_upload_archive

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def stage(store, path="notes.md", *, user_id="user-1", content=b"hello"):
    return await store.attachments.create_attachment(
        user_id=user_id, path=path, content=content, content_type="text/plain"
    )


async def test_uploads_are_scoped_to_their_owner(job_store):
    mine = await stage(job_store)
    assert (
        await job_store.attachments.select_attachments(
            user_id="user-2", attachment_ids=[mine["id"]]
        )
        == []
    )
    assert not await job_store.attachments.delete_attachment(
        user_id="user-2", attachment_id=mine["id"]
    )
    assert await job_store.attachments.delete_attachment(user_id="user-1", attachment_id=mine["id"])


async def test_an_oversized_file_is_refused_by_the_store_as_well(job_store):
    with pytest.raises(AttachmentError):
        await stage(job_store, content=b"x" * (MAX_ATTACHMENT_FILE_BYTES + 1))
    with pytest.raises(AttachmentError):
        await stage(job_store, content=b"")


async def test_the_staging_quota_counts_bytes_not_only_files(job_store, monkeypatch):
    # Four files at the per-file limit fit the total; a fifth does not.
    monkeypatch.setattr(attachment_repository, "attachment_max_file_bytes", lambda: 5)
    monkeypatch.setattr(attachment_repository, "attachment_max_total_bytes", lambda: 20)
    for index in range(4):
        await stage(job_store, f"{index}.bin", content=b"x" * 5)
    with pytest.raises(AttachmentError, match="no more than 20 bytes"):
        await stage(job_store, "5.bin", content=b"x" * 5)


async def test_attached_uploads_still_count_toward_what_an_owner_may_keep(job_store, monkeypatch):
    """Staging, then attaching, then staging again must not grow storage without end.

    The staging quota only sees unclaimed rows, and attached bytes stay until
    the conversation is deleted, so a loop of upload-and-submit (cancelling
    each task straight away costs nothing) was otherwise unbounded.
    """
    monkeypatch.setattr(attachment_repository, "attachment_max_user_bytes", lambda: 10)
    kept = await stage(job_store, "first.bin", content=b"x" * 6)
    await _create_job(job_store, attachments=await manifest(job_store, kept))

    with pytest.raises(AttachmentError, match="Delete conversations you no longer need"):
        await stage(job_store, "second.bin", content=b"y" * 5)
    # Up to the ceiling is still fine, and another owner is not affected.
    await stage(job_store, "second.bin", content=b"y" * 4)
    await stage(job_store, "theirs.bin", user_id="user-2", content=b"z" * 10)


async def test_creating_a_job_binds_its_uploads_and_frees_the_staging_quota(job_pool, job_store):
    staged = await stage(job_store)
    # A staged upload reports its size, never its bytes, and belongs to no job yet.
    assert staged["size_bytes"] == 5
    assert "content" not in staged
    assert staged["job_id"] is None
    manifest = await resolve_attachments(
        job_store.attachments, user_id="user-1", attachment_ids=[staged["id"]]
    )
    job = await _create_job(job_store, attachments=manifest)

    # Bound to the turn, so it is no longer selectable for another one.
    assert (
        await job_store.attachments.select_attachments(
            user_id="user-1", attachment_ids=[staged["id"]]
        )
        == []
    )
    rows = await thread_uploads(job_pool, thread_id=job["thread_id"])
    assert [row["path"] for row in rows] == ["notes.md"]
    assert await job_store.attachments.count_thread_attachments(thread_id=job["thread_id"]) == 1
    assert job["attachments"] == [
        {"id": staged["id"], "path": "notes.md", "size_bytes": 5, "content_type": "text/plain"}
    ]
    # A second submission that resolved the same uploads must not take them too.
    with pytest.raises(AttachmentError):
        await _create_job(job_store, attachments=manifest)


async def test_a_follow_ups_uploads_join_the_same_conversation(job_pool, job_store):
    first = await stage(job_store, "one.md")
    job = await _create_job(
        job_store,
        attachments=await resolve_attachments(
            job_store.attachments, user_id="user-1", attachment_ids=[first["id"]]
        ),
    )
    second = await stage(job_store, "two.md")
    await append_follow_up(
        job_pool,
        parent_job_id=job["id"],
        user_id="user-1",
        prompt="and now this",
        attachments=await resolve_attachments(
            job_store.attachments, user_id="user-1", attachment_ids=[second["id"]]
        ),
    )
    rows = await thread_uploads(job_pool, thread_id=job["thread_id"])
    assert [row["path"] for row in rows] == ["one.md", "two.md"]


async def manifest(store, *uploads):
    """The manifest a submission naming ``uploads`` resolves to."""
    return await resolve_attachments(
        store.attachments, user_id="user-1", attachment_ids=[upload["id"] for upload in uploads]
    )


async def attach(pool, store, job, *uploads):
    """A follow-up in ``job``'s conversation that attaches ``uploads``."""
    return await append_follow_up(
        pool,
        parent_job_id=job["id"],
        user_id="user-1",
        prompt="and now these",
        attachments=await manifest(store, *uploads),
    )


async def test_a_file_attached_again_replaces_the_earlier_one_in_the_sandbox(job_pool, job_store):
    """An edited ``report.csv`` sent again: the host gets one file, the newer one.

    The host rebuilds ``/uploads`` from exactly the worker listing and refuses
    an archive that names a path twice, so listing both failed that turn's
    import, and every later turn on a fresh container failed the same way.
    """
    first = await stage(job_store, "report.csv", content=b"v1")
    job = await _create_job(job_store, attachments=await manifest(job_store, first))
    second = await stage(job_store, "report.csv", content=b"v2")
    assert await attach(job_pool, job_store, job, second) is not None

    rows = await thread_uploads(job_pool, thread_id=job["thread_id"])
    assert [(row["id"], row["path"]) for row in rows] == [(second["id"], "report.csv")]
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    fence = {
        "job_id": job["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    files = []
    for row in await job_store.attachments.list_worker_attachments(**fence):
        found = await job_store.attachments.read_worker_attachment(**fence, attachment_id=row["id"])
        assert found is not None
        files.append(found[:2])
    assert files == [("report.csv", b"v2")]
    build_upload_archive(files)


async def test_the_turn_that_attached_a_file_last_wins_not_the_newest_upload(job_pool, job_store):
    """A file staged early can still be the one the newest turn attaches."""
    attached_last = await stage(job_store, "report.csv", content=b"attached by turn two")
    attached_first = await stage(job_store, "report.csv", content=b"attached by turn one")
    job = await _create_job(job_store, attachments=await manifest(job_store, attached_first))
    await attach(job_pool, job_store, job, attached_last)

    rows = await thread_uploads(job_pool, thread_id=job["thread_id"])
    assert [row["id"] for row in rows] == [attached_last["id"]]


@pytest.mark.parametrize(("earlier", "later"), [("docs", "docs/a.md"), ("docs/a.md", "docs")])
async def test_a_later_turn_cannot_turn_a_file_into_a_folder_or_back(
    job_store, job_pool, earlier, later
):
    """A retained sandbox cannot swap one for the other, so the turn is refused.

    Refused by the claim, inside the transaction that would create the turn:
    no turn is written, and the upload stays staged for the owner to rename.
    """
    first = await stage(job_store, earlier)
    job = await _create_job(job_store, attachments=await manifest(job_store, first))
    second = await stage(job_store, later)
    with pytest.raises(AttachmentError, match="docs cannot be both a file and a folder"):
        await attach(job_pool, job_store, job, second)

    async with job_pool.acquire() as conn:
        turns = await conn.fetchval(
            "SELECT count(*) FROM agent_jobs WHERE thread_id = $1", job["thread_id"]
        )
    assert turns == 1
    staged = await job_store.attachments.select_attachments(
        user_id="user-1", attachment_ids=[second["id"]]
    )
    assert [row["id"] for row in staged] == [second["id"]]


async def test_a_conversation_cannot_attach_more_than_the_host_will_import(
    job_store, job_pool, monkeypatch
):
    """Each turn fits its own limit; the conversation's sum is bounded as well.

    The host imports every turn's files as one archive and refuses one over
    its limit, which failed that turn and every later one on a fresh
    container. A file attached again counts once, as it is imported once.
    """
    monkeypatch.setattr(models, "MAX_THREAD_ATTACHMENT_BYTES", 10)
    first = await stage(job_store, "a.bin", content=b"x" * 6)
    job = await _create_job(job_store, attachments=await manifest(job_store, first))
    # The same path, replaced: still six bytes in the sandbox.
    assert (
        await attach(job_pool, job_store, job, await stage(job_store, "a.bin", content=b"y" * 6))
        is not None
    )

    over = await stage(job_store, "b.bin", content=b"z" * 5)
    with pytest.raises(AttachmentError, match="must total no more than 10 bytes"):
        await attach(job_pool, job_store, job, over)

    async with job_pool.acquire() as conn:
        turns = await conn.fetchval(
            "SELECT count(*) FROM agent_jobs WHERE thread_id = $1", job["thread_id"]
        )
    assert turns == 2
    staged = await job_store.attachments.select_attachments(
        user_id="user-1", attachment_ids=[over["id"]]
    )
    assert [row["id"] for row in staged] == [over["id"]]


async def test_a_conversation_holds_a_bounded_number_of_files(job_pool, job_store, monkeypatch):
    monkeypatch.setattr(models, "MAX_THREAD_ATTACHMENT_FILES", 2)
    job = await _create_job(
        job_store,
        attachments=await manifest(
            job_store, await stage(job_store, "a.md"), await stage(job_store, "b.md")
        ),
    )
    with pytest.raises(AttachmentError, match="at most 2 uploaded files"):
        await attach(job_pool, job_store, job, await stage(job_store, "c.md"))


async def test_deleting_the_conversation_takes_its_uploads_with_it(job_store, job_pool):
    """The owner delete is a *soft* one, so the cascade alone is not enough.

    ``delete_sessions`` deliberately keeps the job, residency and sandbox
    ledgers, which means the foreign key's cascade never fires. Without an
    explicit delete the bytes would outlive the conversation forever, so that
    is what this asserts.
    """
    staged = await stage(job_store)
    job = await _create_job(
        job_store,
        attachments=await resolve_attachments(
            job_store.attachments, user_id="user-1", attachment_ids=[staged["id"]]
        ),
    )
    async with job_pool.acquire() as conn:
        # A settled turn: the state and the native turn number move together,
        # which is what ck_agent_jobs_succeeded_has_native_turn requires.
        await conn.execute(
            "UPDATE agent_jobs SET state = 'succeeded', native_turn_no = 1 WHERE thread_id = $1",
            job["thread_id"],
        )
        await conn.execute(
            "UPDATE agent_threads SET archived_at = NOW() WHERE id = $1", job["thread_id"]
        )
    result = await job_store.conversation_commands.delete_sessions(
        thread_ids=[job["thread_id"]], user_id="user-1"
    )
    assert "error" not in result, result

    async with job_pool.acquire() as conn:
        # The ledger survives; the owner's own bytes do not.
        assert await conn.fetchval("SELECT count(*) FROM agent_jobs WHERE id = $1", job["id"]) == 1
        remaining = await conn.fetchval(
            "SELECT count(*) FROM agent_job_attachments WHERE id = $1", staged["id"]
        )
    assert remaining == 0


async def test_a_hard_delete_of_the_job_row_still_cascades(job_store, job_pool):
    """The second path: nothing else has to remember to clean up after it."""
    staged = await stage(job_store)
    job = await _create_job(
        job_store,
        attachments=await resolve_attachments(
            job_store.attachments, user_id="user-1", attachment_ids=[staged["id"]]
        ),
    )
    async with job_pool.acquire() as conn:
        await conn.execute(
            "DELETE FROM agent_thread_messages WHERE thread_id = $1", job["thread_id"]
        )
        await conn.execute("DELETE FROM agent_jobs WHERE id = $1", job["id"])
        remaining = await conn.fetchval(
            "SELECT count(*) FROM agent_job_attachments WHERE id = $1", staged["id"]
        )
    assert remaining == 0


async def test_uploads_no_task_ever_claimed_are_collected_and_release_quota(
    job_store, job_pool, monkeypatch
):
    monkeypatch.setattr(
        "cloud_agent.storage.repositories.attachments.attachment_max_files", lambda: 1
    )
    staged = await stage(job_store)
    with pytest.raises(AttachmentError, match="at most 1"):
        await stage(job_store, path="blocked.txt")
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_job_attachments SET created_at = NOW() - INTERVAL '23 hours' "
            "WHERE id = $1",
            staged["id"],
        )
    assert await job_store.attachments.purge_stale_staged(older_than_hours=24) == 0
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_job_attachments SET created_at = NOW() - INTERVAL '25 hours' "
            "WHERE id = $1",
            staged["id"],
        )
    assert await job_store.attachments.purge_stale_staged(older_than_hours=24) == 1
    assert (
        await job_store.attachments.select_attachments(
            user_id="user-1", attachment_ids=[staged["id"]]
        )
        == []
    )
    replacement = await stage(job_store, path="replacement.txt")
    assert replacement["path"] == "replacement.txt"


async def claimed_upload(store):
    """Bind an upload and claim it through the production enrollment contract."""
    upload = await stage(store, content=b"payload")
    job = await _create_job(
        store,
        attachments=await resolve_attachments(
            store.attachments, user_id="user-1", attachment_ids=[upload["id"]]
        ),
    )
    claim = await _claim(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    fence = {
        "job_id": job["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    return job, upload, fence


async def assert_worker_reads_rejected(store, fence, attachment_id):
    """Neither a manifest nor bytes remain readable after authority is lost."""
    with pytest.raises(AttachmentLeaseLost):
        await store.attachments.list_worker_attachments(**fence)
    with pytest.raises(AttachmentLeaseLost):
        await store.attachments.read_worker_attachment(**fence, attachment_id=attachment_id)


async def test_a_current_runner_can_restore_uploads_and_drain_without_losing_reads(job_store):
    """Draining refuses new claims while allowing the current turn to finish."""
    _job, upload, fence = await claimed_upload(job_store)
    assert await job_store.host_pool.set_host_status(host="runner-a", status="draining") == "ok"
    rows = await job_store.attachments.list_worker_attachments(**fence)
    assert [row["id"] for row in rows] == [upload["id"]]
    assert "content" not in rows[0]
    assert await job_store.attachments.read_worker_attachment(
        **fence, attachment_id=upload["id"]
    ) == (
        "notes.md",
        b"payload",
        "text/plain",
    )
    foreign = await stage(job_store, user_id="user-2", path="foreign.txt", content=b"private")
    assert (
        await job_store.attachments.read_worker_attachment(**fence, attachment_id=foreign["id"])
        is None
    )


async def test_a_current_runner_without_uploads_gets_an_empty_manifest(job_store):
    """An empty conversation differs from an unauthorized attempt."""
    job = await _create_job(job_store)
    claim = await _claim(job_store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None
    fence = {
        "job_id": job["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    assert await job_store.attachments.list_worker_attachments(**fence) == []
    assert await job_store.attachments.read_worker_attachment(**fence, attachment_id=123456) is None


async def test_a_finished_runner_cannot_read_later_conversation_uploads(job_store, job_pool):
    """A former turn's signed token must not expose uploads to later turns.

    The first turn succeeds in its sandbox on ``runner-a``, and the same host
    runs the follow-up that attaches ``later.txt``: only the token is old.
    """
    job, _group = await settled_stopped_group(job_pool, job_store)
    async with job_pool.acquire() as conn:
        first = await conn.fetchrow(
            "SELECT id, lease_generation FROM agent_attempts WHERE job_id = $1", job["id"]
        )
    finished = {
        "job_id": job["id"],
        "attempt_id": first["id"],
        "lease_generation": first["lease_generation"],
    }
    later = await stage(job_store, path="later.txt", content=b"later private upload")
    follow_up = await attach(job_pool, job_store, job, later)
    assert follow_up is not None and "error" not in follow_up, follow_up

    # The upload is the conversation's: the follow-up's live attempt reads it.
    claim = await claim_on_host(job_store, "runner-a", ARCHIVE_HOST)
    assert claim is not None and claim["id"] == follow_up["id"]
    live = {
        "job_id": follow_up["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    rows = await job_store.attachments.list_worker_attachments(**live)
    assert [row["id"] for row in rows] == [later["id"]]
    assert await job_store.attachments.read_worker_attachment(
        **live, attachment_id=later["id"]
    ) == ("later.txt", b"later private upload", "text/plain")

    await assert_worker_reads_rejected(job_store, finished, later["id"])


async def test_an_expired_runner_is_refused_before_the_reaper_runs(job_store, job_pool):
    """Token parsing and a still-running status cannot extend an expired lease."""
    _job, upload, fence = await claimed_upload(job_store)
    await _expire_attempt(job_pool, job_store, fence["attempt_id"])
    await assert_worker_reads_rejected(job_store, fence, upload["id"])


async def test_a_superseded_runner_is_refused_while_the_new_attempt_can_restore(
    job_store, job_pool
):
    """Retry recovery keeps thread-wide reads while rejecting the previous token."""
    job, upload, fence = await claimed_upload(job_store)
    await _expire_attempt(job_pool, job_store, fence["attempt_id"])
    await job_store.attempt_commands.reap_expired()
    replacement = await _claim(job_store, worker_id="w2", lease_ttl_seconds=60)
    assert replacement is not None
    current = {
        "job_id": job["id"],
        "attempt_id": replacement["attempt_id"],
        "lease_generation": replacement["lease_generation"],
    }
    assert current["attempt_id"] != fence["attempt_id"]
    await assert_worker_reads_rejected(job_store, fence, upload["id"])
    assert await job_store.attachments.read_worker_attachment(
        **current, attachment_id=upload["id"]
    ) == ("notes.md", b"payload", "text/plain")


@pytest.mark.parametrize("change", ["revoked", "disabled", "unassigned"])
async def test_a_live_attempt_does_not_outlast_its_host_authority(job_store, job_pool, change):
    """Even an unexpired current attempt needs an enrolled, authorized host."""
    _job, upload, fence = await claimed_upload(job_store)
    async with job_pool.acquire() as conn:
        if change == "revoked":
            await conn.execute(
                "UPDATE agent_runner_hosts SET credential_hash = NULL WHERE host = 'runner-a'"
            )
        elif change == "disabled":
            await conn.execute(
                "UPDATE agent_runner_hosts SET status = 'disabled' WHERE host = 'runner-a'"
            )
        else:
            await conn.execute(
                "UPDATE agent_attempts SET host_id = NULL WHERE id = $1", fence["attempt_id"]
            )
    await assert_worker_reads_rejected(job_store, fence, upload["id"])


@pytest.mark.parametrize("change", ["job", "generation", "current_attempt"])
async def test_the_worker_fence_must_match_every_current_claim_component(
    job_store, job_pool, change
):
    """A live attempt id alone grants no authority over another job or generation."""
    job, upload, fence = await claimed_upload(job_store)
    if change == "job":
        other = await _create_job(job_store)
        fence["job_id"] = other["id"]
    elif change == "generation":
        fence["lease_generation"] += 1
    else:
        async with job_pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_jobs SET current_attempt_id = NULL WHERE id = $1", job["id"]
            )
    await assert_worker_reads_rejected(job_store, fence, upload["id"])
