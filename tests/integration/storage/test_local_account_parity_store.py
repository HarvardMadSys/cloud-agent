"""Account parity against real Postgres: identities, deletion, browsers, codes, policy."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.db import live_session_account
from tests.support.held_claims import recorded
from tests.support.local_accounts import (
    LOCAL_SECRET,
    PASSWORD,
    act,
    finish_termination as _stopped,
    make_account,
    termination_open as _termination_open,
)

from cloud_agent.accounts import config, tokens
from cloud_agent.accounts.passwords import hash_password
from cloud_agent.domain.accounts import (
    AccountTransitionRefused,
    AccountVersionConflict,
    IdentifierTaken,
    SelfDeleteRefused,
    permissions_for,
)
from cloud_agent.ports.accounts import BrowserFull, BrowserState
from cloud_agent.storage._sql.accounts import local_access_ended

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ULID_A = "01ARZ3NDEKTSV4RRFFQ69G5FA1"
_ULID_B = "01ARZ3NDEKTSV4RRFFQ69G5FA2"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()


async def _session(storage: Storage, account_id: str, **proof: str):
    token = tokens.new_session_token()
    session_id = tokens.new_session_id()
    record = await storage.local_accounts.create_session(
        session_id=session_id,
        account_id=account_id,
        token_hash=tokens.session_hash(token),
        ttl_s=600,
        **proof,
    )
    return token, session_id, record


async def _hash(storage: Storage, account_id: str) -> str:
    stored = await storage.local_accounts.stored_password_hash(account_id)
    assert stored is not None
    return stored


async def test_an_account_missing_its_rows_has_no_access_in_every_gate(storage, pool):
    account_id = await make_account(storage, "gate@example.edu", admission="approved")
    gate = local_access_ended("$1")
    async with pool.acquire() as conn:
        assert not await conn.fetchval(f"SELECT {gate}", account_id)
        await conn.execute(
            "DELETE FROM agent_local_login_identities WHERE account_id = $1", account_id
        )
        assert await conn.fetchval(f"SELECT {gate}", account_id)
        assert not await conn.fetchval(
            "SELECT has_use FROM agent_local_account_access WHERE account_id = $1", account_id
        )
    record = await storage.local_accounts.get_account(account_id)
    assert record is not None and permissions_for(record) == []
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_local_admissions WHERE account_id = $1", account_id)
        # The view still has the account, and still denies it.
        assert await conn.fetchval(f"SELECT {gate}", account_id)


async def test_a_login_name_account_signs_in_without_any_email(storage, pool):
    accounts = storage.local_accounts
    password_hash = await hash_password(PASSWORD)
    assert await accounts.create_login_name_account(
        account_id=_ULID_A, login_name="operator", password_hash=password_hash, user_name="Ops"
    )
    assert not await accounts.create_login_name_account(
        account_id=_ULID_B, login_name="operator", password_hash=password_hash
    )
    login = await accounts.find_login("login_name", "operator")
    assert login is not None and login.account.identity_verified and login.account.email is None
    _token, _session_id, record = await _session(storage, _ULID_A, password_hash=password_hash)
    assert record is not None and record.label == "operator"
    async with pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT last_login_at IS NOT NULL FROM agent_local_accounts WHERE id = $1", _ULID_A
        )


async def test_a_phone_account_opens_sessions_only_with_its_own_number(storage):
    accounts = storage.local_accounts
    assert await accounts.create_phone_account(
        account_id=_ULID_A, phone="+8613800138000", user_name=None, tos_accepted=True, purpose=""
    )
    record = await accounts.get_account(_ULID_A)
    assert record is not None and record.identity_verified and not record.has_password
    assert record.admission_status == "pending"
    assert (await _session(storage, _ULID_A, phone="+8613800138001"))[2] is None
    assert (await _session(storage, _ULID_A, password_hash="$argon2id$guess"))[2] is None
    assert (await _session(storage, _ULID_A, phone="+8613800138000"))[2] is not None


async def test_two_accounts_racing_for_one_number_bind_it_once(storage):
    first = await make_account(storage, "first@example.edu")
    second = await make_account(storage, "second@example.edu")
    results = await asyncio.gather(
        storage.local_accounts.bind_phone(account_id=first, phone="+8613800138000"),
        storage.local_accounts.bind_phone(account_id=second, phone="+8613800138000"),
        return_exceptions=True,
    )
    assert sorted(type(result).__name__ for result in results) == ["IdentifierTaken", "bool"]
    owner = await storage.local_accounts.identifier_owner("phone", "+8613800138000")
    assert owner in (first, second)
    # A bound number is never replaced.
    assert not await storage.local_accounts.bind_phone(account_id=owner, phone="+8613800138009")


async def test_one_account_racing_to_bind_two_numbers_keeps_one(storage):
    """The binding locks the account and reads it afresh, and an account holds one number."""
    account_id = await make_account(storage, "racer@example.edu")
    numbers = ("+8613800138010", "+8613800138011")
    results = await asyncio.gather(
        *(
            storage.local_accounts.bind_phone(account_id=account_id, phone=number)
            for number in numbers
        )
    )
    assert sorted(results) == [False, True]
    owners = [await storage.local_accounts.identifier_owner("phone", number) for number in numbers]
    assert sorted(owners, key=lambda owner: owner is None) == [account_id, None]
    record = await storage.local_accounts.get_account(account_id)
    assert record is not None and record.phone == numbers[results.index(True)]


async def test_removing_a_number_frees_it_and_ends_every_other_session(storage, pool):
    accounts = storage.local_accounts
    account_id = await make_account(storage, "numbered@example.edu")
    assert await accounts.bind_phone(account_id=account_id, phone="+8613800138000")
    kept_token, kept_id, _ = await _session(
        storage, account_id, password_hash=await _hash(storage, account_id)
    )
    coded_token, _coded_id, _ = await _session(storage, account_id, phone="+8613800138000")
    before = await accounts.get_account(account_id)
    assert before is not None

    assert await accounts.remove_phone(account_id=account_id, keep_session_id=kept_id) == "removed"

    after = await accounts.get_account(account_id)
    assert after is not None and after.phone is None and after.version == before.version + 1
    assert await live_session_account(pool, tokens.session_hash(kept_token)) == account_id
    assert await live_session_account(pool, tokens.session_hash(coded_token)) is None
    assert await accounts.remove_phone(account_id=account_id, keep_session_id=None) == "not_bound"
    other = await make_account(storage, "next@example.edu")
    assert await accounts.bind_phone(account_id=other, phone="+8613800138000")


async def test_the_last_way_into_an_account_is_never_removed(storage):
    accounts = storage.local_accounts
    assert await accounts.create_phone_account(
        account_id=_ULID_A, phone="+8613800138000", user_name=None, tos_accepted=True, purpose=""
    )
    assert await accounts.remove_phone(account_id=_ULID_A, keep_session_id=None) == "last_method"
    # Linked to the provider as well, either way in may go, but not both.
    assert await accounts.link_provider(
        account_id=_ULID_A, subject="gateway-a", identity_key="https://gateway.example gateway-a"
    )
    assert await accounts.remove_phone(account_id=_ULID_A, keep_session_id=None) == "removed"
    assert await accounts.unlink_provider(account_id=_ULID_A, keep_session_id=None) == (
        "last_method"
    )
    suspended = await make_account(storage, "paused@example.edu")
    assert await accounts.bind_phone(account_id=suspended, phone="+8613800138001")
    await act(storage, suspended, "suspend")
    assert await accounts.remove_phone(account_id=suspended, keep_session_id=None) == (
        "unavailable"
    )


@pytest.mark.parametrize("purpose", ["unlink_provider", "remove_phone"])
async def test_a_code_confirming_the_removal_of_a_way_in_is_kept(storage, purpose):
    account_id = await make_account(storage, "removing@example.edu")
    challenge, retry = await _reserve(storage, purpose=purpose, account=account_id)
    assert retry == 0
    assert await storage.local_accounts.activate_phone_code(challenge)
    assert await _consume(storage, "123456", purpose=purpose, account=account_id)


async def _bind_token(storage: Storage, account_id: str, email: str) -> bytes:
    token_hash = tokens.email_token_hash(tokens.new_email_token())
    await storage.local_accounts.issue_email_token(
        account_id=account_id,
        purpose="bind_email",
        token_hash=token_hash,
        ttl_s=600,
        pending_email=email,
        pending_email_normalized=email.lower(),
    )
    return token_hash


async def test_a_binding_link_replaces_the_email_once_and_spends_old_reset_links(storage):
    account_id = await make_account(storage, "old@example.edu")
    reset_hash = tokens.email_token_hash(tokens.new_email_token())
    await storage.local_accounts.issue_email_token(
        account_id=account_id, purpose="reset_password", token_hash=reset_hash, ttl_s=600
    )
    token_hash = await _bind_token(storage, account_id, "New@Example.edu")
    before = await storage.local_accounts.get_account(account_id)
    binding = await storage.local_accounts.bind_email(token_hash=token_hash)
    assert binding is not None
    assert (binding.previous_email, binding.email) == ("old@example.edu", "New@Example.edu")
    after = await storage.local_accounts.get_account(account_id)
    assert after is not None and before is not None
    assert (after.email, after.email_verified, after.version) == (
        "New@Example.edu",
        True,
        before.version + 1,
    )
    assert await storage.local_accounts.bind_email(token_hash=token_hash) is None
    assert (
        await storage.local_accounts.reset_password(
            token_hash=reset_hash, password_hash="$argon2id$x"
        )
        is None
    )
    assert await storage.local_accounts.find_login("email", "old@example.edu") is None


async def test_a_binding_link_for_a_taken_address_changes_nothing_and_stays_usable(storage):
    account_id = await make_account(storage, "mine@example.edu")
    token_hash = await _bind_token(storage, account_id, "wanted@example.edu")
    other = await make_account(storage, "wanted@example.edu")
    with pytest.raises(IdentifierTaken):
        await storage.local_accounts.bind_email(token_hash=token_hash)
    record = await storage.local_accounts.get_account(account_id)
    assert record is not None and record.email == "mine@example.edu"
    await act(storage, other, "delete")
    await _stopped(storage, other)
    await storage.local_accounts.erase_account(
        account_id=other, actor_id="admin-token", actor_account_id=None, admin_ip="test"
    )
    assert await storage.local_accounts.bind_email(token_hash=token_hash) is not None


async def test_a_password_change_keeps_this_session_and_ends_every_other(storage, pool):
    account_id = await make_account(storage, "change@example.edu")
    current = await _hash(storage, account_id)
    kept_token, kept_id, _ = await _session(storage, account_id, password_hash=current)
    other_token, _other_id, _ = await _session(storage, account_id, password_hash=current)
    new_hash = await hash_password("Another1Horse")
    assert not await storage.local_accounts.change_password(
        account_id=account_id,
        expected_hash="$argon2id$stale",
        new_hash=new_hash,
        keep_session_id=kept_id,
    )
    assert await storage.local_accounts.change_password(
        account_id=account_id, expected_hash=current, new_hash=new_hash, keep_session_id=kept_id
    )
    assert await live_session_account(pool, tokens.session_hash(kept_token)) == account_id
    assert await live_session_account(pool, tokens.session_hash(other_token)) is None
    assert await _hash(storage, account_id) == new_hash


async def test_a_password_change_spends_a_pending_link_to_change_the_email(storage):
    """Whoever held the old password may have requested it to their own address."""
    account_id = await make_account(storage, "owner@example.edu")
    current = await _hash(storage, account_id)
    token_hash = await _bind_token(storage, account_id, "intruder@example.org")
    assert await storage.local_accounts.change_password(
        account_id=account_id,
        expected_hash=current,
        new_hash=await hash_password("Another1Horse"),
        keep_session_id=None,
    )
    assert await storage.local_accounts.bind_email(token_hash=token_hash) is None
    record = await storage.local_accounts.get_account(account_id)
    assert record is not None and record.email == "owner@example.edu"


async def test_a_phone_account_sets_its_first_password_once(storage):
    accounts = storage.local_accounts
    await accounts.create_phone_account(
        account_id=_ULID_A, phone="+8613800138000", user_name=None, tos_accepted=True, purpose=None
    )
    first = await hash_password(PASSWORD)
    assert await accounts.change_password(
        account_id=_ULID_A, expected_hash=None, new_hash=first, keep_session_id=None
    )
    assert not await accounts.change_password(
        account_id=_ULID_A, expected_hash=None, new_hash=first, keep_session_id=None
    )
    record = await accounts.get_account(_ULID_A)
    assert record is not None and record.has_password


async def test_a_losing_rehash_reports_that_it_lost(storage):
    account_id = await make_account(storage, "rehash@example.edu")
    current = await _hash(storage, account_id)
    first, second = "$argon2id$first", "$argon2id$second"
    outcomes = await asyncio.gather(
        storage.local_accounts.rehash_password(
            account_id=account_id, old_hash=current, new_hash=first
        ),
        storage.local_accounts.rehash_password(
            account_id=account_id, old_hash=current, new_hash=second
        ),
    )
    assert sorted(outcomes) == [False, True]
    assert await _hash(storage, account_id) == (first if outcomes[0] else second)


async def test_deleting_ends_sessions_browsers_and_links_and_opens_the_termination(storage, pool):
    account_id = await make_account(storage, "leaving@example.edu", admission="approved")
    current = await _hash(storage, account_id)
    token, session_id, _ = await _session(storage, account_id, password_hash=current)
    browser_token = tokens.new_browser_token()
    await storage.local_accounts.create_browser(
        browser_id="browser-1", token_hash=tokens.browser_hash(browser_token), ttl_s=600
    )
    assert await storage.local_accounts.attach_browser_account(
        browser_id="browser-1",
        account_id=account_id,
        session_id=session_id,
        max_accounts=5,
        new_token_hash=tokens.browser_hash(browser_token),
        ttl_s=600,
    )
    record = await storage.local_accounts.get_account(account_id)
    assert record is not None
    with pytest.raises(AccountVersionConflict):
        await storage.local_accounts.delete_own_account(
            account_id=account_id, expected_version=record.version - 1, admin_ip="test"
        )
    deleted = await storage.local_accounts.delete_own_account(
        account_id=account_id, expected_version=record.version, admin_ip="test"
    )
    assert (deleted.status, deleted.admission_status, deleted.deleted_at is not None) == (
        "deleted",
        "revoked",
        True,
    )
    assert await live_session_account(pool, tokens.session_hash(token)) is None
    browser = await storage.local_accounts.browser_state(tokens.browser_hash(browser_token))
    assert browser is not None and browser.accounts == [] and browser.active_account_id is None
    assert await _termination_open(storage, account_id)
    async with pool.acquire() as conn:
        action = await conn.fetchval(
            "SELECT action FROM agent_local_access_terminations WHERE account_id = $1",
            account_id,
        )
        audit = await conn.fetchval(
            "SELECT count(*) FROM agent_admin_audit_log "
            "WHERE action = 'agent.local_account.self_delete' AND target_user_id = $1",
            account_id,
        )
    assert (action, audit) == ("delete", 1)
    assert (await _session(storage, account_id, password_hash=current))[2] is None


async def test_an_administrator_cannot_delete_their_own_account(storage):
    admin = await make_account(storage, "admin@example.edu", admission="approved", admin=True)
    record = await storage.local_accounts.get_account(admin)
    assert record is not None
    with pytest.raises(SelfDeleteRefused):
        await storage.local_accounts.delete_own_account(
            account_id=admin, expected_version=record.version, admin_ip="test"
        )


async def test_resume_waits_for_the_cleanup_and_restores_sign_in_only(storage, pool):
    account_id = await make_account(storage, "back@example.edu", admission="approved")
    await act(storage, account_id, "delete")
    with pytest.raises(AccountTransitionRefused) as waiting:
        await act(storage, account_id, "resume")
    assert waiting.value.code == "access_cleanup_pending"
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_access_terminations SET completed_at = NOW() WHERE account_id = $1",
            account_id,
        )
    resumed = (await act(storage, account_id, "resume")).account
    assert (resumed.status, resumed.admission_status, resumed.deleted_at) == (
        "active",
        "revoked",
        None,
    )
    assert permissions_for(resumed) == []


async def test_erasing_waits_while_a_turn_of_the_account_is_still_queued(storage, pool):
    account_id = await make_account(storage, "busy@example.edu", admission="approved")
    await storage.conversation_commands.create_job(
        user_id=account_id,
        repo=None,
        task_prompt="p",
        runtime="codex",
        model="m",
        environment_selection={},
    )
    await act(storage, account_id, "delete")
    async with pool.acquire() as conn:
        # As if the pass had acknowledged everything but the queued turn.
        await conn.execute(
            "UPDATE agent_local_access_terminations SET completed_at = NOW() WHERE account_id = $1",
            account_id,
        )
    with pytest.raises(AccountTransitionRefused) as busy:
        await storage.local_accounts.erase_account(
            account_id=account_id, actor_id="admin-token", actor_account_id=None, admin_ip="t"
        )
    assert busy.value.code == "erase_blocked"


async def _browser_with(storage: Storage, count: int) -> tuple[str, list[str]]:
    token = tokens.new_browser_token()
    await storage.local_accounts.create_browser(
        browser_id="browser-cap", token_hash=tokens.browser_hash(token), ttl_s=600
    )
    accounts = []
    for index in range(count):
        account_id = await make_account(storage, f"member{index}@example.edu")
        _t, session_id, _ = await _session(
            storage, account_id, password_hash=await _hash(storage, account_id)
        )
        new_token = tokens.new_browser_token()
        assert await storage.local_accounts.attach_browser_account(
            browser_id="browser-cap",
            account_id=account_id,
            session_id=session_id,
            max_accounts=5,
            new_token_hash=tokens.browser_hash(new_token),
            ttl_s=600,
        )
        token = new_token
        accounts.append(account_id)
    return token, accounts


async def test_a_browser_holds_five_accounts_and_rotates_its_cookie_on_each(storage):
    token, members = await _browser_with(storage, 5)
    state = await storage.local_accounts.browser_state(tokens.browser_hash(token))
    assert state is not None
    assert [m.account.id for m in state.accounts] == members
    assert state.active_account_id == members[-1]
    extra = await make_account(storage, "sixth@example.edu")
    _t, session_id, _ = await _session(storage, extra, password_hash=await _hash(storage, extra))
    with pytest.raises(BrowserFull):
        await storage.local_accounts.attach_browser_account(
            browser_id="browser-cap",
            account_id=extra,
            session_id=session_id,
            max_accounts=5,
            new_token_hash=b"x" * 32,
            ttl_s=600,
        )
    # Signing an account in again takes its own place.
    _t, again, _ = await _session(
        storage, members[0], password_hash=await _hash(storage, members[0])
    )
    assert await storage.local_accounts.attach_browser_account(
        browser_id="browser-cap",
        account_id=members[0],
        session_id=again,
        max_accounts=5,
        new_token_hash=tokens.browser_hash(token),
        ttl_s=600,
    )


async def test_a_browser_is_read_in_one_statement_whatever_it_holds(storage):
    """Every request with a session cookie reads it; an empty browser is still a browser."""
    token, members = await _browser_with(storage, 2)
    empty = tokens.new_browser_token()
    await storage.local_accounts.create_browser(
        browser_id="browser-empty", token_hash=tokens.browser_hash(empty), ttl_s=600
    )
    captured: list[Any] = []
    async with recorded(captured) as counted:
        read = counted.local_accounts.browser_state

        async def statements(cookie: str) -> tuple[Any, int]:
            captured.clear()
            state = await read(tokens.browser_hash(cookie))
            await asyncio.sleep(0)  # The logger hears each statement just after it.
            return state, len([entry for entry in captured if "browser" in entry.query])

        full, full_count = await statements(token)
        none, none_count = await statements(empty)
        unknown, unknown_count = await statements(tokens.new_browser_token())
    assert [member.account.id for member in full.accounts] == members
    assert (full.id, full.active_account_id) == ("browser-cap", members[-1])
    assert none == BrowserState(id="browser-empty", active_account_id=None, accounts=[])
    assert unknown is None
    assert (full_count, none_count, unknown_count) == (1, 1, 1)


async def test_reading_a_browser_reads_its_own_accounts_and_no_others(storage, pool):
    """Joined freely, the planner read every account on every signed-in request."""
    token, _members = await _browser_with(storage, 2)
    captured: list[Any] = []
    async with recorded(captured) as counted:
        await counted.local_accounts.browser_state(tokens.browser_hash(token))
        await asyncio.sleep(0)  # The logger hears each statement just after it.
    [read] = [entry for entry in captured if "browser" in entry.query]

    def most_rows(node: dict[str, Any]) -> int:
        here = node["Actual Rows"] + node.get("Rows Removed by Filter", 0)
        return int(max([here, *(most_rows(child) for child in node.get("Plans", []))]))

    async with pool.acquire() as conn:
        # Rolled back, the statistics included.
        transaction = conn.transaction()
        await transaction.start()
        try:
            await conn.execute(
                """
                WITH made AS (
                    INSERT INTO agent_local_accounts (id)
                    SELECT lpad(n::text, 26, '0') FROM generate_series(1, 3000) n RETURNING id
                ), admitted AS (
                    INSERT INTO agent_local_admissions (account_id) SELECT id FROM made
                )
                INSERT INTO agent_local_login_identities
                    (account_id, kind, value, value_normalized, verified_at, verified_by)
                SELECT id, 'email', id || '@example.edu', id || '@example.edu', NOW(), 'link'
                FROM made
                """
            )
            await conn.execute(
                "ANALYZE agent_local_accounts, agent_local_admissions, agent_local_login_identities"
            )
            explained = await conn.fetchval(
                f"EXPLAIN (ANALYZE, FORMAT JSON) {read.query}", *read.args
            )
        finally:
            await transaction.rollback()
    [plan] = json.loads(explained)
    assert most_rows(plan["Plan"]) < 100


async def test_switching_and_signing_out_keep_the_browser_consistent(storage):
    token, members = await _browser_with(storage, 2)
    accounts = storage.local_accounts
    browser = await accounts.browser_state(tokens.browser_hash(token))
    assert browser is not None
    assert await accounts.set_browser_active(browser_id=browser.id, account_id=members[0])
    assert not await accounts.set_browser_active(browser_id=browser.id, account_id=_ULID_A)
    assert await accounts.detach_browser_account(browser_id=browser.id, account_id=members[0]) == 1
    state = await accounts.browser_state(tokens.browser_hash(token))
    assert state is not None and state.active_account_id is None
    assert [m.account.id for m in state.accounts] == [members[1]]
    assert await accounts.detach_browser_account(browser_id=browser.id, account_id=members[1]) == 0
    assert await accounts.browser_state(tokens.browser_hash(token)) is None


async def test_signing_a_browser_out_of_everything_ends_every_session(storage, pool):
    token, members = await _browser_with(storage, 3)
    browser = await storage.local_accounts.browser_state(tokens.browser_hash(token))
    assert browser is not None
    await storage.local_accounts.revoke_browser(browser_id=browser.id)
    assert await storage.local_accounts.browser_state(tokens.browser_hash(token)) is None
    async with pool.acquire() as conn:
        live = await conn.fetchval(
            "SELECT count(*) FROM agent_local_sessions "
            "WHERE id = ANY($1::text[]) AND revoked_at IS NULL",
            [member.session_id for member in browser.accounts],
        )
    assert (len(browser.accounts), live) == (len(members), 0)


async def _reserve(
    storage: Storage, *, purpose="login", account=None, code="123456", cool=60, limits=()
):
    phone = "+8613800138000"
    challenge = tokens.new_session_id()
    retry = await storage.local_accounts.reserve_phone_code(
        phone_hash=tokens.phone_hash(phone),
        purpose=purpose,
        account_id=account,
        challenge_id=challenge,
        code_hash=tokens.phone_code_hash(phone, purpose, account, code),
        expire_s=300,
        cooldown_s=cool,
        limits=limits,
    )
    return challenge, retry


async def _consume(storage: Storage, code: str, *, purpose="login", account=None, attempts=5):
    phone = "+8613800138000"
    return await storage.local_accounts.consume_phone_code(
        phone_hash=tokens.phone_hash(phone),
        purpose=purpose,
        account_id=account,
        code_hash=tokens.phone_code_hash(phone, purpose, account, code),
        max_attempts=attempts,
    )


async def test_a_code_works_only_once_activated_and_only_once(storage):
    challenge, retry = await _reserve(storage)
    assert retry == 0
    assert not await _consume(storage, "123456")
    assert await storage.local_accounts.activate_phone_code(challenge)
    assert await _consume(storage, "123456")
    assert not await _consume(storage, "123456")


async def test_wrong_checks_use_up_the_code(storage):
    challenge, _ = await _reserve(storage)
    await storage.local_accounts.activate_phone_code(challenge)
    assert not await _consume(storage, "000000", attempts=2)
    assert not await _consume(storage, "000001", attempts=2)
    assert not await _consume(storage, "123456", attempts=2)


async def test_concurrent_checks_of_one_code_admit_one(storage):
    challenge, _ = await _reserve(storage)
    await storage.local_accounts.activate_phone_code(challenge)
    results = await asyncio.gather(*(_consume(storage, "123456") for _ in range(5)))
    assert results.count(True) == 1


async def test_a_number_cools_down_across_purposes_and_a_deleted_owner_is_refused(storage):
    _challenge, first = await _reserve(storage, purpose="signup")
    _challenge, second = await _reserve(storage, purpose="login")
    assert first == 0 and second is not None and second > 0
    account_id = await make_account(storage, "coded@example.edu")
    await act(storage, account_id, "delete")
    _challenge, refused = await _reserve(storage, purpose="bind", account=account_id, cool=0)
    assert refused is None


async def test_concurrent_requests_never_exceed_a_numbers_send_limits(storage, pool):
    hour, day = ("phone_send", 10**7, 3), ("phone_send_day", 10**8, 5)
    results = await asyncio.gather(
        *(_reserve(storage, cool=0, limits=(hour, day)) for _ in range(6))
    )
    waits = [wait for _challenge, wait in results]
    assert waits.count(0) == 3 and all(wait >= 0 for wait in waits)
    async with pool.acquire() as conn:
        counted = await conn.fetchval(
            "SELECT hits FROM agent_local_auth_rate_limits WHERE bucket = 'phone_send_day'"
        )
    # What the hour refused uses up nothing of the day.
    assert counted == 3


async def test_a_new_code_replaces_the_open_one(storage):
    old, _ = await _reserve(storage, code="111111", cool=0)
    await storage.local_accounts.activate_phone_code(old)
    new, _ = await _reserve(storage, code="222222", cool=0)
    assert not await storage.local_accounts.activate_phone_code(old)
    await storage.local_accounts.activate_phone_code(new)
    assert not await _consume(storage, "111111")
    assert await _consume(storage, "222222")


async def test_sign_in_events_are_recorded_and_purged_by_account_or_age(storage, pool):
    account_id = await make_account(storage, "events@example.edu")
    for outcome in ("failure", "success"):
        await storage.local_accounts.record_login_event(
            account_id=account_id,
            method="password",
            identifier="events@example.edu",
            outcome=outcome,
            failure_reason="invalid_password" if outcome == "failure" else None,
            ip="203.0.113.1",
            user_agent="test",
        )
    await storage.local_accounts.record_login_event(
        account_id=None,
        method="password",
        identifier="raw:nobody",
        outcome="failure",
        failure_reason="user_not_found",
        ip="203.0.113.1",
        user_agent=None,
    )
    events = await storage.local_accounts.login_events(account_id=account_id, limit=10)
    assert [event["outcome"] for event in events] == ["success", "failure"]
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_login_events SET created_at = NOW() - INTERVAL '40 days' "
            "WHERE account_id IS NULL"
        )
    assert await storage.local_accounts.purge_login_events(older_than_days=30) == 1
    assert await storage.local_accounts.purge_login_events(account_id=account_id) == 2


async def test_a_wildcard_matches_subdomains_only(storage):
    accounts = storage.local_accounts
    assert await accounts.signup_domain_policy("lab.example.edu") == (True, False)
    assert await accounts.add_signup_domain(
        domain="example.edu", is_wildcard=True, actor_id="admin-token", admin_ip="t"
    )
    assert not await accounts.add_signup_domain(
        domain="example.edu", is_wildcard=True, actor_id="admin-token", admin_ip="t"
    )
    assert await accounts.signup_domain_policy("lab.example.edu") == (False, True)
    assert await accounts.signup_domain_policy("example.edu") == (False, False)
    assert await accounts.signup_domain_policy("badexample.edu") == (False, False)
    await accounts.add_signup_domain(
        domain="harvard.edu", is_wildcard=False, actor_id="admin-token", admin_ip="t"
    )
    assert await accounts.signup_domain_policy("harvard.edu") == (False, True)
    assert await accounts.remove_signup_domain(
        domain="harvard.edu", is_wildcard=False, actor_id="admin-token", admin_ip="t"
    )
    assert [row.domain for row in await accounts.list_signup_domains()] == ["example.edu"]


async def test_setup_creates_exactly_one_administrator(storage, pool):
    accounts = storage.local_accounts
    code = await accounts.setup_code("AAAA-BBBB-CCCC")
    assert code == "AAAA-BBBB-CCCC"
    assert await accounts.setup_code("DDDD-EEEE-FFFF") == code
    password_hash = await hash_password(PASSWORD)

    async def attempt(account_id: str, name: str):
        return await accounts.complete_setup(
            account_id=account_id,
            login_name=name,
            password_hash=password_hash,
            user_name=None,
            admin_ip="t",
        )

    results = await asyncio.gather(attempt(_ULID_A, "first"), attempt(_ULID_B, "second"))
    created = [result for result in results if result is not None]
    assert len(created) == 1
    admin = created[0]
    assert permissions_for(admin) == ["agent.use", "agent.admin"]
    assert await accounts.setup_code("GGGG-HHHH-JJJJ") is None


async def test_a_deployment_with_an_administrator_is_already_set_up(storage):
    await make_account(storage, "existing@example.edu", admission="approved", admin=True)
    assert await storage.local_accounts.setup_code("AAAA-BBBB-CCCC") is None


async def test_a_signed_up_account_does_not_close_setup(storage):
    await make_account(storage, "stranger@example.edu")
    assert await storage.local_accounts.setup_code("AAAA-BBBB-CCCC") == "AAAA-BBBB-CCCC"


async def test_search_finds_identifiers_names_and_id_prefixes(storage):
    named = await make_account(storage, "Searchable@Example.edu")
    await storage.local_accounts.create_login_name_account(
        account_id=_ULID_A,
        login_name="ops-lead",
        password_hash=await hash_password(PASSWORD),
        user_name="Grace Hopper",
    )
    accounts = storage.local_accounts

    async def found(query: str) -> list[str]:
        records, total = await accounts.list_accounts(
            admission_status=None, limit=10, offset=0, query=query
        )
        assert total == len(records)
        return [record.id for record in records]

    assert await found("searchable@") == [named]
    assert await found("OPS-") == [_ULID_A]
    assert await found("hopper") == [_ULID_A]
    assert await found(_ULID_A[:10]) == [_ULID_A]
    assert await found("100%") == []
    counts = await accounts.account_counts()
    assert counts["all"] == 2 and counts["status:active"] == 2


async def test_withdrawn_access_is_counted_apart_from_suspension_and_deletion(storage):
    """Admin → Users: suspending or deleting withdraws approved access too, so access
    withdrawn from an account still active has a count of its own."""
    withdrawn = await make_account(storage, "withdrawn@example.edu", admission="approved")
    suspended = await make_account(storage, "suspended@example.edu", admission="approved")
    await make_account(storage, "approved@example.edu", admission="approved")
    await act(storage, withdrawn, "revoke")
    await act(storage, suspended, "suspend")
    counts = await storage.local_accounts.account_counts()
    assert counts["admission:revoked"] == 2
    assert counts["admission:revoked,status:active"] == 1
    assert counts["admission:revoked,status:suspended"] == 1
    assert counts["admission:approved,status:active"] == 1
    assert counts["status:active"] == 2 and counts["all"] == 3


async def test_last_activity_is_the_latest_sign_in_turn_or_audited_change(storage, pool):
    """Admin → Users → Last active: what an account did, not only when it last signed in."""
    accounts = storage.local_accounts
    lead = await make_account(storage, "lead@example.edu", admission="approved", admin=True)
    member = await make_account(storage, "member@example.edu", admission="approved")
    owner = await make_account(storage, "owner@example.edu", admission="approved")
    idle = await make_account(storage, "idle@example.edu", admission="pending")
    # Changes made with the deployment's admin token are nobody's activity.
    assert await accounts.last_activity([lead, member, owner, idle]) == {}
    assert await accounts.last_activity([]) == {}

    async def sql(statement: str, *args: Any) -> Any:
        async with pool.acquire() as conn:
            return await conn.fetchval(statement, *args)

    # A change the administrator made, recorded in the audit log as theirs, a
    # day after they last signed in.
    await act(storage, idle, "approve", actor_id=f"admin:{lead}", actor_account_id=lead)
    changed = await sql(
        "SELECT max(created_at) FROM agent_admin_audit_log WHERE actor_id = $1", f"admin:{lead}"
    )
    signed_in = changed - timedelta(days=1)
    await sql("UPDATE agent_local_accounts SET last_login_at = $2 WHERE id = $1", lead, signed_in)
    # A change an account made to itself.
    await accounts.record_account_audit(
        action="agent.local_account.password_set",
        actor_id=f"self:{owner}",
        admin_ip="test",
        account_id=owner,
        details={},
    )
    own = await sql(
        "SELECT max(created_at) FROM agent_admin_audit_log WHERE actor_id = $1", f"self:{owner}"
    )
    # A turn the member started, then one a goal started on its own after it.
    job = await storage.conversation_commands.create_job(
        user_id=member,
        repo=None,
        task_prompt="p",
        runtime="codex",
        model="m",
        environment_selection={},
    )
    started = await sql("SELECT created_at FROM agent_jobs WHERE id = $1", job["id"])
    goal = await storage.conversation_commands.create_job(
        user_id=member,
        repo=None,
        task_prompt="g",
        runtime="codex",
        model="m",
        environment_selection={},
    )
    await sql(
        "UPDATE agent_jobs SET turn_source = 'goal', created_at = $2 WHERE id = $1",
        goal["id"],
        started + timedelta(hours=1),
    )
    assert await accounts.last_activity([lead, member, owner, idle]) == {
        lead: changed,
        member: started,
        owner: own,
    }
    # The latest of the three wins.
    later = changed + timedelta(days=1)
    await sql("UPDATE agent_local_accounts SET last_login_at = $2 WHERE id = $1", lead, later)
    assert await accounts.last_activity([lead]) == {lead: later}


async def test_an_application_names_the_other_accounts_that_have_its_name(storage, pool):
    """Admin → Users → review: an applicant giving the name of someone already here,
    an administrator first, is shown with how each of them signs in."""
    accounts = storage.local_accounts
    member = await make_account(storage, "member@example.edu", admission="approved")
    lead = await make_account(storage, "lead@example.edu", admission="approved", admin=True)
    await accounts.create_login_name_account(
        account_id=_ULID_A,
        login_name="grace-ops",
        password_hash=await hash_password(PASSWORD),
        user_name="Grace Hopper",
    )
    later = await make_account(storage, "later@example.edu")
    applicant = await make_account(storage, "applicant@example.net", admission="pending")
    other = await make_account(storage, "other@example.net", admission="pending")
    unnamed = await make_account(storage, "unnamed@example.net", admission="pending")

    async def name(account_id: str, user_name: str) -> None:
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_local_accounts SET user_name = $2 WHERE id = $1",
                account_id,
                user_name,
            )

    await name(member, "Grace Hopper")
    await name(lead, "grace hopper")
    await name(later, "GRACE\tHOPPER")
    # Case and white space do not tell two names apart.
    await name(applicant, " Grace  Hopper ")
    await name(other, "Grace Hopper Jr")

    found = await accounts.same_name_accounts([applicant, other, unnamed])

    # Administrators first, then the oldest; the total counts those not named too.
    assert found == {
        applicant: {
            "total": 4,
            "accounts": [
                {"id": lead, "label": "lead@example.edu", "is_admin": True},
                {"id": member, "label": "member@example.edu", "is_admin": False},
                {"id": _ULID_A, "label": "grace-ops", "is_admin": False},
            ],
        }
    }
    # The account asked about is never its own namesake.
    assert (await accounts.same_name_accounts([member]))[member]["total"] == 4
    assert await accounts.same_name_accounts([]) == {}


async def test_people_search_finds_every_account_with_the_same_name(storage, pool):
    """Admin → Users → review: when more accounts share an applicant's name than
    the review names, it links to a People search for that name. The search
    compares names as the count does, so it lists every account counted
    whatever the spaces in either name."""
    accounts = storage.local_accounts
    single = await make_account(storage, "single@example.edu")
    tabbed = await make_account(storage, "tabbed@example.edu")
    applicant = await make_account(storage, "applicant@example.net", admission="pending")
    another = await make_account(storage, "another@example.edu")

    for account_id, user_name in (
        (single, "Grace Hopper"),
        (tabbed, "GRACE\tHOPPER"),
        (applicant, "Grace  Hopper"),
        (another, "Grace Hopkins"),
    ):
        async with pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_local_accounts SET user_name = $2 WHERE id = $1",
                account_id,
                user_name,
            )

    async def found(query: str) -> set[str]:
        records, total = await accounts.list_accounts(
            admission_status=None, limit=10, offset=0, query=query
        )
        assert total == len(records)
        return {record.id for record in records}

    assert (await accounts.same_name_accounts([applicant]))[applicant]["total"] == 2
    # The review searches for the name as the applicant gave it.
    assert await found("Grace  Hopper") == {single, tabbed, applicant}
    assert await found("grace hopper") == {single, tabbed, applicant}
    assert await found("grace hop") == {single, tabbed, applicant, another}


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("login_name", "unverified-name"),
        ("phone", "+8613800138000"),
        ("login_name", "has@sign"),
        ("email", "Upper@Example.edu"),
    ],
)
async def test_the_database_refuses_an_identity_no_flow_may_write(storage, pool, kind, value):
    account_id = await make_account(storage, "holder@example.edu")
    async with pool.acquire() as conn:
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO agent_local_login_identities (account_id, kind, value, "
                "value_normalized) VALUES ($1, $2, $3, $3)",
                account_id,
                kind,
                value,
            )


async def _finished_owner(storage: Storage, pool, email: str) -> tuple[str, str]:
    """An approved account with one finished turn in a temporary chat."""
    account_id = await make_account(storage, email, admission="approved")
    job = await storage.conversation_commands.create_job(
        user_id=account_id,
        repo=None,
        task_prompt="p",
        runtime="codex",
        model="m",
        environment_selection={},
    )
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", job["id"])
    return account_id, job["id"]


async def test_erasing_removes_the_agent_data_frees_the_identifiers_and_fences_the_owner(
    storage, pool, monkeypatch
):
    """B2: every Agent row goes, the encrypted provider key with it, the identifiers are
    free again, and the tombstone fences any later write of the erased owner."""
    from tests.support.model_connections import use_test_cipher, verified_connection

    from cloud_agent.domain.model_connections import ModelConnectionAccessEnded

    use_test_cipher(monkeypatch)
    account_id, _job = await _finished_owner(storage, pool, "erase-all@example.edu")
    _other, other_job = await _finished_owner(storage, pool, "keeps@example.edu")
    connection = await verified_connection(storage, account_id)
    async with pool.acquire() as conn:
        assert await conn.fetchval(
            "SELECT api_key_ciphertext IS NOT NULL FROM agent_model_connections WHERE id = $1",
            connection["id"],
        )

    async def erase():
        return await storage.local_accounts.erase_account(
            account_id=account_id, actor_id="admin-token", actor_account_id=None, admin_ip="t"
        )

    with pytest.raises(AccountTransitionRefused) as active:
        await erase()
    assert active.value.code == "erase_blocked"
    await act(storage, account_id, "delete")
    with pytest.raises(AccountTransitionRefused):
        # Its termination is still open: nothing proves its work has stopped.
        await erase()
    await _stopped(storage, account_id)
    result = await erase()
    erased = result.account
    assert (erased.email, erased.erased_at is not None, erased.has_password) == (None, True, False)
    assert result.deleted.get("agent_jobs") == 1 and result.deleted.get("agent_threads") == 1
    assert result.deleted.get("agent_model_connections") == 1
    async with pool.acquire() as conn:
        assert not await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM agent_model_connections WHERE id = $1)",
            connection["id"],
        )
        # The tombstone is what fences: every owner gate reads no Agent use.
        assert await conn.fetchval(f"SELECT {local_access_ended('$1')}", account_id)
        tables = await conn.fetch(
            "SELECT table_name FROM information_schema.columns WHERE table_schema = "
            "current_schema() AND column_name = 'user_id' AND left(table_name, 6) = 'agent_'"
        )
        for row in tables:
            left = await conn.fetchval(
                f'SELECT count(*) FROM "{row["table_name"]}" WHERE user_id = $1', account_id
            )
            assert left == 0, row["table_name"]
        assert await conn.fetchval("SELECT count(*) FROM agent_jobs WHERE id = $1", other_job) == 1
        audit = await conn.fetch(
            "SELECT action, subject_label FROM agent_admin_audit_log "
            "WHERE target_user_id = $1 ORDER BY id",
            account_id,
        )
    # The trail keeps every row about the account, names included: who decided
    # what about it is still answerable after it is gone.
    actions = [row["action"] for row in audit]
    assert "agent.local_account.delete" in actions
    assert actions[-1] == "agent.local_account.erase"
    assert {row["subject_label"] for row in audit} == {"erase-all@example.edu"}
    with pytest.raises(ModelConnectionAccessEnded):
        await verified_connection(storage, account_id, name="Late write")
    with pytest.raises(AccountTransitionRefused):
        await act(storage, account_id, "resume")
    assert await storage.local_accounts.identifier_owner("email", "erase-all@example.edu") is None
    await make_account(storage, "erase-all@example.edu")


async def test_erasing_refuses_while_a_sandbox_of_the_account_still_exists(storage, pool):
    account_id, _job = await _finished_owner(storage, pool, "sandboxed@example.edu")
    async with pool.acquire() as conn:
        thread_id = await conn.fetchval(
            "SELECT id FROM agent_threads WHERE user_id = $1", account_id
        )
        await conn.execute(
            """INSERT INTO agent_sandboxes
               (id, user_id, origin_thread_id, host, container_id, container_name,
                runtime_id, execution_profile, memory_limit, cpu_limit, disk_limit_mib,
                state, created_at, last_activity_at, updated_at)
               VALUES ('sandbox-erase', $1, $2, 'runner-one', 'container-erase',
                       'agent-erase', 'codex', 'untrusted-kata-v1', '4g', 2, 10240,
                       'stopped', NOW(), NOW(), NOW())""",
            account_id,
            thread_id,
        )
    await act(storage, account_id, "delete")
    await _stopped(storage, account_id)
    with pytest.raises(AccountTransitionRefused) as blocked:
        await storage.local_accounts.erase_account(
            account_id=account_id, actor_id="admin-token", actor_account_id=None, admin_ip="t"
        )
    assert blocked.value.code == "erase_blocked" and "sandbox" in str(blocked.value)
    record = await storage.local_accounts.get_account(account_id)
    assert record is not None and record.erased_at is None and record.email


async def test_erasing_never_touches_another_owners_row(storage, pool):
    """A row of the account referenced by another owner's row blocks the whole erasure."""
    from cloud_agent.storage._sql.local_erasure import ErasureBlocked, erase_owner_rows

    owner, _job = await _finished_owner(storage, pool, "shared@example.edu")
    other = await make_account(storage, "borrower@example.edu")
    async with pool.acquire() as conn:
        transaction = conn.transaction()
        await transaction.start()
        try:
            # A table of some later feature: another owner's row pointing at ours.
            await conn.execute(
                "CREATE TABLE agent_tmp_borrow (user_id TEXT NOT NULL, "
                "job_id TEXT REFERENCES agent_jobs (id))"
            )
            await conn.execute(
                "INSERT INTO agent_tmp_borrow SELECT $1, id FROM agent_jobs WHERE user_id = $2",
                other,
                owner,
            )
            with pytest.raises(ErasureBlocked) as blocked:
                await erase_owner_rows(conn, owner)
        finally:
            await transaction.rollback()
        assert blocked.value.table == "agent_tmp_borrow"
        assert await conn.fetchval("SELECT count(*) FROM agent_jobs WHERE user_id = $1", owner)


