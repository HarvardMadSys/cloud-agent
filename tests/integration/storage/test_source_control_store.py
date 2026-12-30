"""Source-control authorization, against a real database.

What only Postgres can settle: every read and write is scoped to its owner, and
the uniqueness of grants and connections is the database's, so reconnecting
replaces rather than accumulates.
"""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from tests.support.db import db_config, wait_for_lock_wait as _wait_for_lock_wait

import cloud_agent.source_control.source_control as source_control
from cloud_agent.source_control.github_app import GITHUB_API
from cloud_agent.source_control.source_control import (
    GitLabOAuthClient,
    GitLabOAuthConfig,
    SourceControlCipher,
    SourceControlError,
)
from cloud_agent.source_control.token_renewal import when_unlocked
from cloud_agent.storage.repositories.source_control import (
    ACCOUNT_SESSIONS_PER_PROVIDER,
    PostgresSourceControlRepository,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from contextlib import AbstractAsyncContextManager

    from cloud_agent.source_control.account_sessions import (
        GitHubAccountSession,
        GitLabAccountSession,
    )

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_OWNER = "user-owner"
_OTHER = "user-other"


@pytest.fixture
def pool(db):
    return db


@pytest_asyncio.fixture
async def store(pool):
    """The capability under test, on the repository that owns it."""
    return PostgresSourceControlRepository(pool)


async def _connect_gitlab(
    store: PostgresSourceControlRepository,
    *,
    user_id: str,
    token: str = "at",
    expires_at: datetime | None = None,
) -> int:
    """Store one GitLab identity the way the OAuth callback will."""
    return await store.upsert_gitlab_connection(
        user_id=user_id,
        external_user_id=42,
        username="octocat",
        display_name="Octo Cat",
        web_url="https://gitlab.com/octocat",
        access_token_ciphertext=token,
        refresh_token_ciphertext="rt",
        expires_at=expires_at or datetime.now(UTC) + timedelta(hours=1),
    )


def _gitlab_client() -> GitLabOAuthClient:
    return GitLabOAuthClient(
        GitLabOAuthConfig("client-id", "client-secret", "https://example.com/callback"),
        cipher=SourceControlCipher("test-source-control-key"),
    )


async def _connect_refreshable_gitlab(
    store: PostgresSourceControlRepository,
    client: GitLabOAuthClient,
    *,
    external_user_id: int = 42,
    username: str = "octocat",
    access_token: str = "access-old",
    refresh_token: str = "refresh-old",
    expires_in: timedelta = -timedelta(minutes=1),
) -> int:
    return await store.upsert_gitlab_connection(
        user_id=_OWNER,
        external_user_id=external_user_id,
        username=username,
        display_name=username,
        web_url=f"https://gitlab.com/{username}",
        access_token_ciphertext=client.cipher.encrypt(access_token),
        refresh_token_ciphertext=client.cipher.encrypt(refresh_token),
        expires_at=datetime.now(UTC) + expires_in,
    )


async def _connect_github(
    store: PostgresSourceControlRepository,
    *,
    user_id: str = _OWNER,
    login: str = "octocat",
    installations: tuple[tuple[int, str | None], ...] = (),
) -> None:
    """Record a GitHub connection the way the OAuth callback will."""
    await store.connect_github_account(
        user_id=user_id,
        github_user_id=583231,
        login=login,
        installations=[
            {"installation_id": installation_id, "account_login": account}
            for installation_id, account in installations
        ],
        connected_to=GITHUB_API,
    )


async def test_connecting_makes_the_grants_exactly_what_github_reported(
    store: PostgresSourceControlRepository,
) -> None:
    """A reconnect, even as another account, drops a lost installation and relabels the rest."""
    # The set-based UPSERT keeps the loop's last-answer-wins behavior for a repeated id.
    await _connect_github(store, installations=((7, "old"), (8, "octocat"), (7, "acme")))
    assert await store.list_repo_grants(user_id=_OWNER) == [
        {"installation_id": 7, "account_login": "acme"},
        {"installation_id": 8, "account_login": "octocat"},
    ]

    # One account per user: reconnecting as another replaces it.
    await _connect_github(
        store, login="hubot", installations=((8, "octocat-renamed"), (9, "neworg"))
    )

    account = await store.get_github_account(user_id=_OWNER)
    assert account is not None and account["login"] == "hubot"
    assert await store.list_repo_grants(user_id=_OWNER) == [
        {"installation_id": 8, "account_login": "octocat-renamed"},
        {"installation_id": 9, "account_login": "neworg"},
    ]


async def test_connecting_leaves_another_users_grants_and_account_alone(
    store: PostgresSourceControlRepository,
) -> None:
    """The replacement is scoped by user: one person reconnecting revokes nobody else."""
    await _connect_github(store, user_id=_OTHER, login="other", installations=((7, "acme"),))
    await _connect_github(store, installations=((8, "octocat"),))

    assert await store.list_repo_grants(user_id=_OTHER) == [
        {"installation_id": 7, "account_login": "acme"}
    ]
    other = await store.get_github_account(user_id=_OTHER)
    assert other is not None and other["login"] == "other"


async def _connect_with_token(
    store: PostgresSourceControlRepository,
    *,
    user_id: str = _OWNER,
    access: str = "ct-access",
    expires_in: timedelta = timedelta(minutes=2),
) -> None:
    await store.connect_github_account(
        user_id=user_id,
        github_user_id=583231,
        login="octocat",
        installations=[{"installation_id": 7, "account_login": "acme"}],
        connected_to=GITHUB_API,
        access_token_ciphertext=access,
        access_expires_at=datetime.now(UTC) + expires_in,
        refresh_token_ciphertext="ct-refresh",
        refresh_expires_at=datetime.now(UTC) + timedelta(days=180),
    )


async def test_one_caller_at_a_time_holds_the_refresh_lease(pool, store) -> None:
    """A single-use refresh token must be spent by exactly one caller."""
    await _connect_with_token(store)

    first = await store.claim_github_token_refresh(
        user_id=_OWNER, lease_seconds=30, margin_seconds=300
    )
    second = await store.claim_github_token_refresh(
        user_id=_OWNER, lease_seconds=30, margin_seconds=300
    )

    assert first is not None and first["refresh_token_ciphertext"] == "ct-refresh"
    assert second is None
    # A holder that died leaves a lease, not a lock.
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_github_accounts SET refresh_lease_expires_at = NOW() - INTERVAL '1 second'"
        )
    third = await store.claim_github_token_refresh(
        user_id=_OWNER, lease_seconds=30, margin_seconds=300
    )
    assert third is not None and third["refresh_generation"] > first["refresh_generation"]


