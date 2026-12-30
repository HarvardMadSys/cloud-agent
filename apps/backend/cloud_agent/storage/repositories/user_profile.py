"""Postgres storage for owner-authored profile names and sanitized pictures."""

from __future__ import annotations

from typing import TYPE_CHECKING, get_args

from cloud_agent.profile.user_profile import ProfileConflict
from cloud_agent.schemas.user_profile import CompanionSpecies, ProfileView

if TYPE_CHECKING:
    from collections.abc import Iterable

    import asyncpg


def _known(companion: str | None) -> CompanionSpecies | None:
    """The stored companion, or none when it is one that only a later release draws."""
    return next((species for species in get_args(CompanionSpecies) if species == companion), None)


def _view(row: asyncpg.Record) -> ProfileView:
    return ProfileView.model_validate({**row, "companion": _known(row["companion"])})


class PostgresUserProfileRepository:
    """Names, pictures and companions, read and saved under the authenticated owner.

    They are kept apart from identity, permissions and inferred memory.
    """

    def __init__(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    async def get_user_profile(self, user_id: str) -> ProfileView:
        """Return saved fields, or an empty profile for a new owner."""
        row = await self._pool.fetchrow(
            "SELECT first_name, last_name, image_data_url, companion, revision "
            "FROM agent_user_profiles WHERE user_id = $1",
            user_id,
        )
        return _view(row) if row else ProfileView()

    async def save_user_profile(
        self,
        user_id: str,
        *,
        first_name: str,
        last_name: str,
        expected_revision: int,
        replace_image: bool,
        image_data_url: str | None,
    ) -> ProfileView:
        """Save only at the revision the owner read, raising ProfileConflict otherwise."""
        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute(
                "INSERT INTO agent_user_profiles (user_id) VALUES ($1) "
                "ON CONFLICT (user_id) DO NOTHING",
                user_id,
            )
            row = await conn.fetchrow(
                "UPDATE agent_user_profiles SET first_name = $2, last_name = $3, "
                "image_data_url = CASE WHEN $5 THEN $6 ELSE image_data_url END, "
                "revision = revision + 1, updated_at = now() "
                "WHERE user_id = $1 AND revision = $4 "
                "RETURNING first_name, last_name, image_data_url, companion, revision",
                user_id,
                first_name,
                last_name,
                expected_revision,
                replace_image,
                image_data_url,
            )
            if row is None:
                raise ProfileConflict("This profile changed in another tab.")
            return _view(row)

    async def choose_companion(self, user_id: str, companion: CompanionSpecies) -> None:
        """Keep the owner's companion, whatever revision their names are at."""
        await self._pool.execute(
            "INSERT INTO agent_user_profiles (user_id, companion) VALUES ($1, $2) "
            "ON CONFLICT (user_id) DO UPDATE SET companion = $2, updated_at = now()",
            user_id,
            companion,
        )

    async def companions(self, user_ids: Iterable[str]) -> dict[str, CompanionSpecies]:
        """The companions chosen by those of ``user_ids`` who chose one."""
        rows = await self._pool.fetch(
            "SELECT user_id, companion FROM agent_user_profiles "
            "WHERE user_id = ANY($1::text[]) AND companion IS NOT NULL",
            list(user_ids),
        )
        chosen = ((row["user_id"], _known(row["companion"])) for row in rows)
        return {user_id: companion for user_id, companion in chosen if companion}
