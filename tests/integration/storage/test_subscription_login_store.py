"""Real PostgreSQL behaviour of owners' kept vendor sign-ins.

A chat's copy replaces the owner's kept sign-in only from the base it names:
none (its own new sign-in), or the one stored now. Only the attempt holding a
subscription job's live lease is heard; a forgotten sign-in leaves a
tombstone no base but none replaces; turning keeping off forgets every row's
copy; and a copy a row held before, given again, changes nothing.
"""

from __future__ import annotations

import asyncio

import asyncpg
import pytest
import pytest_asyncio
from tests.support.agent_jobs import claim_job, create_job
from tests.support.model_connections import OTHER_OWNER_ID, OWNER_ID, admit_owner

from cloud_agent.domain.subscriptions import keep_key
from cloud_agent_shared.subscriptions import SUBSCRIPTION_VENDORS

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_FIRST, _SECOND, _THIRD = "a" * 64, "b" * 64, "c" * 64
_KEPT_AGENTS = [runtime for runtime, v in SUBSCRIPTION_VENDORS.items() if v.kept_login_file]


@pytest_asyncio.fixture(autouse=True)
async def _keeping_on(job_store):
    """The stored settings keep every keepable agent's sign-ins, as an administrator set."""
    await job_store.settings.seed_settings(dict.fromkeys(map(keep_key, _KEPT_AGENTS), True))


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


async def _keep(store, claim, *, digest, base, runtime="codex", ciphertext=None) -> str:
    return await store.subscription_logins.keep_login(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        runtime=runtime,
        ciphertext=ciphertext or f"ciphertext-{digest[0]}",
        digest=digest,
        base_digest=base,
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
    listed = await logins.list_kept_logins(user_id=OWNER_ID)
    assert [sorted(row) for row in listed] == [["runtime", "updated_at"]]
    assert listed[0]["runtime"] == "codex"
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


async def test_each_owner_and_agent_has_its_own_and_turning_keeping_off_forgets_them(job_store):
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
    assert await logins.forget_login(user_id=OWNER_ID, runtime="codex") is True
    assert await logins.purge_logins(runtimes=[]) == 0
    # Turning keeping off forgets each owner's sign-in, as Forget does: the
    # copies go, and each row stays a tombstone, so no chat's copy of one is
    # kept again once keeping is back on.
    assert await logins.purge_logins(runtimes=["codex"]) == 1
    for owner in (OWNER_ID, OTHER_OWNER_ID):
        row = await logins.kept_login(user_id=owner, runtime="codex")
        assert (row["login_ciphertext"], row["login_digest"]) == (None, None)
    assert await logins.purge_logins(runtimes=["codex"]) == 0
    assert await _keep(job_store, theirs, digest=_FIRST, base=_SECOND) == "conflict"
    assert await _keep(job_store, theirs, digest=_FIRST, base=None) == "kept"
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


async def test_a_copy_is_kept_only_while_the_stored_settings_keep_its_agents_sign_ins(
    job_store, job_pool
):
    claim = await _running_turn(job_store)
    logins = job_store.subscription_logins
    assert await _keep(job_store, claim, digest=_FIRST, base=None) == "kept"
    # Another replica turns keeping off and purges, while this process's
    # settings snapshot still says on: the stored settings decide.
    await job_store.settings.update_settings({keep_key("codex"): False})
    assert await logins.purge_logins(runtimes=["codex"]) == 1
    assert await _keep(job_store, claim, digest=_SECOND, base=None) == "off"
    row = await logins.kept_login(user_id=OWNER_ID, runtime="codex")
    assert (row["login_ciphertext"], row["login_digest"]) == (None, None)
    # Another agent's switch is its own.
    grok = await _running_turn(job_store, runtime="grok")
    assert await _keep(job_store, grok, digest=_THIRD, base=None, runtime="grok") == "kept"
    # No settings at all keep nothing.
    async with job_pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_settings")
    assert await _keep(job_store, grok, digest=_FIRST, base=None, runtime="grok") == "off"


async def test_a_keep_racing_a_save_that_turns_keeping_off_waits_for_it(job_store, job_pool):
    claim = await _running_turn(job_store)
    logins = job_store.subscription_logins
    async with job_pool.acquire() as conn:
        save = conn.transaction()
        await save.start()
        await conn.execute("SELECT 1 FROM agent_settings WHERE id = TRUE FOR UPDATE")
        await conn.execute(
            """UPDATE agent_settings SET "values" = "values" || jsonb_build_object($1::text, false)
            WHERE id = TRUE""",
            keep_key("codex"),
        )
        keep = asyncio.create_task(_keep(job_store, claim, digest=_FIRST, base=None))
        await asyncio.sleep(0.3)
        waited = not keep.done()
        await save.commit()
    # The keep waits for the save in flight, and then reads what it saved:
    # nothing is written after the purge that follows the save.
    assert await keep == "off"
    assert waited
    assert await logins.purge_logins(runtimes=["codex"]) == 0
    assert await logins.kept_login(user_id=OWNER_ID, runtime="codex") is None