async def test_a_token_that_does_not_need_it_is_not_claimed(store) -> None:
    await _connect_with_token(store, expires_in=timedelta(hours=8))

    assert (
        await store.claim_github_token_refresh(user_id=_OWNER, lease_seconds=30, margin_seconds=300)
        is None
    )


async def test_only_the_lease_holder_writes_the_renewed_pair(store) -> None:
    """A superseded refresher cannot overwrite what its successor wrote."""
    await _connect_with_token(store)
    claim = await store.claim_github_token_refresh(
        user_id=_OWNER, lease_seconds=30, margin_seconds=300
    )
    assert claim is not None

    stale = await store.store_github_tokens(
        user_id=_OWNER,
        refresh_generation=claim["refresh_generation"] - 1,
        access_token_ciphertext="ct-stale",
        access_expires_at=datetime.now(UTC) + timedelta(hours=8),
        refresh_token_ciphertext="ct-stale-refresh",
        refresh_expires_at=None,
    )
    fresh = await store.store_github_tokens(
        user_id=_OWNER,
        refresh_generation=claim["refresh_generation"],
        access_token_ciphertext="ct-fresh",
        access_expires_at=datetime.now(UTC) + timedelta(hours=8),
        refresh_token_ciphertext="ct-fresh-refresh",
        refresh_expires_at=None,
    )

    account = await store.get_github_account(user_id=_OWNER)
    assert (stale, fresh) == (False, True)
    assert account is not None
    assert (account["access_token_ciphertext"], account["refresh_token_ciphertext"]) == (
        "ct-fresh",
        "ct-fresh-refresh",
    )
    assert account["refresh_lease_expires_at"] is None


async def test_github_refresh_store_rechecks_wall_clock_after_a_row_lock_wait(pool, store) -> None:
    """A transaction started before expiry cannot store after the lease expires."""
    await _connect_with_token(store)
    claim = await store.claim_github_token_refresh(
        user_id=_OWNER, lease_seconds=30, margin_seconds=300
    )
    assert claim is not None
    pending = None
    try:
        async with pool.acquire() as blocker, blocker.transaction():
            await blocker.execute(
                """
                UPDATE agent_github_accounts
                SET refresh_lease_expires_at = clock_timestamp() + INTERVAL '600 milliseconds'
                WHERE user_id = $1
                """,
                _OWNER,
            )
            pending = asyncio.create_task(
                store.store_github_tokens(
                    user_id=_OWNER,
                    refresh_generation=claim["refresh_generation"],
                    access_token_ciphertext="ct-too-late",
                    access_expires_at=datetime.now(UTC) + timedelta(hours=8),
                    refresh_token_ciphertext="ct-refresh-too-late",
                    refresh_expires_at=None,
                )
            )
            await _wait_for_lock_wait(pool, "agent_github_accounts WHERE user_id")
            await asyncio.sleep(0.7)
        assert await pending is False
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    current = await store.get_github_account(user_id=_OWNER)
    assert current is not None
    assert current["access_token_ciphertext"] == "ct-access"


async def test_a_reconnect_takes_the_lease_from_a_refresh_in_flight(store) -> None:
    """The new pair from connecting again is not overwritten by the old one's renewal."""
    await _connect_with_token(store)
    claim = await store.claim_github_token_refresh(
        user_id=_OWNER, lease_seconds=30, margin_seconds=300
    )
    assert claim is not None
    await _connect_with_token(store, access="ct-reconnected", expires_in=timedelta(hours=8))

    wrote = await store.store_github_tokens(
        user_id=_OWNER,
        refresh_generation=claim["refresh_generation"],
        access_token_ciphertext="ct-renewed-old",
        access_expires_at=datetime.now(UTC) + timedelta(hours=8),
        refresh_token_ciphertext=None,
        refresh_expires_at=None,
    )

    account = await store.get_github_account(user_id=_OWNER)
    assert wrote is False
    assert account is not None and account["access_token_ciphertext"] == "ct-reconnected"


