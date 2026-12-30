"""Carry the sign-up domains over into the settings, and keep both the same.

The domains that need no approval become the setting ``accounts.signup_domains``, a text such as
``example.edu, *.lab.edu``. This release reads the setting alone.

The control plane this release replaces reads and writes ``agent_local_signup_domains``, before it
is replaced and after a rollback, so the table stays until a later release drops it. Triggers keep
the two the same, in the transaction of the change:

- A domain that the earlier release adds or removes changes the setting too, and raises the
  revision of the settings, by which this release notices.
- A save of the setting adds and removes rows. ``created_by`` is then ``settings``: the audit log
  says who saved it.

A change to the table takes the lock of the settings row first, as a save of the settings does, so
that neither waits for the other. A change that a trigger made fires none of them
(``pg_trigger_depth()``). The functions find the tables also in a session without a search path,
such as the one that restores a dump.

The setting is written only where there are domains. The triggers come before the copy and lock both
tables until the revision ends, so no domain that is added meanwhile is missed. The revision waits at
most ``lock_timeout`` (five seconds) for each lock and otherwise fails with nothing changed. The
control plane this release replaces serves on this revision unchanged: it keeps a setting that it
does not know.

The downgrade drops the triggers. The table has every domain. The setting stays as it is: a control
plane of this release that still serves would read a missing one as an empty list, which approves
everybody. Until it is stopped it does not see what the table is changed to. The control plane from
before ignores the setting and keeps it, and the next upgrade writes it from the table.

Revision ID: 0208_sign_up_domains_setting
Revises: 0207_given_up_indexes
"""

from __future__ import annotations

from alembic import op

revision = "0208_sign_up_domains_setting"
down_revision = "0207_given_up_indexes"
branch_labels = None
depends_on = None

_LOCK_TIMEOUT_SQL = "SET LOCAL lock_timeout = '5s'"

_FROM_TABLE_SQL = """
CREATE OR REPLACE FUNCTION agent_signup_domains_to_setting() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path FROM CURRENT
    AS $$
        DECLARE
            listed TEXT;
        BEGIN
            PERFORM 1 FROM agent_settings WHERE id FOR UPDATE;
            IF TG_WHEN = 'BEFORE' THEN
                RETURN NULL;
            END IF;
            SELECT COALESCE(string_agg(
                       CASE WHEN is_wildcard THEN '*.' || domain ELSE domain END,
                       ', ' ORDER BY domain COLLATE "C", is_wildcard), '')
            INTO listed FROM agent_local_signup_domains;
            UPDATE agent_settings
            SET revision = revision + 1, updated_at = NOW(),
                "values" = "values" || jsonb_build_object('accounts.signup_domains', listed)
            WHERE id AND COALESCE("values" ->> 'accounts.signup_domains', '') <> listed;
            RETURN NULL;
        END;
        $$
"""

_FROM_SETTING_SQL = """
CREATE OR REPLACE FUNCTION agent_signup_domains_from_setting() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path FROM CURRENT
    AS $$
        DECLARE
            entries TEXT[] := string_to_array(
                COALESCE(NEW."values" ->> 'accounts.signup_domains', ''), ', ');
        BEGIN
            DELETE FROM agent_local_signup_domains
            WHERE (CASE WHEN is_wildcard THEN '*.' || domain ELSE domain END) <> ALL (entries);
            INSERT INTO agent_local_signup_domains (domain, is_wildcard, created_by)
            SELECT CASE WHEN starts_with(entry, '*.') THEN substr(entry, 3) ELSE entry END,
                   starts_with(entry, '*.'), 'settings'
            FROM unnest(entries) AS entry
            ON CONFLICT DO NOTHING;
            RETURN NULL;
        END;
        $$
"""

_TABLE_TRIGGER_SQL = """
CREATE TRIGGER {name} {when} INSERT OR UPDATE OR DELETE ON agent_local_signup_domains
    FOR EACH STATEMENT WHEN (pg_trigger_depth() = 0)
    EXECUTE FUNCTION agent_signup_domains_to_setting()
"""

_SETTING_TRIGGER_SQL = """
CREATE TRIGGER agent_settings_signup_domains AFTER UPDATE ON agent_settings
    FOR EACH ROW WHEN (
        pg_trigger_depth() = 0
        AND COALESCE(NEW."values" ->> 'accounts.signup_domains', '')
            <> COALESCE(OLD."values" ->> 'accounts.signup_domains', '')
    )
    EXECUTE FUNCTION agent_signup_domains_from_setting()
"""

#: An update that changes no row has the trigger of the table write what the table lists.
_COPY_SQL = "UPDATE agent_local_signup_domains SET domain = domain WHERE FALSE"


def upgrade() -> None:
    """Tie the table and the setting together, and write the domains there are into the setting."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute(_FROM_TABLE_SQL)
    op.execute(_FROM_SETTING_SQL)
    op.execute(_SETTING_TRIGGER_SQL)
    op.execute(_TABLE_TRIGGER_SQL.format(name="agent_local_signup_domains_lock", when="BEFORE"))
    op.execute(_TABLE_TRIGGER_SQL.format(name="agent_local_signup_domains_setting", when="AFTER"))
    op.execute(_COPY_SQL)


def downgrade() -> None:
    """Leave the domains to the table, and the setting as it was."""
    op.execute(_LOCK_TIMEOUT_SQL)
    op.execute("DROP TRIGGER agent_settings_signup_domains ON agent_settings")
    op.execute("DROP TRIGGER agent_local_signup_domains_setting ON agent_local_signup_domains")
    op.execute("DROP TRIGGER agent_local_signup_domains_lock ON agent_local_signup_domains")
    op.execute("DROP FUNCTION agent_signup_domains_from_setting()")
    op.execute("DROP FUNCTION agent_signup_domains_to_setting()")