async def test_a_listed_address_is_approved_and_made_an_administrator_once(storage, pool):
    account_id = await make_account(storage, "lead@example.edu")
    unverified = await make_account(storage, "unproven@example.edu", verified=False)
    promoted = await storage.local_accounts.promote_listed_admin(
        account_id=account_id, actor_id="admin-emails"
    )
    assert promoted is not None and permissions_for(promoted) == ["agent.use", "agent.admin"]
    assert (
        await storage.local_accounts.promote_listed_admin(
            account_id=account_id, actor_id="admin-emails"
        )
        is None
    )
    assert (
        await storage.local_accounts.promote_listed_admin(
            account_id=unverified, actor_id="admin-emails"
        )
        is None
    )
    async with pool.acquire() as conn:
        actions = await conn.fetch(
            "SELECT action FROM agent_admin_audit_log WHERE target_user_id = $1 "
            "AND actor_id = 'admin-emails' ORDER BY id",
            account_id,
        )
    assert [row["action"] for row in actions] == [
        "agent.local_account.approve",
        "agent.local_account.grant_admin",
    ]


async def test_the_most_recent_language_choice_wins(storage):
    from datetime import UTC, datetime, timedelta

    account_id = await make_account(storage, "lang@example.edu")
    now = datetime.now(UTC)
    assert await storage.local_accounts.set_locale(
        account_id=account_id, locale="zh-CN", chosen_at=now
    ) == ("zh-CN", now)
    kept = await storage.local_accounts.set_locale(
        account_id=account_id, locale="en", chosen_at=now - timedelta(minutes=5)
    )
    assert kept == ("zh-CN", now)
    record = await storage.local_accounts.get_account(account_id)
    assert record is not None and record.locale == "zh-CN"


