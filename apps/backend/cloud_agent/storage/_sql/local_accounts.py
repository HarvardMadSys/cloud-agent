"""What every local-account repository statement shares: the account read and its locks.

Lock order: an account row first (``FOR UPDATE`` for an edit, ``FOR SHARE`` for
opening a session), then its admission, identities, credential, sessions and
tokens. Every writer that can race another takes the account row, so a
suspension and a sign-in, or a password change and a sign-in, serialize on it
rather than leaving a session the revocation could not see. Two accounts are
locked in id order.

Whether an account's identity is verified, may sign in or may use Agent is
read from the view ``agent_local_account_access``, which every SQL gate
shares. No statement here derives it again from one identity kind.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.accounts.policy import signup_policy
from cloud_agent.domain.accounts import AccountNotFound, AccountRecord
from cloud_agent.settings import text_setting
from cloud_agent.storage._sql.admin_audit import insert_audit_row
from cloud_agent.storage._sql.documents import saved_settings

if TYPE_CHECKING:
    from cloud_agent.domain.signup_domains import SignupPolicy

ACCOUNT_COLUMNS = """
    a.id, e.value AS email, (e.verified_at IS NOT NULL) AS email_verified,
    coalesce(e.verified_by IN ('link', 'operator'), FALSE) AS email_proven,
    n.value AS login_name, p.value AS phone, (c.account_id IS NOT NULL) AS has_password,
    x.identity_verified, a.status, a.is_admin, a.version, a.created_at,
    m.status AS admission_status, m.purpose, m.review_reason, m.submitted_at, m.reviewed_at,
    a.user_name, a.admin_note, a.suspension_message, a.last_login_at, a.deleted_at,
    a.erased_at, a.locale, a.locale_chosen_at, m.reviewed_by,
    v.value_normalized AS provider_key, v.provider_email,
    coalesce(v.owner_proven, TRUE) AS provider_proven, a.max_running_turns
"""

ACCOUNT_FROM = """
    FROM agent_local_accounts a
    JOIN agent_local_admissions m ON m.account_id = a.id
    JOIN agent_local_account_access x ON x.account_id = a.id
    LEFT JOIN agent_local_login_identities e ON e.account_id = a.id AND e.kind = 'email'
    LEFT JOIN agent_local_login_identities n ON n.account_id = a.id AND n.kind = 'login_name'
    LEFT JOIN agent_local_login_identities p ON p.account_id = a.id AND p.kind = 'phone'
    LEFT JOIN agent_local_login_identities v ON v.account_id = a.id AND v.kind = 'provider'
    LEFT JOIN agent_local_password_credentials c ON c.account_id = a.id
"""

REVOKE_SESSIONS_SQL = """
UPDATE agent_local_sessions SET revoked_at = NOW(), revoke_reason = $2
WHERE account_id = $1 AND revoked_at IS NULL
"""

#: Every session of the account except one (the caller's own).
REVOKE_OTHER_SESSIONS_SQL = """
UPDATE agent_local_sessions SET revoked_at = NOW(), revoke_reason = $2
WHERE account_id = $1 AND revoked_at IS NULL AND id IS DISTINCT FROM $3
"""

#: The owner signed in with the linked provider account, so it is a way in of theirs.
PROVE_PROVIDER_SQL = """
UPDATE agent_local_login_identities SET owner_proven = TRUE
WHERE account_id = $1 AND kind = 'provider' AND value_normalized = $2 AND NOT owner_proven
"""

BUMP_VERSION_SQL = """
UPDATE agent_local_accounts SET version = version + 1, updated_at = NOW() WHERE id = $1
"""

#: Whether the account's work is still being stopped: a termination record its
#: enforcement pass has not closed. It refuses approval, resuming and erasure.
TERMINATION_OPEN_SQL = """
SELECT EXISTS (SELECT 1 FROM agent_local_access_terminations
               WHERE account_id = $1 AND completed_at IS NULL)
