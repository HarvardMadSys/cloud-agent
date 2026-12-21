"""The name admin pages give a host: the one the Servers page groups it under."""

from __future__ import annotations


def server_name_sql(host_row: str, host_id: str) -> str:
    """The host's reported physical server name, else its host ID, at most 256 characters.

    ``host_row`` is the alias of a joined ``agent_runner_hosts`` row, which may
    be missing (a removed host); ``host_id`` is the ID the row was joined on.
    The name is a display label a host reports at enrollment, never an
    identity: actions and filters keep using the ID.
    """
    return f"""LEFT(COALESCE(
        CASE WHEN jsonb_typeof({host_row}.labels->'physical_host') = 'string'
             THEN NULLIF(BTRIM({host_row}.labels->>'physical_host'), '') END,
        {host_id}), 256)"""