async def test_forgetting_a_refused_token_spares_a_newer_one_and_other_users(store) -> None:
    await _connect_with_token(store, access="ct-refused")
    await _connect_with_token(store, user_id=_OTHER, access="ct-refused")

    await _connect_with_token(store, access="ct-newer")
    assert (
        await store.clear_github_tokens(user_id=_OWNER, access_token_ciphertext="ct-refused")
        is False
    )
    assert (
        await store.clear_github_tokens(user_id=_OTHER, access_token_ciphertext="ct-refused")
        is True
    )

    mine = await store.get_github_account(user_id=_OWNER)
    theirs = await store.get_github_account(user_id=_OTHER)
    assert mine is not None and mine["access_token_ciphertext"] == "ct-newer"
    assert theirs is not None
    assert (theirs["access_token_ciphertext"], theirs["refresh_token_ciphertext"]) == (None, None)
    # The account and its grants stay: connecting again is how the token returns.
    assert await store.list_repo_grants(user_id=_OTHER) == [
        {"installation_id": 7, "account_login": "acme"}
    ]


async def test_disconnecting_github_removes_only_this_users_connection(store) -> None:
    """The locked delete returns the exact current, reconnected token snapshot it removed."""
    await _connect_with_token(store, access="ct-old")
    await _connect_with_token(store, access="ct-new")
    await _connect_with_token(store, user_id=_OTHER)

    account = await store.disconnect_github_account(user_id=_OWNER)
    assert account is not None
    assert account["access_token_ciphertext"] == "ct-new"

    assert await store.get_github_account(user_id=_OWNER) is None
    assert await store.list_repo_grants(user_id=_OWNER) == []
    assert await store.get_github_account(user_id=_OTHER) is not None
    assert await store.list_repo_grants(user_id=_OTHER) == [
        {"installation_id": 7, "account_login": "acme"}
    ]


async def _in_turn[S, T](
    lock: Callable[[], AbstractAsyncContextManager[S | None]], act: Callable[[S], Awaitable[T]]
) -> T:
    """Act holding an account lock once it is free, as connect and disconnect do."""
    return await when_unlocked(lock, act, wait_s=5, busy=TimeoutError("the lock stayed taken"))


async def test_the_account_lock_holds_across_control_plane_processes(pool, store) -> None:
    """The authorization lock coordinates independent control-plane connections."""
    # Each process has a repository of its own; what they share is the database.
    other_process = PostgresSourceControlRepository(pool)
    first_entered = asyncio.Event()
    release_first = asyncio.Event()
    second_entered = asyncio.Event()

    async def hold_first() -> None:
        async with store.try_serialize_github_account(user_id=_OWNER) as session:
            assert session is not None
            first_entered.set()
            await release_first.wait()

    async def enter(_session: GitHubAccountSession) -> None:
        second_entered.set()

    first = asyncio.create_task(hold_first())
    second: asyncio.Task[None] | None = None
    try:
        await asyncio.wait_for(first_entered.wait(), timeout=30)
        async with other_process.try_serialize_github_account(user_id=_OWNER) as session:
            assert session is None
        second = asyncio.create_task(
            _in_turn(lambda: other_process.try_serialize_github_account(user_id=_OWNER), enter)
        )
        await asyncio.sleep(0.3)
        assert not second_entered.is_set()

        release_first.set()
        await asyncio.gather(first, second)
        assert second_entered.is_set()
    finally:
        release_first.set()
        pending = [task for task in (first, second) if task is not None and not task.done()]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)


async def test_a_process_holds_only_a_few_account_locks_for_each_provider(pool, store) -> None:
    """Each lock keeps a pooled connection, so past the limit a try gets none and takes none."""
    users = [f"user-{number}" for number in range(ACCOUNT_SESSIONS_PER_PROVIDER)]
    in_use = pool.get_size() - pool.get_idle_size()
    async with contextlib.AsyncExitStack() as held:
        for provider_locks in (
            store.try_serialize_github_account,
            store.try_serialize_gitlab_account,
        ):
            for user_id in users:
                session = await held.enter_async_context(provider_locks(user_id=user_id))
                assert session is not None
            async with provider_locks(user_id="one-more") as session:
                assert session is None
        taken = pool.get_size() - pool.get_idle_size() - in_use
        assert taken == 2 * ACCOUNT_SESSIONS_PER_PROVIDER
        # Another control-plane process has its own few.
        async with PostgresSourceControlRepository(pool).try_serialize_github_account(
            user_id="one-more"
        ) as session:
            assert session is not None

    async with store.try_serialize_github_account(user_id="one-more") as session:
        assert session is not None


async def test_serialized_account_operations_reuse_a_single_pool_connection(pool, store) -> None:
    """The lock holder must not wait forever for a second pooled connection."""
    import asyncpg

    single_pool = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1)
    single_store = PostgresSourceControlRepository(single_pool)

    async def round_trip() -> None:
        async with single_store.try_serialize_github_account(user_id=_OWNER) as account_store:
            assert account_store is not None
            await account_store.connect_github_account(
                user_id=_OWNER,
                github_user_id=583231,
                login="octocat",
                installations=[{"installation_id": 7, "account_login": "acme"}],
                connected_to=GITHUB_API,
                access_token_ciphertext="ct-single",
            )
            account = await account_store.disconnect_github_account(user_id=_OWNER)
            assert account is not None
            assert account["access_token_ciphertext"] == "ct-single"

    try:
        await asyncio.wait_for(round_trip(), timeout=2)
    finally:
        await single_pool.close()

    assert await store.get_github_account(user_id=_OWNER) is None
    assert await store.list_repo_grants(user_id=_OWNER) == []