"""

#: Whether an open termination record may be tried again. Every pass tries one opened in the last
#: ten minutes; an older one waits a tenth of the time it has been open, at most ten minutes.
TERMINATION_DUE_SQL = """(
    last_attempt_at IS NULL OR last_attempt_at < created_at + INTERVAL '10 minutes'
    OR last_attempt_at + LEAST((last_attempt_at - created_at) / 10, INTERVAL '10 minutes') <= NOW()
)"""

#: An account without Agent use, by the shared access view.
ACCESS_ENDED_SQL = "NOT x.has_use"


class NotBindable(Exception):
    """An account may not bind an address now; raised to roll its transaction back."""


def record(row: Any) -> AccountRecord:
    """The account a row of :data:`ACCOUNT_COLUMNS` describes."""
    return AccountRecord(
        id=row["id"],
        email=row["email"],
        email_verified=bool(row["email_verified"]),
        email_proven=bool(row["email_proven"]),
        status=row["status"],
        is_admin=row["is_admin"],
        version=int(row["version"]),
        created_at=row["created_at"],
        admission_status=row["admission_status"],
        purpose=row["purpose"],
        review_reason=row["review_reason"],
        submitted_at=row["submitted_at"],
        reviewed_at=row["reviewed_at"],
        identity_verified=bool(row["identity_verified"]),
        login_name=row["login_name"],
        phone=row["phone"],
        has_password=bool(row["has_password"]),
        user_name=row["user_name"],
        admin_note=row["admin_note"],
        suspension_message=row["suspension_message"],
        last_login_at=row["last_login_at"],
        deleted_at=row["deleted_at"],
        erased_at=row["erased_at"],
        locale=row["locale"],
        locale_chosen_at=row["locale_chosen_at"],
        reviewed_by=row["reviewed_by"],
        provider_key=row.get("provider_key"),
        provider_email=row.get("provider_email"),
        provider_proven=row.get("provider_proven", True),
        max_running_turns=row["max_running_turns"],
    )


async def lock_account_row(conn: Any, account_id: str, *, mode: str = "UPDATE") -> bool:
    """Lock the account row alone; whether it exists.

    Alone, and before anything about the account is read: a statement that
    joined the other tables while it waited for the lock would see their rows
    as they were before the writer it waited for, under Read Committed.
    """
    return bool(
        await conn.fetchval(
            f"SELECT 1 FROM agent_local_accounts WHERE id = $1 FOR {mode}", account_id
        )
    )


async def read_account(conn: Any, account_id: str) -> AccountRecord:
    """The account as of this statement; :class:`AccountNotFound` if it is gone."""
    row = await conn.fetchrow(
        f"SELECT {ACCOUNT_COLUMNS} {ACCOUNT_FROM} WHERE a.id = $1", account_id
    )
    if row is None:
        raise AccountNotFound(account_id)
    return record(row)


async def locked_account(conn: Any, account_id: str) -> AccountRecord:
    """Lock the account row, then read it afresh under the lock."""
    if not await lock_account_row(conn, account_id):
        raise AccountNotFound(account_id)
    return await read_account(conn, account_id)


async def count_hit(conn: Any, *, bucket: str, key_hash: bytes, window_s: int) -> tuple[int, float]:
    """Count one hit in the current fixed window: its hits so far, and the seconds it has left."""
    row = await conn.fetchrow(
        """
        WITH w AS (
            SELECT to_timestamp(floor(extract(epoch FROM NOW()) / $3) * $3) AS start
        )
        INSERT INTO agent_local_auth_rate_limits
            (bucket, key_hash, window_start, window_end, hits)
        SELECT $1, $2, w.start, w.start + make_interval(secs => $3), 1 FROM w
        ON CONFLICT (bucket, key_hash, window_start)
        DO UPDATE SET hits = agent_local_auth_rate_limits.hits + 1
        RETURNING hits, extract(epoch FROM window_end - NOW()) AS remaining
        """,
        bucket,
        key_hash,
        int(window_s),
    )
    return int(row["hits"]), max(1.0, float(row["remaining"]))


async def delete_login_events(conn: Any, account_id: str) -> int:
    """Delete an account's sign-in events, also those recorded without its id; how many.

    An attempt refused before the account was looked up is recorded under the identifier
    alone. Each kind is matched in the form its sign-in route records.

    A phone number typed into the password box is recorded as it was typed. It is matched as
    ``normalize_phone`` reads it: without spaces, brackets and hyphens, and with or without the
    default country code. An event that is another account's login name stays.
    """
    # The class is Python's ``\s``: PostgreSQL's leaves out the no-break spaces and some controls.
    # The phone's forms are read once, not once for each event that names no account.
    status = await conn.execute(
        r"""
        WITH phone AS (
            SELECT value_normalized AS number,
                   CASE WHEN $2::text <> '' AND starts_with(value_normalized, '+' || $2)
                        THEN substr(value_normalized, length($2) + 2) END AS national
            FROM agent_local_login_identities WHERE account_id = $1 AND kind = 'phone'
        )
        DELETE FROM agent_local_login_events e
        WHERE e.account_id = $1
           OR (e.account_id IS NULL AND e.identifier IN (
                SELECT left(CASE kind WHEN 'email' THEN value_normalized
                                      WHEN 'login_name' THEN 'raw:' || value_normalized
                                      WHEN 'phone' THEN 'phone:' || value_normalized
                                      WHEN 'provider' THEN 'provider:' || value END, 320)
                FROM agent_local_login_identities WHERE account_id = $1))
           OR (e.account_id IS NULL
               AND (SELECT count(*) FROM phone) > 0
               AND regexp_replace(
                    e.identifier, '[\s\u001c-\u001f\u0085\u00a0\u2007\u202f()-]', '', 'g'
                   ) = ANY(ARRAY(SELECT 'raw:' || number FROM phone
                                 UNION ALL SELECT 'raw:' || national FROM phone))
               AND NOT EXISTS (
                SELECT 1 FROM agent_local_login_identities other
                WHERE other.kind = 'login_name' AND other.account_id <> $1
                  AND e.identifier = 'raw:' || other.value_normalized))
        """,
        account_id,
        text_setting("accounts.sms_default_country_code").strip(),
    )
    return int(status.split()[-1])


async def saved_signup_policy(conn: Any) -> SignupPolicy:
    """Whom the settings approve without an administrator, as they are saved now."""
    return signup_policy(await saved_settings(conn))


async def write_audit(
    conn: Any,
    *,
    action: str,
    actor_id: str,
    admin_ip: str,
    account_id: str | None,
    details: dict[str, Any],
    reason: str | None = None,
) -> None:
    """One audit row in the caller's transaction. ``details`` never holds a credential.

    A failed write is logged and counted, never raised.
    """
    await insert_audit_row(
        conn,
        action=action,
        actor_id=actor_id,
        admin_ip=admin_ip,
        target_user_id=account_id,
        details=details,
        reason=reason,
    )
