"""SQL that lets other statements honour a local account's current admission."""

from __future__ import annotations


def local_access_ended(user_column: str) -> str:
    """A condition true while ``user_column``'s local account has no Agent use.

    The same rule as ``permissions_for``, read from the shared view
    ``agent_local_account_access``, which fails closed for an account missing
    its admission or identity rows. In the statement itself it is the fence: a
    residency admitted before a revocation cannot be extended after it commits.
    ``user_column`` is a trusted SQL expression naming the owner's id.
    """
    return f"""EXISTS (
        SELECT 1 FROM agent_local_account_access lx
        WHERE lx.account_id = {user_column} AND NOT lx.has_use
    )"""