@pytest.mark.parametrize("provider", ["github", "gitlab"])
async def test_cancelling_an_account_lock_holder_releases_its_session_lock(
    pool, store, provider: str
) -> None:
    """Cancellation cannot return a lock-holding session to the shared pool."""
    entered = asyncio.Event()
    never = asyncio.Event()

    async def hold() -> None:
        async with getattr(store, f"try_serialize_{provider}_account")(user_id=_OWNER) as session:
            assert session is not None
            entered.set()
            await never.wait()

    task = asyncio.create_task(hold())
    await asyncio.wait_for(entered.wait(), timeout=30)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    # Free for this process, and in the database for any other.
    for repository in (store, PostgresSourceControlRepository(pool)):
        async with getattr(repository, f"try_serialize_{provider}_account")(
            user_id=_OWNER
        ) as session:
            assert session is not None


async def test_a_github_token_renewal_leaves_the_pool_to_other_owners(store) -> None:
    """Real locks, three connections: six requests renew once, and another owner is served."""
    import asyncpg

    from cloud_agent.source_control.github_app import UserTokens
    from cloud_agent.source_control.github_user_token import user_access_token

    cipher = SourceControlCipher("test-source-control-key")
    released = asyncio.Event()
    started = asyncio.Event()
    refreshed_with: list[str] = []

    class _GitHub:
        """GitHub's token endpoint, answering when the test says."""

        request_timeout_s = 30.0
        api_address = GITHUB_API

        def __init__(self) -> None:
            self.cipher = cipher

        async def refresh_user_token(self, refresh_token: str, *, timeout_s: float) -> UserTokens:
            refreshed_with.append(refresh_token)
            started.set()
            await released.wait()
            return UserTokens(
                access_token="ghu_new",
                access_expires_at=datetime.now(UTC) + timedelta(hours=8),
                refresh_token="ghr_new",
                refresh_expires_at=datetime.now(UTC) + timedelta(days=180),
            )

    for user_id, access, expires_in in (
        (_OWNER, "ghu_old", timedelta(minutes=2)),
        (_OTHER, "ghu_other", timedelta(hours=6)),
    ):
        await store.connect_github_account(
            user_id=user_id,
            github_user_id=583231,
            login="octocat",
            installations=[],
            connected_to=GITHUB_API,
            access_token_ciphertext=cipher.encrypt(access),
            access_expires_at=datetime.now(UTC) + expires_in,
            refresh_token_ciphertext=cipher.encrypt("ghr_old"),
            refresh_expires_at=datetime.now(UTC) + timedelta(days=180),
        )
    small_pool = await asyncpg.create_pool(**db_config(), min_size=1, max_size=3)
    small_store = PostgresSourceControlRepository(small_pool)
    github = _GitHub()
    burst = [
        asyncio.create_task(user_access_token(_OWNER, store=small_store, app_credentials=github))
        for _ in range(6)
    ]
    try:
        await asyncio.wait_for(started.wait(), timeout=30)
        other = await asyncio.wait_for(
            user_access_token(_OTHER, store=small_store, app_credentials=github), timeout=2
        )
        assert other is not None and other.value == "ghu_other"
        released.set()
        tokens = await asyncio.wait_for(asyncio.gather(*burst), timeout=30)
    finally:
        released.set()
        await asyncio.gather(*burst, return_exceptions=True)
        await small_pool.close()

    assert {token.value if token else None for token in tokens} == {"ghu_new"}
    assert refreshed_with == ["ghr_old"]
    account = await store.get_github_account(user_id=_OWNER)
    assert account is not None
    assert cipher.decrypt(account["access_token_ciphertext"]) == "ghu_new"
    assert account["refresh_lease_expires_at"] is None


async def test_revoking_leaves_another_users_grant_alone(
    store: PostgresSourceControlRepository,
) -> None:
    """The delete is scoped by user, which is what stops cross-tenant revocation."""
    await _connect_github(store, installations=((7, None),))
    await _connect_github(store, user_id=_OTHER, installations=((7, None),))

    assert await store.revoke_repo_grant(user_id=_OWNER, installation_id=7) is True
    # Uninstalling twice is not an error, but it is not a removal either.
    assert await store.revoke_repo_grant(user_id=_OWNER, installation_id=7) is False
    assert await store.list_repo_grants(user_id=_OWNER) == []
    # An installation whose account could not be read is still a grant.
    assert await store.list_repo_grants(user_id=_OTHER) == [
        {"installation_id": 7, "account_login": None}
    ]


async def test_recent_oauth_states_are_counted_per_user_and_provider(pool, store) -> None:
    """Consumed or not, a state is a flow its user started; an old one no longer counts."""
    expires = datetime.now(UTC) + timedelta(minutes=10)
    for state_hash, user_id, provider in [
        ("recent-1", _OWNER, "model-sign-in"),
        ("recent-2", _OWNER, "model-sign-in"),
        ("old", _OWNER, "model-sign-in"),
        ("other-user", _OTHER, "model-sign-in"),
        ("other-provider", _OWNER, "github"),
    ]:
        await store.create_oauth_state(
            state_hash=state_hash,
            user_id=user_id,
            provider=provider,
            code_verifier_ciphertext=None,
            expires_at=expires,
        )
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_oauth_states SET created_at = NOW() - INTERVAL '2 hours' "
            "WHERE state_hash = 'old'"
        )
    await store.consume_oauth_state(state_hash="recent-1", user_id=_OWNER, provider="model-sign-in")

    count = store.count_recent_oauth_states
    assert await count(user_id=_OWNER, provider="model-sign-in", seconds=3600) == 2
    assert await count(user_id=_OWNER, provider="model-sign-in", seconds=3 * 3600) == 3
    assert await count(user_id=_OTHER, provider="model-sign-in", seconds=3600) == 1
    assert await count(user_id=_OWNER, provider="gitlab", seconds=3600) == 0