async def test_accounts_sort_by_their_last_sign_in(storage):
    first = await make_account(storage, "first-in@example.edu")
    second = await make_account(storage, "second-in@example.edu")
    never = await make_account(storage, "never-in@example.edu")
    for account_id in (second, first):
        await _session(storage, account_id, password_hash=await _hash(storage, account_id))
        await asyncio.sleep(0.01)
    records, _ = await storage.local_accounts.list_accounts(
        admission_status=None, limit=10, offset=0, sort="last_login"
    )
    assert [record.id for record in records] == [first, second, never]


class _Mailer:
    configured = True

    def __init__(self, fail: set[str] | None = None) -> None:
        self.sent: list[str] = []
        self.fail = fail or set()

    async def send(self, mail) -> bool:
        if mail.to in self.fail:
            return False
        self.sent.append(mail.to)
        return True


async def _broadcast(storage: Storage, **fields) -> str:
    broadcast_id = tokens.new_session_id()
    await storage.local_accounts.create_broadcast(
        broadcast_id=broadcast_id,
        subject="Hello",
        body_html="<p>Hi</p>",
        body_text="Hi",
        template_key=None,
        statuses=fields.get("statuses", ["active"]),
        admissions=fields.get("admissions", ["approved"]),
        scheduled_at=fields.get("scheduled_at"),
        created_by="admin-token",
        admin_ip="t",
    )
    return broadcast_id


