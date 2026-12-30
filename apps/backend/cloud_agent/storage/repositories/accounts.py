"""Local accounts in Postgres: accounts, admission and termination.

Sessions, credentials, policy tables, broadcasts and teams are mixins in their own modules.
The lock order is in :mod:`cloud_agent.storage._sql.local_accounts`.

Every method that changes an account or its admission bumps the account's one version in the same
transaction, and every administrator change writes its audit row there too.

Every method that verifies an account's identity, as a sign-up, a link or a code does, approves the
account there too where the settings as they are saved then do, unless an administrator has decided
on it. When they cannot be read the method raises and has changed nothing, so an emailed link or
code still works.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any, override

import asyncpg

from cloud_agent.accounts.policy import (
    POLICY_ACTOR,
    PROVIDER_ACTOR,
    admin_emails,
    provider_approves,
    signup_policy,
)
from cloud_agent.domain.account_records import (
    AdminActionResult,
    EmailVerifiedBy,
    ErasureResult,
    PasswordLogin,
    TerminationAttempt,
)
from cloud_agent.domain.accounts import (
    ACCESS_GRANTING_ACTIONS,
    AccountNotFound,
    AccountRecord,
    AccountTransitionRefused,
    AccountVersionConflict,
    IdentifierTaken,
    SandboxCopiesHeld,
    permissions_for,
    plan_admin_action,
    plan_self_deletion,
    plan_waitlist_submission,
    refuse_undone_by_admin_list,
    require_actor_admin,
)
from cloud_agent.storage._sql.advisory import LOCK_KEY_SQL, finish_lock_cleanup
from cloud_agent.storage._sql.documents import saved_settings
from cloud_agent.storage._sql.erasure_leftovers import account_holders, record_no_copies
from cloud_agent.storage._sql.local_accounts import (
    ACCESS_ENDED_SQL,
    ACCOUNT_COLUMNS,
    ACCOUNT_FROM,
    BUMP_VERSION_SQL,
    REVOKE_SESSIONS_SQL,
    TERMINATION_DUE_SQL,
    TERMINATION_OPEN_SQL,
    count_hit,
    delete_login_events,
    locked_account,
    read_account,
    record,
    write_audit,
)
from cloud_agent.storage._sql.local_erasure import (
    ErasureBlocked,
    erase_owner_rows,
    require_hosts_clean,
    require_no_copies,
    require_sandboxes_deleted,
    retained_archives,
    retained_snapshots,
    settle_teams,
)
from cloud_agent.storage.repositories.account_broadcasts import BroadcastsMixin
from cloud_agent.storage.repositories.account_credentials import CredentialsMixin
from cloud_agent.storage.repositories.account_policy import PolicyMixin
from cloud_agent.storage.repositories.account_sessions import SessionsMixin
from cloud_agent.storage.repositories.account_teams import TeamsMixin

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Collection
    from datetime import datetime

    from cloud_agent.domain.account_records import IdentifierKind, ImportedIdentity
    from cloud_agent.domain.accounts import AccountValues, AdmissionEdit

#: Termination passes one process runs at once. Each holds one connection for
#: its lock and borrows others only briefly, so three leave most of the pool free.
#: The enforcement pass takes at most two, so a fresh revocation finds one.
TERMINATION_CONCURRENCY = 3


def _same_name(column: str) -> str:
    """The name in ``column`` as two names are compared: without case, white space collapsed."""
    return f"lower(btrim(regexp_replace({column}, '\\s+', ' ', 'g')))"


def _search_sql(term: str) -> str:
    """The administration page's search for the parameter ``term``, a :func:`_like_term` or null.

    A display name is compared as :data:`_SAME_NAME_SQL` compares two names, so both find the
    same accounts.
    """
    return f"""
({term}::text IS NULL OR a.id LIKE upper({term}) || '%' ESCAPE '\\'
 OR e.value_normalized LIKE '%' || lower({term}) || '%' ESCAPE '\\'
 OR n.value_normalized LIKE '%' || lower({term}) || '%' ESCAPE '\\'
 OR p.value_normalized LIKE '%' || {term} || '%' ESCAPE '\\'
 OR lower(v.provider_email) LIKE '%' || lower({term}) || '%' ESCAPE '\\'
 OR {_same_name("a.user_name")} LIKE '%' || {_same_name(term)} || '%' ESCAPE '\\')
"""


#: Narrowed by the administration page to one team's active members.
_TEAM_SQL = """
($4::text IS NULL OR EXISTS (SELECT 1 FROM agent_team_members tm
 WHERE tm.team_id = $4 AND tm.user_id = a.id AND tm.state = 'active'))
"""

#: When each listed account last signed in, started a turn, or made a change the audit log
#: names it the actor of. The audit log has no index by actor id, so its rows are read once
#: for the whole page.
_LAST_ACTIVE_SQL = """
SELECT a.id, GREATEST(
    a.last_login_at,
    (SELECT j.created_at FROM agent_jobs j
     WHERE j.user_id = a.id AND j.turn_source = 'human'
     ORDER BY j.created_at DESC LIMIT 1),
    audit.at
) AS at
FROM agent_local_accounts a
LEFT JOIN (
    SELECT substr(l.actor_id, strpos(l.actor_id, ':') + 1) AS account_id,
           max(l.created_at) AS at
    FROM agent_admin_audit_log l
    WHERE l.actor_type IN ('admin', 'user')
      AND substr(l.actor_id, strpos(l.actor_id, ':') + 1) = ANY($1::text[])
    GROUP BY 1
) audit ON audit.account_id = a.id
WHERE a.id = ANY($1::text[])
"""


#: The other accounts with each listed account's name; ``LIMIT`` names a few, ``total``
#: counts them all.
_SAME_NAME_SQL = f"""
SELECT asked.id AS account_id, other.id, other.is_admin, other.label,
       other.provider_email, other.total