async def test_oauth_state_is_scoped_to_its_user_and_provider(
    store: PostgresSourceControlRepository,
) -> None:
    """Someone else's state, or the other provider's, is not this callback's."""
    await store.create_oauth_state(
        state_hash="hash-two",
        user_id=_OWNER,
        provider="github",
        code_verifier_ciphertext="sealed",
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )

    assert (
        await store.consume_oauth_state(state_hash="hash-two", user_id=_OTHER, provider="github")
        is None
    )
    assert (
        await store.consume_oauth_state(state_hash="hash-two", user_id=_OWNER, provider="gitlab")
        is None
    )
    assert await store.consume_oauth_state(
        state_hash="hash-two", user_id=_OWNER, provider="github"
    ) == {"code_verifier_ciphertext": "sealed"}
    # Consumed exactly once: a replayed callback must find nothing to consume.
    assert (
        await store.consume_oauth_state(state_hash="hash-two", user_id=_OWNER, provider="github")
        is None
    )


async def test_a_saved_connection_is_noted_on_its_own_state(
    store: PostgresSourceControlRepository,
) -> None:
    for state_hash in ("hash-saved", "hash-other"):
        await store.create_oauth_state(
            state_hash=state_hash,
            user_id=_OWNER,
            provider="github",
            code_verifier_ciphertext=None,
            expires_at=datetime.now(UTC) + timedelta(minutes=10),
        )
    # Neither another user nor the other provider can note it.
    await store.mark_oauth_state_saved(state_hash="hash-saved", user_id=_OTHER, provider="github")
    await store.mark_oauth_state_saved(state_hash="hash-saved", user_id=_OWNER, provider="gitlab")
    saved = store.oauth_state_saved
    assert not await saved(state_hash="hash-saved", user_id=_OWNER, provider="github")

    await store.mark_oauth_state_saved(state_hash="hash-saved", user_id=_OWNER, provider="github")

    assert await saved(state_hash="hash-saved", user_id=_OWNER, provider="github")
    assert not await saved(state_hash="hash-saved", user_id=_OTHER, provider="github")
    assert not await saved(state_hash="hash-other", user_id=_OWNER, provider="github")
    assert not await saved(state_hash="hash-unknown", user_id=_OWNER, provider="github")


async def test_oauth_state_rechecks_wall_clock_after_waiting_for_its_row_lock(pool, store) -> None:
    """A callback transaction started before expiry cannot consume after expiry."""
    await store.create_oauth_state(
        state_hash="hash-expiring",
        user_id=_OWNER,
        provider="github",
        code_verifier_ciphertext="sealed",
        expires_at=datetime.now(UTC) + timedelta(seconds=10),
    )
    pending = None
    try:
        async with pool.acquire() as blocker, blocker.transaction():
            await blocker.execute(
                """
                UPDATE agent_oauth_states
                SET expires_at = clock_timestamp() + INTERVAL '600 milliseconds'
                WHERE state_hash = 'hash-expiring'
                """
            )
            pending = asyncio.create_task(
                store.consume_oauth_state(
                    state_hash="hash-expiring", user_id=_OWNER, provider="github"
                )
            )
            await _wait_for_lock_wait(pool, "agent_oauth_states")
            await asyncio.sleep(0.7)
        assert await pending is None
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)


async def test_creating_a_state_prunes_the_ones_that_expired_yesterday(
    pool,
    store: PostgresSourceControlRepository,
) -> None:
    """The table is swept on write, so it cannot grow without bound."""
    await store.create_oauth_state(
        state_hash="hash-ancient",
        user_id=_OWNER,
        provider="github",
        code_verifier_ciphertext=None,
        expires_at=datetime.now(UTC) - timedelta(days=2),
    )
    await store.create_oauth_state(
        state_hash="hash-fresh",
        user_id=_OWNER,
        provider="github",
        code_verifier_ciphertext=None,
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )

    async with pool.acquire() as conn:
        remaining = await conn.fetch("SELECT state_hash FROM agent_oauth_states")
    assert [row["state_hash"] for row in remaining] == ["hash-fresh"]


async def test_gitlab_refresh_store_rechecks_wall_clock_after_a_row_lock_wait(pool, store) -> None:
    """A transaction started before expiry cannot rotate after the lease expires."""
    client = _gitlab_client()
    connection_id = await _connect_refreshable_gitlab(store, client)
    claim = await store.claim_gitlab_token_refresh(
        connection_id=connection_id,
        user_id=_OWNER,
        lease_seconds=30,
        margin_seconds=300,
    )
    assert claim is not None
    pending = None
    try:
        async with pool.acquire() as blocker, blocker.transaction():
            await blocker.execute(
                """
                UPDATE agent_gitlab_connections
                SET refresh_lease_expires_at = clock_timestamp() + INTERVAL '600 milliseconds'
                WHERE id = $1
                """,
                connection_id,
            )
            pending = asyncio.create_task(
                store.update_gitlab_tokens(
                    connection_id=connection_id,
                    user_id=_OWNER,
                    refresh_generation=claim["refresh_generation"],
                    access_token_ciphertext=client.cipher.encrypt("access-too-late"),
                    refresh_token_ciphertext=client.cipher.encrypt("refresh-too-late"),
                    expires_at=datetime.now(UTC) + timedelta(hours=1),
                )
            )
            await _wait_for_lock_wait(pool, "agent_gitlab_connections WHERE id")
            await asyncio.sleep(0.7)
        assert await pending is False
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    current = await store.get_gitlab_connection(user_id=_OWNER)
    assert current is not None
    assert client.cipher.decrypt(current["access_token_ciphertext"]) == "access-old"


