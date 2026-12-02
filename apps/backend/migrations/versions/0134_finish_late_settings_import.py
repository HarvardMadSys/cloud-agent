"""Finish the runner lease's late import.

``0110_host_late_settings`` added ``settings_late_imported``: the runner lease
(``lease_ttl_s``) became a host setting after hosts had imported their own
values once (``0036``), so a host whose first import was complete imported
its lease from the first report that carried it, once. Every runner now
reports the lease, and a host's first import waits for it, so nothing is
imported late any more. What remains is a host that has not reported since
the lease became a setting. This revision settles each such host as its next
report would have:

- one whose stored report carries the lease imports it now, under the same
  rules: a whole number from 41 to 900 seconds other than the default 120,
  set for neither this server nor every server, and not reset by an
  administrator (bounds frozen here, as ``0036`` froze its own);
- one whose stored report predates the lease has its first import opened
  again, so its next complete report imports the values it reports that no
  administrator has set or reset, the lease among them.

It leaves ``settings_late_imported`` in place. Nothing in this release reads or
writes it, but the control plane being replaced reads it on every heartbeat:
dropping it here would fail those heartbeats until the replacement serves. A
later revision drops it. After this one, that control plane's late import finds
nothing left to import, so it keeps serving unchanged.

Running it again changes nothing. The downgrade keeps what it settled: an
imported lease stays, as an administrator's value would, and a reopened import
is completed by the next report under the earlier revision too. It records
every completed first import as having offered the lease, because nothing in
this release writes ``settings_late_imported``: without that, the earlier
release would treat a host whose import completed under this one as never
offered the lease and import whatever lease it reports, a value no
administrator chose.

Revision ID: 0134_finish_late_settings_import
Revises: 0133_drop_background_wakeups
"""

from __future__ import annotations

from alembic import op

revision = "0134_finish_late_settings_import"
down_revision = "0133_drop_background_wakeups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Import or reopen each host the lease was never offered to."""
    op.execute(
        """
        WITH reported AS (
            SELECT h.host, (h.settings_local #>> '{lease_ttl_s}')::numeric AS lease
            FROM agent_runner_hosts h
            WHERE h.settings_imported
              AND NOT ('lease_ttl_s' = ANY (h.settings_late_imported))
              AND jsonb_typeof(h.settings_local -> 'lease_ttl_s') = 'number'
              AND (h.settings_local #>> '{lease_ttl_s}') ~ '^[0-9]+([.]0+)?$'
              AND NOT h.settings_desired ? 'lease_ttl_s'
              AND NOT ('lease_ttl_s' = ANY (h.settings_import_excluded))
              AND NOT EXISTS (
                  SELECT 1 FROM agent_runner_policy p
                  WHERE p.host_settings ? 'lease_ttl_s'
                     OR 'lease_ttl_s' = ANY (p.host_settings_import_excluded)
              )
        )
        UPDATE agent_runner_hosts h
        SET settings_desired =
            h.settings_desired || jsonb_build_object('lease_ttl_s', r.lease::bigint)
        FROM reported r
        WHERE h.host = r.host AND r.lease BETWEEN 41 AND 900 AND r.lease <> 120
        """
    )
    op.execute(
        """
        UPDATE agent_runner_hosts
        SET settings_imported = FALSE
        WHERE settings_imported
          AND NOT ('lease_ttl_s' = ANY (settings_late_imported))
          AND NOT COALESCE(settings_local ? 'lease_ttl_s', FALSE)
        """
    )


def downgrade() -> None:
    """Record that a complete first import, under this release too, offered the lease."""
    op.execute(
        "UPDATE agent_runner_hosts SET settings_late_imported = ARRAY['lease_ttl_s'] "
        "WHERE settings_imported"
    )
