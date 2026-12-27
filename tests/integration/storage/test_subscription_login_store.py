"""Real PostgreSQL behaviour of owners' kept vendor sign-ins.

A chat's copy replaces the owner's kept sign-in only from the base it names:
none (its own new sign-in), or the one stored now. Only the attempt holding a
subscription job's live lease is heard, or, for a sign-in just made in a
chat's Terminal, the chat's owner; a forgotten sign-in leaves a tombstone no
base but none replaces; and a copy a row held before, given again, changes
nothing.
"""

from __future__ import annotations

import time

import asyncpg
import pytest
from tests.support.agent_jobs import claim_job, create_job
from tests.support.model_connections import OTHER_OWNER_ID, OWNER_ID, admit_owner

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_FIRST, _SECOND, _THIRD = "a" * 64, "b" * 64, "c" * 64


async def _running_turn(store, *, owner=OWNER_ID, runtime="codex", source=None) -> dict:
    """One claimed turn of ``owner`` on ``runtime``'s subscription, or on ``source``."""
    await admit_owner(store, owner)
    job = await create_job(
        store,
        user_id=owner,
        runtime=runtime,
        model="model-a",
        model_connection_id=source or f"sub_{runtime}",
    )
    claim = await claim_job(store, worker_id=f"worker-{job['id']}", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job["id"]
    return claim


async def _keep(
    store, claim, *, digest, base, runtime="codex", ciphertext=None, signed_in_at=None
) -> str:
    """``base`` ``None`` is a new sign-in, made now unless ``signed_in_at`` says otherwise."""
    if base is None and signed_in_at is None:
        signed_in_at = int(time.time()) + 5  # Never later than the database's own clock.
    return await store.subscription_logins.keep_login(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        runtime=runtime,
        ciphertext=ciphertext or f"ciphertext-{digest[0]}",
        digest=digest,
        base_digest=base,
        signed_in_at=signed_in_at,
    )


async def test_a_chat_keeps_its_owners_sign_in_from_the_base_it_names(job_store):
    claim = await _running_turn(job_store)
    logins = job_store.subscription_logins
    assert await logins.kept_login(user_id=OWNER_ID, runtime="codex") is None
    # A chat's own new sign-in: nothing kept yet.
    assert await _keep(job_store, claim, digest=_FIRST, base=None) == "kept"
    row = await logins.kept_login(user_id=OWNER_ID, runtime="codex")
    assert (row["login_ciphertext"], row["login_digest"]) == ("ciphertext-a", _FIRST)
    # A refresh of the kept one replaces it.
    assert await _keep(job_store, claim, digest=_SECOND, base=_FIRST) == "kept"
    # One based on a version another chat has since replaced does not.
    assert await _keep(job_store, claim, digest=_THIRD, base=_FIRST) == "conflict"
    row = await logins.kept_login(user_id=OWNER_ID, runtime="codex")
    assert row["login_digest"] == _SECOND
    # An owner's new sign-in in a chat wins whatever is kept.
    assert await _keep(job_store, claim, digest=_THIRD, base=None) == "kept"
    assert (await logins.kept_login(user_id=OWNER_ID, runtime="codex"))["login_digest"] == _THIRD


async def test_only_the_lease_holding_attempt_of_a_subscription_turn_is_heard(job_store):
    claim = await _running_turn(job_store)
    stale = {**claim, "lease_generation": claim["lease_generation"] + 1}
    assert await _keep(job_store, stale, digest=_FIRST, base=None) == "lease_lost"
    assert await _keep(job_store, {**claim, "id": "ajob_other"}, digest=_FIRST, base=None) == (
        "lease_lost"
    )
    # A job on another agent's subscription, or on a model connection, keeps nothing.
    assert await _keep(job_store, claim, digest=_FIRST, base=None, runtime="grok") == (
        "not_subscription"
    )
    keyed = await _running_turn(job_store, owner=OTHER_OWNER_ID, source="mconn_" + "0" * 32)
    assert await _keep(job_store, keyed, digest=_FIRST, base=None) == "not_subscription"
    assert await job_store.subscription_logins.kept_login(user_id=OWNER_ID, runtime="codex") is None


async def test_a_forgotten_sign_in_is_replaced_only_by_a_new_one(job_store):
    claim = await _running_turn(job_store)
    logins = job_store.subscription_logins
    assert await _keep(job_store, claim, digest=_FIRST, base=None) == "kept"
    # Which agent, and nothing of the sign-in itself.
    assert await logins.list_kept_logins(user_id=OWNER_ID) == [{"runtime": "codex"}]
    assert await logins.forget_login(user_id=OWNER_ID, runtime="codex") is True
    assert await logins.forget_login(user_id=OWNER_ID, runtime="codex") is False
    row = await logins.kept_login(user_id=OWNER_ID, runtime="codex")
    assert (row["login_ciphertext"], row["login_digest"]) == (None, None)
    assert await logins.list_kept_logins(user_id=OWNER_ID) == []
    # A chat whose login descends from the forgotten one keeps nothing again.
    assert await _keep(job_store, claim, digest=_SECOND, base=_FIRST) == "conflict"
    # A sign-in the owner makes after forgetting is kept.
    assert await _keep(job_store, claim, digest=_THIRD, base=None) == "kept"
    assert (await logins.kept_login(user_id=OWNER_ID, runtime="codex"))["login_digest"] == _THIRD


async def test_each_owner_and_agent_has_its_own(job_store):
    mine = await _running_turn(job_store)
    theirs = await _running_turn(job_store, owner=OTHER_OWNER_ID)
    grok = await _running_turn(job_store, runtime="grok")
    assert await _keep(job_store, mine, digest=_FIRST, base=None) == "kept"
    assert await _keep(job_store, theirs, digest=_SECOND, base=None) == "kept"
    assert await _keep(job_store, grok, digest=_THIRD, base=None, runtime="grok") == "kept"
    logins = job_store.subscription_logins
    assert [row["runtime"] for row in await logins.list_kept_logins(user_id=OWNER_ID)] == [
        "codex",
        "grok",
    ]
    # Nobody else's base reaches another owner's row.
    assert (await logins.kept_login(user_id=OTHER_OWNER_ID, runtime="codex"))[
        "login_digest"
    ] == _SECOND
    # Forgetting one owner's sign-in leaves the other owner's and agent's.
    assert await logins.forget_login(user_id=OWNER_ID, runtime="codex") is True
    row = await logins.kept_login(user_id=OWNER_ID, runtime="codex")
    assert (row["login_ciphertext"], row["login_digest"]) == (None, None)
    assert (await logins.kept_login(user_id=OTHER_OWNER_ID, runtime="codex"))[
        "login_digest"
    ] == _SECOND
    assert (await logins.kept_login(user_id=OWNER_ID, runtime="grok"))["login_digest"] == _THIRD


async def test_a_copy_held_before_changes_nothing_when_a_chat_gives_it_again(job_store):
    claim = await _running_turn(job_store)
    logins = job_store.subscription_logins
    assert await _keep(job_store, claim, digest=_FIRST, base=None) == "kept"
    # The kept one again, from a chat whose marker was not written, or after a
    # key change: stored again, under the current key.
    again = await _keep(job_store, claim, digest=_FIRST, base=None, ciphertext="re-encrypted")
    assert again == "kept"
    row = await logins.kept_login(user_id=OWNER_ID, runtime="codex")
    assert (row["login_ciphertext"], row["login_digest"]) == ("re-encrypted", _FIRST)
    # Refreshed since: the older copy, given again with no base, is answered
    # kept, so that its chat marks it, and replaces nothing.
    assert await _keep(job_store, claim, digest=_SECOND, base=_FIRST) == "kept"
    assert await _keep(job_store, claim, digest=_FIRST, base=None) == "kept"
    assert (await logins.kept_login(user_id=OWNER_ID, runtime="codex"))["login_digest"] == _SECOND
    # Forgotten: neither copy given again brings it back.
    assert await logins.forget_login(user_id=OWNER_ID, runtime="codex") is True
    for digest in (_FIRST, _SECOND):
        assert await _keep(job_store, claim, digest=digest, base=None) == "kept"
        row = await logins.kept_login(user_id=OWNER_ID, runtime="codex")
        assert (row["login_ciphertext"], row["login_digest"]) == (None, None)
    # A sign-in made since is kept.
    assert await _keep(job_store, claim, digest=_THIRD, base=None) == "kept"
    assert (await logins.kept_login(user_id=OWNER_ID, runtime="codex"))["login_digest"] == _THIRD


async def test_a_sign_in_given_late_gives_way_to_what_its_owner_did_after_it(job_store):
    claim = await _running_turn(job_store)
    logins = job_store.subscription_logins
    long_ago = 1_700_000_000
    assert await _keep(job_store, claim, digest=_FIRST, base=None, signed_in_at=long_ago) == "kept"
    row = await logins.kept_login(user_id=OWNER_ID, runtime="codex")
    assert int(row["signed_in_at"].timestamp()) == long_ago
    # A refresh is no sign-in: one made in a chat after the first, and given only now, wins.
    assert await _keep(job_store, claim, digest=_SECOND, base=_FIRST) == "kept"
    row = await logins.kept_login(user_id=OWNER_ID, runtime="codex")
    assert int(row["signed_in_at"].timestamp()) == long_ago
    third = {"digest": _THIRD, "base": None, "signed_in_at": long_ago + 10}
    assert await _keep(job_store, claim, **third) == "kept"
    # One made before it does not, refreshed since or not. It is remembered, so its chat drops it.
    late, refreshed = "d" * 64, "e" * 64
    older = {"base": late, "signed_in_at": long_ago + 5}
    assert await _keep(job_store, claim, digest=refreshed, **older) == "conflict"
    row = await logins.kept_login(user_id=OWNER_ID, runtime="codex")
    assert (row["login_digest"], row["previous_digests"][0]) == (_THIRD, late)
    # Nor does it undo a Forget made after it.
    assert await logins.forget_login(user_id=OWNER_ID, runtime="codex") is True
    again = {"base": None, "signed_in_at": long_ago + 20}
    assert await _keep(job_store, claim, digest="f" * 64, **again) == "conflict"
    row = await logins.kept_login(user_id=OWNER_ID, runtime="codex")
    assert (row["login_digest"], row["previous_digests"][0]) == (None, "f" * 64)


async def test_a_new_sign_in_given_again_is_known_by_the_file_it_was_first_sent_as(job_store):
    claim = await _running_turn(job_store)
    now = int(time.time())
    assert await _keep(job_store, claim, digest=_FIRST, base=None) == "kept"
    # It never arrived: it is a new sign-in still, refreshed meanwhile or not.
    sent = {"base": _SECOND, "signed_in_at": now + 5}
    assert await _keep(job_store, claim, digest=_THIRD, **sent) == "kept"
    # It had arrived, and was replaced since: the refresh of it changes nothing.
    sent = {"base": _FIRST, "signed_in_at": now + 5}
    assert await _keep(job_store, claim, digest="d" * 64, **sent) == "conflict"
    row = await job_store.subscription_logins.kept_login(user_id=OWNER_ID, runtime="codex")
    assert row["login_digest"] == _THIRD


async def test_a_row_remembers_only_its_latest_copies(job_store, job_pool):
    claim = await _running_turn(job_store)
    digests = [f"{index:064x}" for index in range(40)]
    for digest in digests:
        assert await _keep(job_store, claim, digest=digest, base=None) == "kept"
    async with job_pool.acquire() as conn:
        remembered = await conn.fetchval(
            "SELECT previous_digests FROM agent_subscription_logins "
            "WHERE user_id = $1 AND runtime = 'codex'",
            OWNER_ID,
        )
    # Newest first, at most 32, never the one kept now.
    assert remembered == digests[-2::-1][:32]


async def test_the_table_refuses_a_half_forgotten_row(job_pool):
    async with job_pool.acquire() as conn:
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO agent_subscription_logins (user_id, runtime, login_ciphertext) "
                "VALUES ($1, 'codex', 'ciphertext')",
                OWNER_ID,
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO agent_subscription_logins (user_id, runtime, login_ciphertext, "
                "login_digest) VALUES ($1, 'codex', 'ciphertext', 'not-a-digest')",
                OWNER_ID,
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO agent_subscription_logins (user_id, runtime, previous_digests) "
                "VALUES ($1, 'codex', $2)",
                OWNER_ID,
                ["a" * 64] * 33,
            )


async def _keep_owner(store, job_id, *, digest, owner=OWNER_ID, runtime="codex") -> str:
    return await store.subscription_logins.keep_owner_login(
        user_id=owner,
        job_id=job_id,
        runtime=runtime,
        ciphertext=f"ciphertext-{digest[0]}",
        digest=digest,
        signed_in_at=int(time.time()) + 5,
    )


async def test_a_terminal_sign_in_is_kept_for_its_owner_as_a_new_one(job_store):
    claim = await _running_turn(job_store)
    logins = job_store.subscription_logins
    # Heard only from the job's own owner, with no lease: none is held.
    assert await _keep_owner(job_store, claim["id"], digest=_FIRST, owner=OTHER_OWNER_ID) == (
        "lease_lost"
    )
    assert await _keep_owner(job_store, "ajob_missing", digest=_FIRST) == "lease_lost"
    assert await _keep_owner(job_store, claim["id"], digest=_FIRST, runtime="grok") == (
        "not_subscription"
    )
    assert await logins.kept_login(user_id=OWNER_ID, runtime="codex") is None
    assert await _keep_owner(job_store, claim["id"], digest=_FIRST) == "kept"
    # The latest sign-in wins over a refresh another chat gave meanwhile.
    assert await _keep(job_store, claim, digest=_SECOND, base=_FIRST) == "kept"
    assert await _keep_owner(job_store, claim["id"], digest=_THIRD) == "kept"
    assert (await logins.kept_login(user_id=OWNER_ID, runtime="codex"))["login_digest"] == _THIRD
    # And over a Forget: a new sign-in is kept again.
    assert await logins.forget_login(user_id=OWNER_ID, runtime="codex") is True
    assert await _keep_owner(job_store, claim["id"], digest="d" * 64) == "kept"
    # A copy held before, taken again, changes nothing.
    assert await _keep_owner(job_store, claim["id"], digest=_SECOND) == "kept"
    assert (await logins.kept_login(user_id=OWNER_ID, runtime="codex"))["login_digest"] == "d" * 64


async def test_a_pre_task_sign_in_without_a_job_is_kept_for_its_owner(job_store):
    logins = job_store.subscription_logins
    assert await _keep_owner(job_store, None, digest=_FIRST, runtime="grok") == "kept"
    row = await logins.kept_login(user_id=OWNER_ID, runtime="grok")
    assert row is not None and row["login_digest"] == _FIRST
    # Replacing after Forget works directly without a chat job.
    assert await logins.forget_login(user_id=OWNER_ID, runtime="grok") is True
    assert await _keep_owner(job_store, None, digest=_SECOND, runtime="grok") == "kept"
    row = await logins.kept_login(user_id=OWNER_ID, runtime="grok")
    assert row is not None and row["login_digest"] == _SECOND