async def test_transient_gitlab_refresh_failure_releases_lock_but_keeps_committed_lease(
    store, monkeypatch
) -> None:
    client = _gitlab_client()
    await _connect_refreshable_gitlab(store, client)
    connection = await store.get_gitlab_connection(user_id=_OWNER)
    assert connection is not None

    async def fail(_refresh_token: str, *, timeout_s: float) -> dict:
        assert timeout_s == client.request_timeout_s
        raise SourceControlError("temporary provider failure")

    monkeypatch.setattr(client, "_refresh", fail)
    with pytest.raises(SourceControlError, match="temporary provider failure"):
        await client.access_token_for_connection(store, connection)

    current = await store.get_gitlab_connection(user_id=_OWNER)
    assert current is not None
    assert current["refresh_lease_expires_at"] is not None
    async with store.try_serialize_gitlab_account(user_id=_OWNER) as session:
        assert session is not None


async def test_gitlab_refresh_first_then_disconnect_removes_the_refreshed_token(store, monkeypatch):
    client = _gitlab_client()
    connection_id = await _connect_refreshable_gitlab(store, client)
    connection = await store.get_gitlab_connection(user_id=_OWNER)
    assert connection is not None
    started = asyncio.Event()
    release = asyncio.Event()

    async def refresh(_refresh_token: str, *, timeout_s: float) -> dict:
        assert timeout_s == client.request_timeout_s
        started.set()
        await release.wait()
        return {
            "access_token": "access-new",
            "refresh_token": "refresh-new",
            "created_at": datetime.now(UTC).timestamp(),
            "expires_in": 3600,
        }

    monkeypatch.setattr(client, "_refresh", refresh)
    pending_refresh = asyncio.create_task(client.access_token_for_connection(store, connection))
    await started.wait()

    pending_disconnect = asyncio.create_task(
        _in_turn(
            lambda: store.try_serialize_gitlab_account(user_id=_OWNER),
            lambda account_store: account_store.delete_gitlab_connection(
                user_id=_OWNER, connection_id=connection_id
            ),
        )
    )
    await asyncio.sleep(0.02)
    assert not pending_disconnect.done(), "disconnect bypassed the in-flight refresh"
    release.set()

    assert await pending_refresh == "access-new"
    deleted = await pending_disconnect
    assert deleted is not None
    assert client.cipher.decrypt(deleted["access_token_ciphertext"]) == "access-new"
    assert await store.get_gitlab_connection(user_id=_OWNER) is None


async def test_gitlab_disconnect_first_blocks_then_stale_refresh_observes_no_connection(
    store, monkeypatch
):
    client = _gitlab_client()
    connection_id = await _connect_refreshable_gitlab(store, client)
    connection = await store.get_gitlab_connection(user_id=_OWNER)
    assert connection is not None
    disconnect_started = asyncio.Event()
    release_disconnect = asyncio.Event()
    monkeypatch.setattr(source_control, "_GITLAB_REFRESH_WAIT_INTERVAL_S", 0)

    async def disconnect() -> dict[str, Any] | None:
        async with store.try_serialize_gitlab_account(user_id=_OWNER) as account_store:
            assert account_store is not None
            deleted = await account_store.delete_gitlab_connection(
                user_id=_OWNER, connection_id=connection_id
            )
            disconnect_started.set()
            await release_disconnect.wait()
            return deleted

    pending_disconnect = asyncio.create_task(disconnect())
    await disconnect_started.wait()
    pending_refresh = asyncio.create_task(client.access_token_for_connection(store, connection))
    await asyncio.sleep(0.02)
    assert not pending_refresh.done(), "refresh bypassed the in-flight disconnect"
    release_disconnect.set()

    assert await pending_disconnect is not None
    with pytest.raises(SourceControlError, match="connection changed"):
        await pending_refresh
    assert await store.get_gitlab_connection(user_id=_OWNER) is None


async def test_trying_the_gitlab_account_lock_is_the_disconnect_lock_and_waits_on_no_connection(
    pool, store
) -> None:
    """A rotation that finds the lock taken leaves the pool alone; taken by trying, it holds."""
    import asyncpg

    client = _gitlab_client()
    await _connect_refreshable_gitlab(store, client)
    single_pool = await asyncpg.create_pool(**db_config(), min_size=1, max_size=1)
    single_store = PostgresSourceControlRepository(single_pool)
    entered = asyncio.Event()

    async def enter(_session: GitLabAccountSession) -> None:
        entered.set()

    waiter: asyncio.Task[None] | None = None
    try:
        async with store.try_serialize_gitlab_account(user_id=_OWNER) as holder, asyncio.timeout(2):
            assert holder is not None
            async with single_store.try_serialize_gitlab_account(user_id=_OWNER) as session:
                assert session is None
                # Its one connection is back in the pool already.
                assert await single_store.get_gitlab_connection(user_id=_OWNER) is not None
        async with single_store.try_serialize_gitlab_account(user_id=_OWNER) as session:
            assert session is not None
            waiter = asyncio.create_task(
                _in_turn(lambda: store.try_serialize_gitlab_account(user_id=_OWNER), enter)
            )
            await asyncio.sleep(0.3)
            assert not entered.is_set()
        await asyncio.wait_for(waiter, timeout=30)
        assert entered.is_set()
    finally:
        if waiter is not None and not waiter.done():
            waiter.cancel()
            await asyncio.gather(waiter, return_exceptions=True)
        await single_pool.close()