async def test_a_broadcast_reaches_exactly_its_verified_audience_once(storage):
    from cloud_agent.application.account_broadcasts import send_due_broadcasts

    approved = await make_account(storage, "approved@example.edu", admission="approved")
    await make_account(storage, "waiting@example.edu", admission="pending")
    await make_account(storage, "unverified@example.edu", verified=False)
    leaving = await make_account(storage, "leaving-later@example.edu", admission="approved")
    accounts = storage.local_accounts
    assert await accounts.broadcast_audience(statuses=["active"], admissions=["approved"]) == 2
    broadcast_id = await _broadcast(storage)
    await act(storage, leaving, "delete")
    mailer = _Mailer()
    assert await send_due_broadcasts(accounts, mailer) == 1
    assert mailer.sent == ["approved@example.edu"]
    found = await accounts.broadcast_detail(broadcast_id=broadcast_id, limit=10, offset=0)
    assert found is not None
    row, recipients, total = found
    assert (row["status"], row["recipient_count"], total) == ("sent", 2, 2)
    assert {r["account_id"]: r["status"] for r in recipients} == {
        approved: "sent",
        leaving: "skipped",
    }
    assert await send_due_broadcasts(accounts, mailer) == 0
    assert mailer.sent == ["approved@example.edu"]


async def test_a_scheduled_broadcast_waits_and_can_be_cancelled_only_while_waiting(storage):
    from datetime import UTC, datetime, timedelta

    from cloud_agent.application.account_broadcasts import send_due_broadcasts

    await make_account(storage, "later@example.edu", admission="approved")
    accounts = storage.local_accounts
    later = await _broadcast(storage, scheduled_at=datetime.now(UTC) + timedelta(hours=1))
    mailer = _Mailer()
    assert await send_due_broadcasts(accounts, mailer) == 0
    assert (
        await accounts.cancel_broadcast(broadcast_id=later, actor_id="admin-token", admin_ip="t")
        == "cancelled"
    )
    now = await _broadcast(storage)
    assert await send_due_broadcasts(accounts, mailer) == 1
    assert (
        await accounts.cancel_broadcast(broadcast_id=now, actor_id="admin-token", admin_ip="t")
        == "sent"
    )
    assert await accounts.cancel_broadcast(broadcast_id="nope", actor_id="a", admin_ip="t") is None


