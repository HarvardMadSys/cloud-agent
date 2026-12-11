"""Teams, invitations and join requests made through the real store.

:func:`new_team` creates a team, :func:`invite` issues an invitation whose
token :func:`token_hash` hashes, :func:`join` approves a user's request to
join through one, and :func:`expire_invitations` moves a team's invitations
past their expiry.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta

DAY = timedelta(hours=24)


def token_hash(label: str) -> bytes:
    return hashlib.sha256(label.encode()).digest()


async def new_team(store, owner="alice", name="Platform", key="create-1"):
    return await store.teams.create_team(owner, name=name, request_key=key)


async def invite(store, team_id, owner="alice", label="link-1"):
    invitation, created = await store.teams.create_invitation(
        owner, team_id, request_key=label, token_hash=token_hash(label), ttl=DAY
    )
    assert created
    return invitation


async def join(store, team_id, user, *, owner="alice", label=None):
    label = label or f"link-{user}"
    await invite(store, team_id, owner, label)
    request = await store.teams.claim_invitation(user, token_hash=token_hash(label))
    return await store.teams.decide_join_request(owner, team_id, request.id, approve=True)


async def expire_invitations(pool, team_id):
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_team_invitations SET created_at = NOW() - INTERVAL '2 days', "
            "expires_at = NOW() - INTERVAL '1 day' WHERE team_id = $1",
            team_id,
        )