async def test_a_gitlab_rotation_leaves_the_pool_to_other_owners(store, monkeypatch) -> None:
    """Real locks, three connections: six requests rotate once, and another owner is served."""
    import asyncpg

    client = _gitlab_client()
    await _connect_refreshable_gitlab(store, client)
    await store.upsert_gitlab_connection(
        user_id=_OTHER,
        external_user_id=84,
        username="hubot",
        display_name=None,
        web_url=None,
        access_token_ciphertext=client.cipher.encrypt("access-other"),
        refresh_token_ciphertext=client.cipher.encrypt("refresh-other"),
        expires_at=datetime.now(UTC) + timedelta(hours=6),
    )
    started = asyncio.Event()
    released = asyncio.Event()
    refreshed_with: list[str] = []

    async def refresh(refresh_token: str, *, timeout_s: float) -> dict:
        refreshed_with.append(refresh_token)
        started.set()
        await released.wait()
        return {
            "access_token": "access-new",
            "refresh_token": "refresh-new",
            "created_at": datetime.now(UTC).timestamp(),
            "expires_in": 3600,
        }

    monkeypatch.setattr(client, "_refresh", refresh)
    small_pool = await asyncpg.create_pool(**db_config(), min_size=1, max_size=3)
    small_store = PostgresSourceControlRepository(small_pool)

    async def request(user_id: str) -> str:
        connection = await small_store.get_gitlab_connection(user_id=user_id)
        assert connection is not None
        return await client.access_token_for_connection(small_store, connection)

    burst = [asyncio.create_task(request(_OWNER)) for _ in range(6)]
    try:
        await asyncio.wait_for(started.wait(), timeout=30)
        assert await asyncio.wait_for(request(_OTHER), timeout=2) == "access-other"
        released.set()
        tokens = await asyncio.wait_for(asyncio.gather(*burst), timeout=30)
    finally:
        released.set()
        await asyncio.gather(*burst, return_exceptions=True)
        await small_pool.close()

    assert set(tokens) == {"access-new"}
    assert refreshed_with == ["refresh-old"]
    current = await store.get_gitlab_connection(user_id=_OWNER)
    assert current is not None
    assert client.cipher.decrypt(current["access_token_ciphertext"]) == "access-new"
    assert current["refresh_lease_expires_at"] is None


async def test_a_gitlab_connection_is_only_read_by_its_owner(
    store: PostgresSourceControlRepository,
) -> None:
    """No connection, and no token, crosses to another user."""
    await _connect_gitlab(store, user_id=_OWNER)

    assert await store.get_gitlab_connection(user_id=_OTHER) is None


