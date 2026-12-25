"""Forgetting owners' kept vendor sign-ins in ``agent_subscription_logins``.

A forgotten sign-in leaves its row as the owner's tombstone: the copy goes,
and its SHA-256 joins the ones the row remembers, so a chat that still holds
the file and gives it again changes nothing. The owner's **Forget** and the
reclaim of an account forget this way. Turning an agent's keeping off forgets
nothing: the copies stay stored.
"""

from __future__ import annotations

from typing import Any

#: How many copies a row remembers having held, newest first. A chat gives one
#: again at the end of its next turn, far fewer changes later than this.
REMEMBERED_COPIES = 32


def forget_sql(copies: str) -> str:
    """The ``SET`` clause that forgets a row's copy; ``copies`` binds :data:`REMEMBERED_COPIES`."""
    return (
        f"SET previous_digests = (ARRAY[login_digest] || previous_digests)[1:{copies}::int], "
        "login_ciphertext = NULL, login_digest = NULL, updated_at = NOW()"
    )


async def forget_every_login(conn: Any, user_id: str) -> list[str]:
    """Forget every sign-in kept for ``user_id``, in the caller's transaction; the agents'."""
    rows = await conn.fetch(
        f"UPDATE agent_subscription_logins {forget_sql('$2')} "
        "WHERE user_id = $1 AND login_ciphertext IS NOT NULL RETURNING runtime",
        user_id,
        REMEMBERED_COPIES,
    )
    await conn.execute(
        "DELETE FROM agent_subscription_snapshots WHERE user_id = $1",
        user_id,
    )
    return sorted(row["runtime"] for row in rows)