FROM (
    SELECT a.id, {_same_name("a.user_name")} AS name
    FROM agent_local_accounts a
    WHERE a.id = ANY($1::text[]) AND {_same_name("a.user_name")} <> ''
) asked
CROSS JOIN LATERAL (
    SELECT o.id, o.is_admin, o.created_at, coalesce(e.value, n.value, p.value, o.id) AS label,
           v.provider_email,
           count(*) OVER () AS total
    FROM agent_local_accounts o
    LEFT JOIN agent_local_login_identities e ON e.account_id = o.id AND e.kind = 'email'
    LEFT JOIN agent_local_login_identities n ON n.account_id = o.id AND n.kind = 'login_name'
    LEFT JOIN agent_local_login_identities p ON p.account_id = o.id AND p.kind = 'phone'
    LEFT JOIN agent_local_login_identities v ON v.account_id = o.id AND v.kind = 'provider'
    WHERE o.id <> asked.id AND {_same_name("o.user_name")} = asked.name
    ORDER BY o.is_admin DESC, o.created_at, o.id
    LIMIT $2
) other
ORDER BY asked.id, other.is_admin DESC, other.created_at, other.id
"""

#: How many other accounts with the same name one account names.
SAME_NAME_LISTED = 3


def _like_term(query: str | None) -> str | None:
    term = (query or "").strip()
    if not term:
        return None
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


async def _lock_target_and_actor(
    conn: Any, account_id: str, actor_account_id: str | None
) -> AccountRecord:
    """Lock the target and the acting administrator in id order; the target's record.

    Every two-account writer takes id order, so two administrators acting on each other
    cannot deadlock. The actor's permission is judged under its lock.
    """
    if actor_account_id is None or actor_account_id == account_id:
        target = await locked_account(conn, account_id)
        if actor_account_id is not None:
            require_actor_admin(target)
        return target
    locked: dict[str, AccountRecord | None] = {}
    for locked_id in sorted((account_id, actor_account_id)):
        try:
            locked[locked_id] = await locked_account(conn, locked_id)
        except AccountNotFound:
            if locked_id == account_id:
                raise
            locked[locked_id] = None
    require_actor_admin(locked[actor_account_id])
    found = locked[account_id]
    assert found is not None
    return found


def termination_lock_key(account_id: str) -> str:
    """The advisory lock a termination pass holds while it stops an account's work.

    A grant takes it too, so none commits while a pass, from any process, is stopping work.
    """
    return f"cloud-agent:local-access-termination:{account_id}"


async def _cleanup_open(conn: Any, account_id: str) -> bool:
    return bool(await conn.fetchval(TERMINATION_OPEN_SQL, account_id))


async def _refuse_grant_while_cleanup_open(conn: Any, account_id: str) -> None:
    if await _cleanup_open(conn, account_id) or not await conn.fetchval(
        f"SELECT pg_try_advisory_xact_lock({LOCK_KEY_SQL})", termination_lock_key(account_id)
    ):
        raise AccountTransitionRefused(
            "The account's earlier access is still being stopped; try again shortly.",
            code="access_cleanup_pending",
        )


async def _require_erasable(conn: Any, current: AccountRecord) -> None:
    busy = await conn.fetchval(
        """
        SELECT EXISTS (SELECT 1 FROM agent_jobs WHERE user_id = $1
                       AND state IN ('queued', 'running'))
            OR EXISTS (SELECT 1 FROM agent_threads t
                       JOIN agent_thread_sandbox_memberships sm ON sm.thread_id = t.id
                       WHERE t.user_id = $1 AND sm.residency_status <> 'none')
        """,
        current.id,
    )
    if current.status != "deleted" or busy or await _cleanup_open(conn, current.id):
        raise AccountTransitionRefused(
            "Only a closed account whose work has fully stopped can be erased.",
            code="erase_blocked",
        )


def _audit_details(record_: AccountRecord, edit: AdmissionEdit, version: int) -> dict[str, Any]:
    # States and the version only: no email, password, hash or token.
    return {
        "from": {
            "status": record_.status,
            "admission": record_.admission_status,
            "is_admin": record_.is_admin,
        },
        "to": {
            "status": edit.account_status,
            "admission": edit.admission_status,
            "is_admin": edit.is_admin,
        },
        "version": version,
        "reason_given": edit.review_reason is not None,
    }


def _cap_in_words(max_running_turns: int | None) -> int | str:
    if max_running_turns is None:
        return "default"
    return max_running_turns or "no limit"


async def _insert_identity(
    conn: Any, account_id: str, kind: str, value: str, normalized: str, *, verified_by: str | None
) -> None:
    """Add one identity, verified by ``verified_by`` or not yet; ``IdentifierTaken`` if taken."""
    inserted = await conn.fetchval(
        """
        INSERT INTO agent_local_login_identities
            (account_id, kind, value, value_normalized, verified_at, verified_by)
        VALUES ($1, $2, $3, $4, CASE WHEN $5::text IS NOT NULL THEN NOW() END, $5)
        ON CONFLICT (kind, value_normalized) DO NOTHING
        RETURNING 1
        """,
        account_id,
        kind,
        value,
        normalized,
        verified_by,
    )
    if inserted is None:
        raise IdentifierTaken


class PostgresLocalAccountRepository(
    SessionsMixin,
    CredentialsMixin,
    PolicyMixin,
    BroadcastsMixin,
    TeamsMixin,
):
    """Accounts, sign-in credentials, sessions, browsers and the waiting list, over the pool."""

    def __init__(self, pool: asyncpg.Pool) -> None:
        """Wrap the pool the control plane already owns."""
        self._pool = pool
        self._termination_slots = asyncio.Semaphore(TERMINATION_CONCURRENCY)

    async def create_account(
        self,
        *,
        account_id: str,
        email: str,
        email_normalized: str,
        password_hash: str,
        user_name: str | None = None,
        email_verified_by: EmailVerifiedBy | None = None,
        tos_accepted: bool = False,
        purpose: str | None = None,
    ) -> bool:
        """Create an email-and-password account; ``False`` if the email is taken.

        The email starts unverified, or verified by ``policy`` (verification
        is off: accepted, not proven) or ``operator`` (made on the command
        line). ``purpose`` submits the Agent application at once, as a
        signup that waits for approval does; otherwise the account has not
        applied yet. The approval policy does not decide on an ``operator``'s.
        """
        return await self._create(
            account_id,
            [("email", email, email_normalized, email_verified_by)],
            password_hash=password_hash,
            user_name=user_name,
            tos_accepted=tos_accepted,
            purpose=purpose,
            signs_up=email_verified_by != "operator",
        )

    async def create_login_name_account(
        self,
        *,
        account_id: str,
        login_name: str,
        password_hash: str,
        user_name: str | None = None,
    ) -> bool:
        """Create an account that signs in by login name; ``False`` if the name is taken."""
        return await self._create(
            account_id,
            [("login_name", login_name, login_name, "operator")],
            password_hash=password_hash,
            user_name=user_name,
            tos_accepted=False,
            purpose=None,
        )

    async def create_phone_account(
        self,
        *,
        account_id: str,
        phone: str,
        user_name: str | None,
        tos_accepted: bool,
        purpose: str | None,
    ) -> bool:
        """Create an account proven by a phone code, without a password; ``False`` if taken."""
        return await self._create(
            account_id,
            [("phone", phone, phone, "code")],
            password_hash=None,
            user_name=user_name,
            tos_accepted=tos_accepted,
            purpose=purpose,
            signs_up=True,
        )

    async def create_provider_account(
        self, *, account_id: str, subject: str, identity_key: str
    ) -> bool:
        """Create an account proven by the identity provider, without a password.

        The identity is verified by ``provider``, so the account may sign in at
        once. The Terms are recorded as accepted: the button that starts the
        sign-in says that continuing accepts them. It has not applied for Agent
        use; the provider's own setting may approve it, as the approval policy
        may. ``False`` if the provider account is linked to an account already.
        """
        return await self._create(
            account_id,
            [("provider", subject, identity_key, "provider")],
            password_hash=None,
            user_name=None,
            tos_accepted=True,
            purpose=None,
            signs_up=True,
        )

    async def record_provider_email(self, identity_key: str, email: str | None) -> None:
        """Keep the email the provider names now beside its link; ``None`` when it names none."""
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_local_login_identities SET provider_email = $2 "
                "WHERE kind = 'provider' AND value_normalized = $1 "
                "AND provider_email IS DISTINCT FROM $2",
                identity_key,
                email,
            )

    async def find_provider_account(self, identity_key: str) -> AccountRecord | None:
        """The account linked to an identity provider account, deleted or not, or ``None``."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {ACCOUNT_COLUMNS} {ACCOUNT_FROM} WHERE v.value_normalized = $1",
                identity_key,
            )
        return record(row) if row is not None else None

    async def import_account(
        self,
        *,
        account_id: str,
        identities: list[ImportedIdentity],
        password_hash: str | None,
        user_name: str | None,
        actor_id: str,
    ) -> bool:
        """Create an approved, imported account; ``False`` if any of its identifiers is taken.

        Created and approved in one audited transaction, so a run that stops
        part way leaves each account either absent or approved, never waiting.
        """
        return await self._create(
            account_id,
            [(i.kind, i.value, i.value, "operator" if i.verified else None) for i in identities],
            password_hash=password_hash,
            user_name=user_name,
            tos_accepted=False,
            purpose=None,
            approved_by=actor_id,
        )

    async def _create(
        self,
        account_id: str,
        identities: list[tuple[str, str, str, str | None]],
        *,
        password_hash: str | None,
        user_name: str | None,
        tos_accepted: bool,
        purpose: str | None,
        signs_up: bool = False,
        approved_by: str | None = None,
    ) -> bool:
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                await conn.execute(
                    "INSERT INTO agent_local_accounts (id, user_name, tos_accepted_at) "
                    "VALUES ($1, $2, CASE WHEN $3 THEN NOW() END)",
                    account_id,
                    user_name,
                    tos_accepted,
                )
                for kind, value, normalized, verified_by in identities:
                    # A taken identifier rolls the account back with the transaction.
                    await _insert_identity(
                        conn, account_id, kind, value, normalized, verified_by=verified_by
                    )
                if password_hash is not None:
                    await conn.execute(
                        "INSERT INTO agent_local_password_credentials (account_id, password_hash) "
                        "VALUES ($1, $2)",
                        account_id,
                        password_hash,
                    )
                if approved_by is not None:
                    await conn.execute(
                        "INSERT INTO agent_local_admissions (account_id, status, reviewed_at, "
                        "reviewed_by) VALUES ($1, 'approved', NOW(), $2)",
                        account_id,
                        approved_by,
                    )
                    await write_audit(
                        conn,
                        action="agent.local_account.import",
                        actor_id=approved_by,
                        admin_ip="local",
                        account_id=account_id,
                        details={
                            "to": {"status": "active", "admission": "approved", "is_admin": False},
                            "identities": [kind for kind, *_ in identities],
                            "has_password": password_hash is not None,
                        },
                    )
                elif purpose is None:
                    await conn.execute(
                        "INSERT INTO agent_local_admissions (account_id) VALUES ($1)", account_id
                    )
                else:
                    await conn.execute(
                        "INSERT INTO agent_local_admissions (account_id, status, purpose, "
                        "submitted_at) VALUES ($1, 'pending', $2, NOW())",
                        account_id,
                        purpose,
                    )
                if signs_up:
                    await self._approve_by_policy(
                        conn, account_id, from_provider=identities[0][0] == "provider"
                    )
                return True
        except IdentifierTaken:
            return False

    async def find_login(self, kind: IdentifierKind, normalized: str) -> PasswordLogin | None:
        """The account an identifier signs in to, with its password hash if it has one."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {ACCOUNT_COLUMNS}, c.password_hash {ACCOUNT_FROM} "
                "WHERE a.id = (SELECT account_id FROM agent_local_login_identities "
                "WHERE kind = $1 AND value_normalized = $2)",
                kind,
                normalized,
            )
        if row is None:
            return None
        return PasswordLogin(account=record(row), password_hash=row["password_hash"])

    async def get_account(self, account_id: str) -> AccountRecord | None:
        """Return one account, or ``None``."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                f"SELECT {ACCOUNT_COLUMNS} {ACCOUNT_FROM} WHERE a.id = $1", account_id
            )
        return record(row) if row is not None else None

    async def get_accounts(self, account_ids: list[str]) -> list[AccountRecord]:
        """Return the listed accounts that exist, in one read, in no set order."""
        if not account_ids:
            return []
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {ACCOUNT_COLUMNS} {ACCOUNT_FROM} WHERE a.id = ANY($1::text[])",
                list(account_ids),
            )
        return [record(row) for row in rows]

    async def accounts_by_email(self, emails: set[str]) -> list[AccountRecord]:
        """Return the accounts, closed ones too, that hold one of these lowercased addresses."""
        if not emails:
            return []
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {ACCOUNT_COLUMNS} {ACCOUNT_FROM} WHERE a.id IN "
                "(SELECT account_id FROM agent_local_login_identities "
                "WHERE kind = 'email' AND value_normalized = ANY($1::text[])) "
                "ORDER BY a.created_at, a.id",
                sorted(emails),
            )
        return [record(row) for row in rows]

    async def account_emails(self, account_ids: list[str]) -> dict[str, str]:
        """Return the email of each listed account that has one."""
        if not account_ids:
            return {}
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT account_id, value FROM agent_local_login_identities "
                "WHERE kind = 'email' AND account_id = ANY($1::text[])",
                list(account_ids),
            )
        return {row["account_id"]: row["value"] for row in rows}

    async def list_accounts(
        self,
        *,
        admission_status: str | None,
        limit: int,
        offset: int,
        account_status: str | None = None,
        query: str | None = None,
        sort: str = "created",
        team_id: str | None = None,
        is_admin: bool | None = None,
    ) -> tuple[list[AccountRecord], int]:
        """Return one page of accounts and the filtered total.

        ``sort`` is ``created`` (newest first, the default) or ``last_login``
        (most recently signed in first, never-signed-in last), as
        HybridInference's account list sorts. ``team_id`` keeps the team's
        active members only, ``is_admin`` the administrators or the others.
        """
        term = _like_term(query)
        order = (
            "a.last_login_at DESC NULLS LAST, a.created_at DESC, a.id DESC"
            if sort == "last_login"
            else "a.created_at DESC, a.id DESC"
        )
        where = (
            "WHERE ($1::text IS NULL OR m.status = $1) AND ($2::text IS NULL OR a.status = $2) "
            f"AND {_search_sql('$3')} AND {_TEAM_SQL} "
            "AND ($5::boolean IS NULL OR a.is_admin = $5)"
        )
        filters = (admission_status, account_status, term, team_id, is_admin)
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {ACCOUNT_COLUMNS} {ACCOUNT_FROM} {where} "
                f"ORDER BY {order} LIMIT $6 OFFSET $7",
                *filters,
                limit,
                offset,
            )
            total = await conn.fetchval(f"SELECT count(*) {ACCOUNT_FROM} {where}", *filters)
        return [record(row) for row in rows], int(total)

    async def find_accounts(self, *, query: str, limit: int) -> list[AccountRecord]:
        """Return the newest accounts ``list_accounts`` finds for ``query``, without the total."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"SELECT {ACCOUNT_COLUMNS} {ACCOUNT_FROM} WHERE {_search_sql('$1')} "
                "ORDER BY a.created_at DESC, a.id DESC LIMIT $2",
                _like_term(query),
                limit,
            )
        return [record(row) for row in rows]

    async def account_counts(self) -> dict[str, int]:
        """Accounts per ``status:<s>``, ``admission:<a>`` and their pairs, and ``all``.

        A pair is keyed ``admission:<a>,status:<s>``: access withdrawn from an
        account that is still active is one, which no single state counts.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT 'status:' || a.status AS k, count(*) AS n FROM agent_local_accounts a "
                "GROUP BY a.status UNION ALL "
                "SELECT 'admission:' || m.status, count(*) FROM agent_local_admissions m "
                "GROUP BY m.status UNION ALL "
                "SELECT 'admission:' || m.status || ',status:' || a.status, count(*) "
                "FROM agent_local_admissions m JOIN agent_local_accounts a ON a.id = m.account_id "
                "GROUP BY m.status, a.status"
            )
            total = await conn.fetchval("SELECT count(*) FROM agent_local_accounts")
        counts = {str(row["k"]): int(row["n"]) for row in rows}
        counts["all"] = int(total)
        return counts

    async def last_activity(self, account_ids: list[str]) -> dict[str, datetime]:
        """When each listed account last signed in, started a turn or made an audited change.

        An account with none of the three is left out.
        """
        if not account_ids:
            return {}
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(_LAST_ACTIVE_SQL, list(account_ids))
        return {row["id"]: row["at"] for row in rows if row["at"] is not None}

    async def same_name_accounts(self, account_ids: list[str]) -> dict[str, dict[str, Any]]:
        """The other accounts that have each listed account's name, for its review.

        Names are compared without case and with white space collapsed. Each
        listed account that shares its name maps to ``total``, how many others
        have it, and ``accounts``, the first :data:`SAME_NAME_LISTED` of them
        (administrators first) with the identifier each signs in with. An
        account without a name, or whose name no other account has, is left out.
        """
        if not account_ids:
            return {}
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(_SAME_NAME_SQL, list(account_ids), SAME_NAME_LISTED)
        found: dict[str, dict[str, Any]] = {}
        for row in rows:
            entry = found.setdefault(row["account_id"], {"total": row["total"], "accounts": []})
            entry["accounts"].append(
                {
                    "id": row["id"],
                    "label": row["label"],
                    "provider_email": row["provider_email"],
                    "is_admin": row["is_admin"],
                }
            )
        return found

    async def submit_application(
        self, *, account_id: str, purpose: str
    ) -> tuple[AccountRecord, bool]:
        """Apply, or resubmit after a rejection or revocation; repeating pending is a no-op.

        Resubmitting keeps who decided before (``reviewed_by``). The flag says whether
        this call made the application pending.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            current = await locked_account(conn, account_id)
            if not plan_waitlist_submission(current):
                return current, False
            await conn.execute(
                """
                UPDATE agent_local_admissions
                SET status = 'pending', purpose = $2, review_reason = NULL,
                    submitted_at = NOW(), reviewed_at = NULL
                WHERE account_id = $1
                """,
                account_id,
                purpose,
            )
            await conn.execute(BUMP_VERSION_SQL, account_id)
            return await read_account(conn, account_id), True

    async def apply_admin_action(
        self,
        *,
        account_id: str,
        action: str,
        reason: str | None,
        expected_version: int,
        actor_id: str,
        actor_account_id: str | None,
        admin_ip: str,
    ) -> AdminActionResult:
        """Apply one administrator action and audit it, at the version the admin read.

        Refused (``listed_admin_address``) for what the configured
        administrator address list would grant back, checked on the locked
        account, so every caller is held to it.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            current = await _lock_target_and_actor(conn, account_id, actor_account_id)
            if current.version != expected_version:
                raise AccountVersionConflict(current.version)
            refuse_undone_by_admin_list(current, action, admin_emails())
            if action in ACCESS_GRANTING_ACTIONS:
                await _refuse_grant_while_cleanup_open(conn, account_id)
            if action == "resume" and await _cleanup_open(conn, account_id):
                raise AccountTransitionRefused(
                    "The account's work is still being stopped; try again shortly.",
                    code="access_cleanup_pending",
                )
            edit = plan_admin_action(
                current, action, reason=reason, actor_account_id=actor_account_id
            )
            await self._write_edit(conn, current, edit, actor_id=actor_id)
            await self._open_termination(conn, current, edit, action)
            await write_audit(
                conn,
                action=f"agent.local_account.{action}",
                actor_id=actor_id,
                admin_ip=admin_ip,
                account_id=account_id,
                details=_audit_details(current, edit, current.version + 1),
                reason=reason,
            )
            return AdminActionResult(account=await read_account(conn, account_id), edit=edit)

    @override
    async def _approve_by_policy(
        self, conn: Any, account_id: str, *, from_provider: bool = False
    ) -> None:
        current = await locked_account(conn, account_id)
        if (
            current.status != "active"
            or not current.identity_verified
            or current.admission_status in ("approved", "rejected", "revoked")
            # An earlier decision is an administrator's to change: applying again
            # keeps who made it.
            or current.reviewed_by is not None
        ):
            return
        saved = await saved_settings(conn)
        if from_provider and provider_approves(saved):
            actor_id = PROVIDER_ACTOR
        elif signup_policy(saved).approves(current.email, proven=current.email_proven):
            actor_id = POLICY_ACTOR
        else:
            return
        try:
            await _refuse_grant_while_cleanup_open(conn, account_id)
            edit = plan_admin_action(current, "approve", reason=None, actor_account_id=None)
        except AccountTransitionRefused:
            return
        await self._write_edit(conn, current, edit, actor_id=actor_id)
        await write_audit(
            conn,
            action="agent.local_account.approve",
            actor_id=actor_id,
            admin_ip="local",
            account_id=account_id,
            details=_audit_details(current, edit, current.version + 1),
        )

    async def set_account_values(
        self,
        *,
        account_id: str,
        values: AccountValues,
        expected_version: int,
        actor_id: str,
        actor_account_id: str | None,
        admin_ip: str,
        note: str | None = None,
    ) -> AccountRecord:
        """Set the values that are in ``values``, together; ``note`` says why in the audit record.

        Only those that differ are changed and recorded; where none does, the account and its
        version stay as they are. A deleted account keeps its values in case it is resumed; an
        erased one keeps nothing, so every value is refused.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            current = await _lock_target_and_actor(conn, account_id, actor_account_id)
            if current.version != expected_version:
                raise AccountVersionConflict(current.version)
            if current.erased_at is not None:
                raise AccountTransitionRefused("An erased account keeps no values.")
            after = replace(current, **values)
            if after == current:
                return current
            await conn.execute(
                "UPDATE agent_local_accounts SET admin_note = $2, suspension_message = $3, "
                "max_running_turns = $4, version = version + 1, updated_at = NOW() WHERE id = $1",
                account_id,
                after.admin_note,
                after.suspension_message,
                after.max_running_turns,
            )
            audit = partial(
                write_audit,
                conn,
                actor_id=actor_id,
                admin_ip=admin_ip,
                account_id=account_id,
                reason=note,
            )
            version = current.version + 1
            notes = [
                name
                for name in ("admin_note", "suspension_message")
                if getattr(after, name) != getattr(current, name)
            ]
            if notes:
                await audit(
                    action="agent.local_account.annotate",
                    details={"fields": notes, "version": version},
                )
            if after.max_running_turns != current.max_running_turns:
                await audit(
                    action="agent.local_account.set_running_turns",
                    details={
                        "from": {"running_turns": _cap_in_words(current.max_running_turns)},
                        "to": {"running_turns": _cap_in_words(after.max_running_turns)},
                        "version": version,
                    },
                )
            return await read_account(conn, account_id)

    async def running_turn_exceptions_exist(self) -> bool:
        """Whether any account has a cap on running turns of its own."""
        async with self._pool.acquire() as conn:
            return bool(
                await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM agent_local_accounts "
                    "WHERE max_running_turns IS NOT NULL)"
                )
            )

    async def delete_own_account(
        self, *, account_id: str, expected_version: int, admin_ip: str
    ) -> AccountRecord:
        """Delete the caller's account at the version its owner confirmed.

        Raises:
            AccountVersionConflict: It changed after the owner confirmed.
            SelfDeleteRefused: An administrator, or not active.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            current = await locked_account(conn, account_id)
            if current.version != expected_version:
                raise AccountVersionConflict(current.version)
            edit = plan_self_deletion(current)
            await self._write_edit(conn, current, edit, actor_id=f"self:{account_id}")
            await self._open_termination(conn, current, edit, "delete")
            await write_audit(
                conn,
                action="agent.local_account.self_delete",
                actor_id=f"self:{account_id}",
                admin_ip=admin_ip,
                account_id=account_id,
                details=_audit_details(current, edit, current.version + 1),
            )
            return await read_account(conn, account_id)

    async def erase_account(
        self,
        *,
        account_id: str,
        actor_id: str,
        actor_account_id: str | None,
        admin_ip: str,
    ) -> ErasureResult:
        """Erase a deleted account and all its Agent data; its id stays as a tombstone.

        Refused (``erase_blocked``) until the account is deleted, its
        termination is acknowledged, none of its turns is queued, running or
        resident and every sandbox it owns is deleted, or left on a host that
        was removed from the pool, or when erasing would
        touch another owner's row; (``host_cleanup_pending``) while a host
        still has to clean up one of its environment runs, or may hold a
        container one of its sandboxes left there when it moved
        (:func:`cloud_agent.application.accounts.account_erasure.erase_account` asks it); and
        (``team_transfer_required``) while it owns a team other members use.
        Then, in one transaction, its teams are settled and every row of its
        Agent data goes (:mod:`cloud_agent.storage._sql.local_erasure`), with
        its identifiers (freed for new accounts), password, sessions,
        browsers, links, codes, sign-in events and mail recipients. The
        account row stays, erased: it signs in nowhere and cannot be resumed,
        and its id never names anything again. The admin audit trail keeps
        every row about it, with the names they were written with, and a
        fresh row records the erasure.

        Raises:
            SandboxCopiesHeld: Only containers that moved sandboxes left are in the way: every
                row could be erased, and none was.
            AccountTransitionRefused: The codes above.
        """
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                current = await _lock_target_and_actor(conn, account_id, actor_account_id)
                await _require_erasable(conn, current)
                closed_at = await conn.fetchval(
                    "SELECT deleted_at FROM agent_local_accounts WHERE id = $1", account_id
                )
                await require_hosts_clean(conn, account_id)
                teams = await settle_teams(conn, account_id)
                retained = await retained_archives(conn, account_id)
                snapshots = await retained_snapshots(conn, account_id)
                await require_sandboxes_deleted(conn, account_id)
                await require_no_copies(conn, account_id)
                holders = await account_holders(conn, account_id)
                deleted = await erase_owner_rows(conn, account_id)
                await self._erase_identity(conn, account_id)
                if holders.asked:
                    # The rows can go, so the containers may be deleted; this erasure is undone.
                    await conn.execute("SET CONSTRAINTS ALL IMMEDIATE")
                    raise SandboxCopiesHeld(holders.asked, closed_at)
                await write_audit(
                    conn,
                    action="agent.local_account.erase",
                    actor_id=actor_id,
                    admin_ip=admin_ip,
                    account_id=account_id,
                    details={
                        "version": current.version + 1,
                        "rows": deleted,
                        "retained_archives": retained,
                        "retained_snapshots": snapshots,
                        "left_on_removed_hosts": holders.left,
                        **teams,
                    },
                )
                return ErasureResult(
                    account=await read_account(conn, account_id),
                    deleted=deleted,
                    retained_archives=retained,
                    retained_snapshots=snapshots,
                    left_on_removed_hosts=holders.left,
                    deleted_teams=teams["deleted_teams"],
                    handed_environments=teams["handed_environments"],
                )
        except ErasureBlocked as exc:
            raise AccountTransitionRefused(str(exc), code=exc.code) from None
        except asyncpg.ForeignKeyViolationError as exc:
            where = getattr(exc, "table_name", None)
            raise AccountTransitionRefused(
                "The account's data is still referenced"
                + (f" by {where}" if where else " elsewhere")
                + " and cannot be erased.",
                code="erase_blocked",
            ) from None

    async def record_no_copies(
        self, *, account_id: str, closed_at: datetime, host: str, sandboxes: Collection[str]
    ) -> None:
        """Note that ``host`` confirmed holding no container of the account's ``sandboxes``.

        Erasure does not ask it about them again until they were on it again. Does nothing once the
        account was reopened after ``closed_at``: a sandbox may have moved there after the answer.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await record_no_copies(
                conn, account_id, closed_at=closed_at, host=host, sandboxes=sandboxes
            )

    async def _erase_identity(self, conn: Any, account_id: str) -> None:
        # Before the identities, which name the events recorded without the account.
        await delete_login_events(conn, account_id)
        for table in (
            "agent_local_login_identities",
            "agent_local_password_credentials",
            "agent_local_sessions",
            "agent_local_auth_tokens",
            "agent_local_broadcast_recipients",
        ):
            await conn.execute(f"DELETE FROM {table} WHERE account_id = $1", account_id)
        await conn.execute("DELETE FROM agent_local_phone_codes WHERE account_key = $1", account_id)
        await conn.execute(
            "UPDATE agent_local_accounts SET erased_at = coalesce(erased_at, NOW()), "
            "user_name = NULL, admin_note = NULL, suspension_message = NULL, "
            "tos_accepted_at = NULL, locale = NULL, locale_chosen_at = NULL, "
            "last_login_at = NULL, max_running_turns = NULL, "
            "version = version + 1, updated_at = NOW() WHERE id = $1",
            account_id,
        )
        await conn.execute(
            "UPDATE agent_local_admissions SET purpose = '', review_reason = NULL "
            "WHERE account_id = $1",
            account_id,
        )

    async def _open_termination(
        self, conn: Any, current: AccountRecord, edit: AdmissionEdit, action: str
    ) -> None:
        if edit.ends_access:
            await conn.execute(
                "INSERT INTO agent_local_access_terminations (account_id, generation, action) "
                "VALUES ($1, $2, $3)",
                current.id,
                current.version + 1,
                "delete" if edit.account_status == "deleted" else action,
            )

    async def _write_edit(
        self, conn: Any, current: AccountRecord, edit: AdmissionEdit, *, actor_id: str
    ) -> None:
        await conn.execute(
            "UPDATE agent_local_accounts SET status = $2, is_admin = $3, "
            "deleted_at = CASE WHEN $2 = 'deleted' THEN coalesce(deleted_at, NOW()) END, "
            "version = version + 1, updated_at = NOW() WHERE id = $1",
            current.id,
            edit.account_status,
            edit.is_admin,
        )
        await conn.execute(
            """
            UPDATE agent_local_admissions
            SET status = $2,
                review_reason = CASE WHEN $3 THEN $4 ELSE review_reason END,
                reviewed_at = CASE WHEN $3 THEN NOW() ELSE reviewed_at END,
                reviewed_by = CASE WHEN $3 THEN $5 ELSE reviewed_by END
            WHERE account_id = $1
            """,
            current.id,
            edit.admission_status,
            edit.reviewed,
            edit.review_reason,
            actor_id,
        )
        if edit.account_status == "deleted":
            # Its browsers before its sessions: the order a sign-in takes.
            await conn.execute(
                "SELECT 1 FROM agent_local_browser_sessions WHERE id IN (SELECT browser_id FROM "
                "agent_local_browser_accounts WHERE account_id = $1) ORDER BY id FOR UPDATE",
                current.id,
            )
        if edit.account_status == "deleted" or (
            edit.account_status != "active" and current.status == "active"
        ):
            await conn.execute(REVOKE_SESSIONS_SQL, current.id, edit.account_status)
        if edit.account_status == "deleted":
            await conn.execute(
                "DELETE FROM agent_local_browser_accounts WHERE account_id = $1", current.id
            )
            await conn.execute(
                "UPDATE agent_local_browser_sessions SET active_account_id = NULL "
                "WHERE active_account_id = $1",
                current.id,
            )
            await conn.execute(
                "UPDATE agent_local_auth_tokens SET consumed_at = NOW() "
                "WHERE account_id = $1 AND consumed_at IS NULL",
                current.id,
            )
            await conn.execute(
                "DELETE FROM agent_local_phone_codes WHERE account_key = $1", current.id
            )

    async def promote_listed_admin(self, *, account_id: str, actor_id: str) -> AccountRecord | None:
        """Make an account whose verified email is a configured admin address an administrator.

        HybridInference's ``ADMIN_EMAILS`` seed: the account is approved (when
        it is not yet) and granted administration, each audited as
        ``actor_id``, in one transaction. ``None`` when nothing changed: not
        active, no proven email (one accepted because verification is off
        does not count), already an administrator, or an earlier
        revocation's cleanup is still open.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            try:
                current = await locked_account(conn, account_id)
            except AccountNotFound:
                return None
            if (
                current.is_admin
                or current.status != "active"
                or not (current.email and current.email_proven and current.identity_verified)
            ):
                return None
            try:
                await _refuse_grant_while_cleanup_open(conn, account_id)
            except AccountTransitionRefused:
                return None
            for action in (
                ("grant_admin",)
                if current.admission_status == "approved"
                else ("approve", "grant_admin")
            ):
                edit = plan_admin_action(current, action, reason=None, actor_account_id=None)
                await self._write_edit(conn, current, edit, actor_id=actor_id)
                await write_audit(
                    conn,
                    action=f"agent.local_account.{action}",
                    actor_id=actor_id,
                    admin_ip="local",
                    account_id=account_id,
                    details=_audit_details(current, edit, current.version + 1),
                )
                current = await read_account(conn, account_id)
            return current

    async def set_locale(
        self, *, account_id: str, locale: str, chosen_at: datetime
    ) -> tuple[str | None, datetime | None]:
        """Store the interface language if it is the most recent choice; the one kept.

        A choice made earlier than the stored one (on another browser
        meanwhile) is not written, in the same statement as the comparison,
        so overlapping requests cannot leave the older choice.
        """
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_local_accounts SET locale = $2, locale_chosen_at = $3 "
                "WHERE id = $1 AND (locale_chosen_at IS NULL OR locale_chosen_at < $3)",
                account_id,
                locale,
                chosen_at,
            )
            row = await conn.fetchrow(
                "SELECT locale, locale_chosen_at FROM agent_local_accounts WHERE id = $1",
                account_id,
            )
        if row is None:
            raise AccountNotFound(account_id)
        return row["locale"], row["locale_chosen_at"]

    async def hit_rate_limit(
        self, *, bucket: str, key_hash: bytes, window_s: int, limit: int
    ) -> float:
        """Count one attempt; seconds until the window reopens if over ``limit``, else 0."""
        async with self._pool.acquire() as conn:
            hits, remaining = await count_hit(
                conn, bucket=bucket, key_hash=key_hash, window_s=window_s
            )
            if hits == 1:
                await conn.execute(
                    "DELETE FROM agent_local_auth_rate_limits WHERE ctid IN ("
                    "SELECT ctid FROM agent_local_auth_rate_limits "
                    "WHERE window_end < NOW() LIMIT 200)"
                )
        return 0.0 if hits <= limit else remaining

    @contextlib.asynccontextmanager
    async def termination_lock(self, account_id: str) -> AsyncIterator[bool]:
        """Hold the account's termination lock for a whole pass; ``False`` if another holds it.

        Session-level, on a connection kept for the pass, so it spans the host
        calls between the pass's transactions. At most
        :data:`TERMINATION_CONCURRENCY` passes hold one at a time, so the
        queries a pass makes on other connections always find one free. The
        lock is released however the pass ends, cancellation included, and a
        connection whose release is uncertain is reset or closed rather than
        returned to the pool holding it.
        """
        key = termination_lock_key(account_id)
        async with self._termination_slots, self._pool.acquire() as conn:
            known_free = False
            try:
                held = bool(
                    await conn.fetchval(f"SELECT pg_try_advisory_lock({LOCK_KEY_SQL})", key)
                )
                known_free = not held
                yield held
            finally:
                if not known_free:
                    await finish_lock_cleanup(conn, key)

    async def reopen_termination(self, account_id: str) -> bool:
        """Open (or reopen) a termination at the account's version, if it has no access.

        For work that outlived a pass: a terminal opened by a request admitted
        before the revocation. The open record is what the enforcement pass
        retries, and what keeps re-approval waiting until it is cleaned up.
        Each reopen bumps the record's revision, so a pass already under way,
        which read the earlier revision, cannot close it.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            try:
                current = await locked_account(conn, account_id)
            except AccountNotFound:
                return False
            if permissions_for(current):
                return False
            action = {"suspended": "suspend", "deleted": "delete"}.get(current.status, "revoke")
            await conn.execute(
                """
                INSERT INTO agent_local_access_terminations AS r (account_id, generation, action)
                VALUES ($1, $2, $3)
                ON CONFLICT (account_id, generation)
                DO UPDATE SET completed_at = NULL, last_outcome = 'reopened',
                              revision = r.revision + 1, last_attempt_at = NULL,
                              created_at = CASE WHEN r.completed_at IS NULL
                                                THEN r.created_at ELSE NOW() END,
                              reported_at = CASE WHEN r.completed_at IS NULL
                                                 THEN r.reported_at END
                """,
                account_id,
                current.version,
                action,
            )
            return True

    async def open_terminations(self, *, limit: int) -> list[tuple[str, int]]:
        """Cleanups not yet acknowledged that are due again, as ``(account, generation)``.

        One open for more than ten minutes is due less and less often, down to every ten
        minutes; reopening it makes it due at once. Never attempted first, then the longest
        since their last attempt, so one that keeps failing takes its turn behind the others.
        """
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT account_id, generation FROM agent_local_access_terminations "
                f"WHERE completed_at IS NULL AND {TERMINATION_DUE_SQL} "
                "ORDER BY last_attempt_at NULLS FIRST, created_at, account_id LIMIT $1",
                limit,
            )
        return [(row["account_id"], int(row["generation"])) for row in rows]

    async def begin_termination_attempt(
        self, *, account_id: str, generation: int
    ) -> TerminationAttempt | None:
        """Count one cleanup attempt before it starts; ``None`` without such a record.

        Counted at the start, so an attempt that hangs, fails or is cut off counts too.
        """
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "UPDATE agent_local_access_terminations "
                "SET attempts = attempts + 1, last_attempt_at = NOW() "
                "WHERE account_id = $1 AND generation = $2 "
                "RETURNING revision, last_outcome, NOW() - created_at AS open_for, "
                "NOW() - reported_at AS reported_for",
                account_id,
                generation,
            )
        if row is None:
            return None
        return TerminationAttempt(
            revision=int(row["revision"]),
            last_outcome=row["last_outcome"],
            open_for=row["open_for"],
            reported_for=row["reported_for"],
        )

    async def note_termination_reported(self, *, account_id: str, generation: int) -> None:
        """Note that the operator was told now that this record stays open."""
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_local_access_terminations SET reported_at = NOW() "
                "WHERE account_id = $1 AND generation = $2 AND completed_at IS NULL",
                account_id,
                generation,
            )

    async def record_termination_attempt(
        self, *, account_id: str, generation: int, revision: int, complete: bool, outcome: str
    ) -> bool:
        """Record how an attempt ended; close the record only at the revision the pass read.

        The comparison is made under the row's lock in the UPDATE itself, so a
        reopen that commits first is seen here and a later one reopens a
        closed record. Returns whether the record is now closed.
        """
        async with self._pool.acquire() as conn:
            closed = await conn.fetchval(
                """
                UPDATE agent_local_access_terminations
                SET last_outcome = CASE WHEN $4 AND revision <> $5 THEN 'reopened' ELSE $3 END,
                    completed_at = CASE WHEN $4 AND revision = $5 THEN NOW() ELSE NULL END
                WHERE account_id = $1 AND generation = $2 AND completed_at IS NULL
                RETURNING completed_at IS NOT NULL
                """,
                account_id,
                generation,
                outcome,
                complete,
                revision,
            )
            if closed is None:
                # Already closed, by an earlier pass at this revision.
                closed = await conn.fetchval(
                    "SELECT completed_at IS NOT NULL FROM agent_local_access_terminations "
                    "WHERE account_id = $1 AND generation = $2",
                    account_id,
                    generation,
                )
        return bool(closed)

    async def accounts_with_ended_access(self, *, limit: int) -> list[str]:
        """Accounts without Agent use that still have queued, running or resident work."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(
                f"""
                SELECT a.id {ACCOUNT_FROM}
                WHERE {ACCESS_ENDED_SQL}
                  AND (
                    EXISTS (
                        SELECT 1 FROM agent_jobs j
                        WHERE j.user_id = a.id AND j.state IN ('queued', 'running')
                          AND NOT (j.state = 'running' AND j.cancel_requested)
                    )
                    OR EXISTS (
                        SELECT 1 FROM agent_threads t
                        JOIN agent_thread_sandbox_memberships sm ON sm.thread_id = t.id
                        WHERE t.user_id = a.id AND sm.residency_status <> 'none'
                    )
                  )
                ORDER BY a.id LIMIT $1
                """,
                limit,
            )
        return [row["id"] for row in rows]
