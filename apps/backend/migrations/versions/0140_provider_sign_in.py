"""Let an account sign in through the configured identity provider.

An account may hold one more sign-in identity, of kind ``provider``: the
subject the provider's identity token names, normalized as
``<issuer> <subject>`` so that one account here answers to one account at one
issuer (``docs/agents/specs/2026-12-06-provider-sign-in.md``). The provider's
signed token is what verified it (``verified_by = 'provider'``), so the shared
access view ``agent_local_account_access`` counts it as a verified identity
unchanged. Sign-in events gain the method ``provider``, and phone codes the
purpose ``link_provider``, with which an owner confirms linking the provider.

Only check constraints change, each replaced in its table's own statement. No
row is written, and every existing row meets the wider checks, so the scan that
validates them is the only work. The control plane being replaced never writes
the new kind or method and keeps serving. Each lock is waited for at most five
seconds; on a timeout nothing changes and the migration can be applied again.

The downgrade refuses while an account linked to the provider has no other
way to sign in (a phone, or a password with a login name or a verified email,
as unlinking requires), as ``0109_local_account_parity``'s refuses rather than
drop an account that signs in some other way. Otherwise it deletes every
provider identity, provider sign-in event and ``link_provider`` phone code,
then restores the checks as ``0109`` made them.

Revision ID: 0140_provider_sign_in
Revises: 0139_owner_wake_after_commit
"""

from __future__ import annotations

from alembic import op

revision = "0140_provider_sign_in"
down_revision = "0139_owner_wake_after_commit"
branch_labels = None
depends_on = None

#: ``LOCAL``: it ends with the revision's own transaction (``transaction_per_migration``).
_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

#: As ``0109_local_account_parity`` froze them.
_LOGIN_NAME_RE = "^[a-z0-9][a-z0-9_.-]{2,31}$"
_PHONE_RE = "^\\+[1-9][0-9]{7,14}$"

_IDENTITIES = "agent_local_login_identities"
_EVENTS = "agent_local_login_events"
_CODES = "agent_local_phone_codes"

_FORMAT_0109 = f"""
    (kind = 'email' AND position('@' IN value_normalized) > 1
        AND value_normalized = lower(value_normalized)
        AND length(value_normalized) <= 320)
    OR (kind = 'login_name' AND value_normalized ~ '{_LOGIN_NAME_RE}'
        AND verified_at IS NOT NULL)
    OR (kind = 'phone' AND value_normalized ~ '{_PHONE_RE}'
        AND value = value_normalized AND verified_at IS NOT NULL)
"""

#: The subject is ``value``; ``value_normalized`` is the issuer, one space, and
#: the subject. Issuers hold no space, so the first one splits the two.
_FORMAT_PROVIDER = """
    OR (kind = 'provider' AND verified_by = 'provider'
        AND position(' ' IN value_normalized) > 1
        AND right(value_normalized, length(value) + 1) = ' ' || value
        AND length(value_normalized) <= 1024)
"""


#: Unlinking's rule (``CredentialsMixin.unlink_provider``), for every linked account at once.
_DOWNGRADE_GUARD = f"""
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM {_IDENTITIES} link
        WHERE link.kind = 'provider'
          AND NOT EXISTS (
              SELECT 1 FROM {_IDENTITIES} i
              WHERE i.account_id = link.account_id AND i.kind = 'phone')
          AND NOT (
              EXISTS (
                  SELECT 1 FROM agent_local_password_credentials c
                  WHERE c.account_id = link.account_id)
              AND EXISTS (
                  SELECT 1 FROM {_IDENTITIES} i
                  WHERE i.account_id = link.account_id
                    AND (i.kind = 'login_name'
                         OR (i.kind = 'email' AND i.verified_at IS NOT NULL))))
    ) THEN
        RAISE EXCEPTION 'refusing to downgrade: an account signs in only with the sign-in provider';
    END IF;
END
$$
"""


def _replace(table: str, constraint: str, check: str) -> None:
    op.execute(
        f"ALTER TABLE {table} DROP CONSTRAINT {constraint}, "
        f"ADD CONSTRAINT {constraint} CHECK ({check})"
    )


def _identity_checks(*, provider: bool) -> None:
    kinds = "'email', 'login_name', 'phone'" + (", 'provider'" if provider else "")
    verifiers = "'link', 'code', 'operator', 'policy'" + (", 'provider'" if provider else "")
    _replace(_IDENTITIES, f"{_IDENTITIES}_kind_check", f"kind IN ({kinds})")
    _replace(_IDENTITIES, f"{_IDENTITIES}_verified_by_check", f"verified_by IN ({verifiers})")
    _replace(
        _IDENTITIES,
        f"{_IDENTITIES}_check1",
        _FORMAT_0109 + (_FORMAT_PROVIDER if provider else ""),
    )


def _method_check(*, provider: bool) -> None:
    methods = "'password', 'phone', 'setup'" + (", 'provider'" if provider else "")
    _replace(_EVENTS, f"{_EVENTS}_method_check", f"method IN ({methods})")


def _purpose_check(*, provider: bool) -> None:
    purposes = "'signup', 'login', 'bind', 'delete_account', 'bind_email', 'set_password'" + (
        ", 'link_provider'" if provider else ""
    )
    _replace(_CODES, f"{_CODES}_purpose_check", f"purpose IN ({purposes})")


def upgrade() -> None:
    """Admit provider identities, provider sign-in events and link confirmation codes."""
    op.execute(_LOCK_TIMEOUT_SQL)
    _identity_checks(provider=True)
    _method_check(provider=True)
    _purpose_check(provider=True)


def downgrade() -> None:
    """Delete what only provider sign-in writes, and restore the checks of ``0109``.

    Refused while an account would be left with no way to sign in.
    """
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_DOWNGRADE_GUARD)
    op.execute(f"DELETE FROM {_IDENTITIES} WHERE kind = 'provider'")
    op.execute(f"DELETE FROM {_EVENTS} WHERE method = 'provider'")
    op.execute(f"DELETE FROM {_CODES} WHERE purpose = 'link_provider'")
    _identity_checks(provider=False)
    _method_check(provider=False)
    _purpose_check(provider=False)