async def test_concurrent_senders_claim_a_broadcast_once_and_a_stale_claim_resumes(storage, pool):
    from cloud_agent.application.account_broadcasts import send_broadcast

    for index in range(3):
        await make_account(storage, f"many{index}@example.edu", admission="approved")
    accounts = storage.local_accounts
    broadcast_id = await _broadcast(storage)
    claims = await asyncio.gather(*(accounts.claim_due_broadcast() for _ in range(4)))
    assert [claim["id"] for claim in claims if claim] == [broadcast_id]
    [claimed] = [claim for claim in claims if claim]
    first = await accounts.pending_broadcast_recipients(broadcast_id=broadcast_id, limit=1)
    assert await accounts.record_broadcast_results(
        broadcast_id=broadcast_id,
        claim_token=claimed["claim_token"],
        outcomes=[(first[0]["account_id"], "sent", None)],
    )
    # The sender dies here; once its claim is stale another resumes the rest.
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_local_broadcasts SET claimed_at = NOW() - INTERVAL '1 hour' "
            "WHERE id = $1",
            broadcast_id,
        )
    resumed = await accounts.claim_due_broadcast()
    assert resumed is not None and resumed["id"] == broadcast_id
    rest = await accounts.pending_broadcast_recipients(broadcast_id=broadcast_id, limit=10)
    mailer = _Mailer(fail={rest[-1]["email"]})
    assert await send_broadcast(accounts, mailer, resumed) == "sent"
    # Only the two still pending were mailed: the first was never mailed again.
    assert mailer.sent == [rest[0]["email"]] and first[0]["email"] not in mailer.sent
    found = await accounts.broadcast_detail(broadcast_id=broadcast_id, limit=10, offset=0)
    assert found is not None
    statuses = sorted(r["status"] for r in found[1])
    assert statuses == ["failed", "sent", "sent"]