async def test_deleting_a_gitlab_connection_reports_and_is_scoped(
    store: PostgresSourceControlRepository,
) -> None:
    """Disconnecting twice is not an error, and never reaches another user."""
    connection_id = await _connect_gitlab(store, user_id=_OWNER, token="at-a")
    # One identity per platform user: a reconnect as another account keeps the row.
    reconnected_id = await store.upsert_gitlab_connection(
        user_id=_OWNER,
        external_user_id=84,
        username="new-account",
        display_name="New Account",
        web_url="https://gitlab.com/new-account",
        access_token_ciphertext="at-b",
        refresh_token_ciphertext="rt-b",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    assert reconnected_id == connection_id

    assert await store.delete_gitlab_connection(user_id=_OTHER, connection_id=connection_id) is None
    # The locked delete returns exactly the current token snapshot it removed.
    deleted = await store.delete_gitlab_connection(user_id=_OWNER, connection_id=connection_id)
    assert deleted is not None
    assert deleted["external_user_id"] == 84
    assert deleted["username"] == "new-account"
    assert deleted["access_token_ciphertext"] == "at-b"
    assert await store.get_gitlab_connection(user_id=_OWNER) is None
    assert await store.delete_gitlab_connection(user_id=_OWNER, connection_id=connection_id) is None


async def _connect_due_gitlab(
    store: PostgresSourceControlRepository,
    *,
    user_id: str = _OWNER,
    external_user_id: int = 11,
    username: str = "alice",
    display_name: str = "Alice",
    web_url: str = "https://gitlab.com/alice",
    access_token_ciphertext: str = "cipher-a-access",
    refresh_token_ciphertext: str = "cipher-a-refresh",
    expires_in: timedelta = timedelta(minutes=2),
) -> int:
    """Store one GitLab identity whose access token is inside the refresh margin."""
    return await store.upsert_gitlab_connection(
        user_id=user_id,
        external_user_id=external_user_id,
        username=username,
        display_name=display_name,
        web_url=web_url,
        access_token_ciphertext=access_token_ciphertext,
        refresh_token_ciphertext=refresh_token_ciphertext,
        expires_at=datetime.now(UTC) + expires_in,
    )


async def test_a_gitlab_token_that_does_not_need_refresh_is_not_claimed(
    store: PostgresSourceControlRepository,
) -> None:
    expires_at = datetime.now(UTC) + timedelta(hours=1)
    connection_id = await _connect_gitlab(store, user_id=_OWNER, expires_at=expires_at)

    # The column is TIMESTAMPTZ, which is what the refresh comparison assumes.
    connection = await store.get_gitlab_connection(user_id=_OWNER)
    assert connection is not None
    assert connection["expires_at"].tzinfo is not None
    assert abs((connection["expires_at"] - expires_at).total_seconds()) < 1
    assert (
        await store.claim_gitlab_token_refresh(
            connection_id=connection_id, user_id=_OWNER, lease_seconds=30, margin_seconds=300
        )
        is None
    )


async def test_one_gitlab_refresh_claim_wins_and_the_loser_cannot_write(
    store: PostgresSourceControlRepository,
) -> None:
    """Two claims of one rotating token: only the holder persists."""
    connection_id = await _connect_due_gitlab(store)
    first, second = await asyncio.gather(
        store.claim_gitlab_token_refresh(
            connection_id=connection_id, user_id=_OWNER, lease_seconds=30, margin_seconds=300
        ),
        store.claim_gitlab_token_refresh(
            connection_id=connection_id, user_id=_OWNER, lease_seconds=30, margin_seconds=300
        ),
    )

    claims = [claim for claim in (first, second) if claim is not None]
    assert len(claims) == 1
    winner = claims[0]
    assert winner["refresh_token_ciphertext"] == "cipher-a-refresh"
    held = await store.get_gitlab_connection(user_id=_OWNER)
    assert held is not None and held["refresh_lease_expires_at"] is not None

    stale = await store.update_gitlab_tokens(
        connection_id=connection_id,
        user_id=_OWNER,
        refresh_generation=winner["refresh_generation"] - 1,
        access_token_ciphertext="cipher-loser-access",
        refresh_token_ciphertext="cipher-loser-refresh",
        expires_at=datetime.now(UTC) + timedelta(hours=2),
    )
    assert stale is False
    unchanged = await store.get_gitlab_connection(user_id=_OWNER)
    assert unchanged is not None
    assert unchanged["access_token_ciphertext"] == "cipher-a-access"
    assert unchanged["refresh_token_ciphertext"] == "cipher-a-refresh"
    assert unchanged["refresh_lease_expires_at"] is not None

    fresh = await store.update_gitlab_tokens(
        connection_id=connection_id,
        user_id=_OWNER,
        refresh_generation=winner["refresh_generation"],
        access_token_ciphertext="cipher-winner-access",
        refresh_token_ciphertext="cipher-winner-refresh",
        expires_at=datetime.now(UTC) + timedelta(hours=2),
    )
    assert fresh is True
    connection = await store.get_gitlab_connection(user_id=_OWNER)
    assert connection is not None
    assert (connection["access_token_ciphertext"], connection["refresh_token_ciphertext"]) == (
        "cipher-winner-access",
        "cipher-winner-refresh",
    )
    assert connection["refresh_lease_expires_at"] is None


async def test_rotating_tokens_cannot_cross_ownership(
    store: PostgresSourceControlRepository,
) -> None:
    """The claim and the update are keyed by id *and* owner, so a guessed id is not enough."""
    connection_id = await _connect_due_gitlab(store)
    # Due and unleased: only the owner check stands between another user and the refresh token.
    assert (
        await store.claim_gitlab_token_refresh(
            connection_id=connection_id, user_id=_OTHER, lease_seconds=30, margin_seconds=300
        )
        is None
    )
    claim = await store.claim_gitlab_token_refresh(
        connection_id=connection_id, user_id=_OWNER, lease_seconds=30, margin_seconds=300
    )
    assert claim is not None

    async def rotate(user_id: str, token: str) -> bool:
        return await store.update_gitlab_tokens(
            connection_id=connection_id,
            user_id=user_id,
            refresh_generation=claim["refresh_generation"],
            access_token_ciphertext=token,
            refresh_token_ciphertext=token,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    # The winner's lease is live and the generation is its own: only the owner differs.
    assert await rotate(_OTHER, "stolen") is False
    connection = await store.get_gitlab_connection(user_id=_OWNER)
    assert connection is not None
    assert connection["access_token_ciphertext"] == "cipher-a-access"
    assert await rotate(_OWNER, "renewed") is True


async def test_reconnecting_gitlab_during_a_refresh_keeps_the_new_account(
    store: PostgresSourceControlRepository,
) -> None:
    """Account A's in-flight refresh cannot pair B's identity with A's tokens."""
    connection_id = await _connect_due_gitlab(store)
    claim = await store.claim_gitlab_token_refresh(
        connection_id=connection_id, user_id=_OWNER, lease_seconds=30, margin_seconds=300
    )
    assert claim is not None and claim["refresh_token_ciphertext"] == "cipher-a-refresh"

    reconnected = await store.upsert_gitlab_connection(
        user_id=_OWNER,
        external_user_id=22,
        username="bob",
        display_name="Bob",
        web_url="https://gitlab.com/bob",
        access_token_ciphertext="cipher-b-access",
        refresh_token_ciphertext="cipher-b-refresh",
        expires_at=datetime.now(UTC) + timedelta(hours=2),
    )
    # Same row: the generation, not a new id, is what makes A's write miss.
    assert reconnected == connection_id

    wrote = await store.update_gitlab_tokens(
        connection_id=connection_id,
        user_id=_OWNER,
        refresh_generation=claim["refresh_generation"],
        access_token_ciphertext="cipher-a-refreshed-access",
        refresh_token_ciphertext="cipher-a-refreshed-refresh",
        expires_at=datetime.now(UTC) + timedelta(hours=2),
    )
    connection = await store.get_gitlab_connection(user_id=_OWNER)
    assert wrote is False
    assert connection is not None
    assert connection["external_user_id"] == 22
    assert connection["username"] == "bob"
    assert connection["display_name"] == "Bob"
    assert connection["web_url"] == "https://gitlab.com/bob"
    assert connection["access_token_ciphertext"] == "cipher-b-access"
    assert connection["refresh_token_ciphertext"] == "cipher-b-refresh"
    assert connection["access_token_ciphertext"] != "cipher-a-refreshed-access"
    assert connection["refresh_token_ciphertext"] != "cipher-a-refreshed-refresh"