async def test_the_operator_creates_a_verified_administrator_without_mail(storage):
    from cloud_agent.accounts.bootstrap_admin import BootstrapRefused, create_account

    account_id = await create_account(
        storage.local_accounts, email=None, login_name="Ops", password=PASSWORD, admin=True
    )
    record = await storage.local_accounts.get_account(account_id)
    assert record is not None and record.login_name == "ops"
    assert permissions_for(record) == ["agent.use", "agent.admin"]
    member = await create_account(
        storage.local_accounts,
        email="m@example.edu",
        login_name=None,
        password=PASSWORD,
        admin=False,
    )
    member_record = await storage.local_accounts.get_account(member)
    assert member_record is not None and permissions_for(member_record) == ["agent.use"]
    with pytest.raises(BootstrapRefused):
        await create_account(
            storage.local_accounts, email=None, login_name="ops", password=PASSWORD, admin=True
        )
    with pytest.raises(BootstrapRefused):
        await create_account(
            storage.local_accounts, email=None, login_name="weak", password="short", admin=True
        )


async def test_a_sign_in_racing_a_deletion_never_deadlocks(storage):
    """B11: attach takes the account before the browser, as a deletion does."""
    for index in range(10):
        account_id = await make_account(storage, f"racer{index}@example.edu")
        token = tokens.new_browser_token()
        browser_id = f"race-{index}"
        await storage.local_accounts.create_browser(
            browser_id=browser_id, token_hash=tokens.browser_hash(token), ttl_s=600
        )
        _t, first, _ = await _session(
            storage, account_id, password_hash=await _hash(storage, account_id)
        )
        await storage.local_accounts.attach_browser_account(
            browser_id=browser_id,
            account_id=account_id,
            session_id=first,
            max_accounts=5,
            new_token_hash=tokens.browser_hash(token),
            ttl_s=600,
        )
        _t, second, _ = await _session(
            storage, account_id, password_hash=await _hash(storage, account_id)
        )
        record = await storage.local_accounts.get_account(account_id)
        assert record is not None
        outcomes = await asyncio.gather(
            storage.local_accounts.attach_browser_account(
                browser_id=browser_id,
                account_id=account_id,
                session_id=second,
                max_accounts=5,
                new_token_hash=tokens.browser_hash(token),
                ttl_s=600,
            ),
            storage.local_accounts.delete_own_account(
                account_id=account_id, expected_version=record.version, admin_ip="t"
            ),
            return_exceptions=True,
        )
        assert not any(isinstance(o, asyncpg.DeadlockDetectedError) for o in outcomes), outcomes
        assert not any(isinstance(o, Exception) for o in outcomes), outcomes
        state = await storage.local_accounts.browser_state(tokens.browser_hash(token))
        # Whichever ran first, the deleted account is on no browser afterwards,
        # or its session there is dead.
        assert state is None or all(
            not m.session_live or m.account.status != "deleted" for m in state.accounts
        )
