"""Compute provider connections."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.domain.provider_address import provider_address
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.storage._sql.compute_accounts import CLOUDLAB_ADDRESS, account_of
from cloud_agent.storage._sql.compute_admission import lock_compute_entry
from cloud_agent.storage._sql.documents import saved_setting
from cloud_agent.storage.repositories.compute._common import (
    ComputeRepositoryBase,
    _json,
    _row,
)

if TYPE_CHECKING:
    from collections.abc import Collection


class ConnectionsMixin(ComputeRepositoryBase):
    """Provider connections."""

    async def list_connections(self) -> list[dict[str, Any]]:
        """Return metadata only; ciphertext is restricted to trusted get_connection."""
        async with self._pool.acquire() as conn:
            rows = await conn.fetch("""SELECT id,name,provider_id,configuration,masked_summary,
                status,entered_for,revision,observed_at,created_at,updated_at
                FROM agent_compute_connections ORDER BY created_at""")
        return [account_of(_row(row)) for row in rows]

    async def get_connection(self, connection_id: str) -> dict[str, Any] | None:
        """Read the trusted connection record, including encrypted secret material."""
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM agent_compute_connections WHERE id=$1", connection_id
            )
        return None if row is None else account_of(_row(row))

    async def save_connection(
        self,
        *,
        connection_id: str,
        name: str,
        provider_id: str,
        configuration: dict[str, Any],
        secret_ciphertext: str,
        masked_summary: str,
        status: str | None = "unverified",
        entered: bool = False,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        """Create or compare-and-swap encrypted connection metadata.

        ``entered`` says that the credential was entered with this save. It is then for the saved
        address, where the provider's address is a setting. ``status`` None leaves what the
        provider last said.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_compute_entry(conn, exclusive=True)
            if expected_revision is not None and await conn.fetchval(
                """SELECT 1 FROM agent_cloudlab_autoscaling_policy p
                   WHERE p.enabled AND (
                       p.connection_id=$1
                       OR $1=(SELECT compute_defaults ->> 'ssh_connection_id'
                              FROM agent_runner_policy WHERE id)
                   )
                   UNION ALL
                   SELECT 1 FROM agent_cloudlab_autoscaling_members m
                   JOIN agent_compute_allocations a ON a.id=m.allocation_id
                   JOIN agent_compute_operations o ON o.allocation_id=a.id
                   WHERE (a.connection_id=$1 OR a.ssh_connection_id=$1)
                     AND m.state<>'released'
                     AND a.external_id IS NULL
                     AND NOT EXISTS (
                         SELECT 1 FROM agent_compute_nodes n WHERE n.allocation_id=a.id
                     )
                     AND o.kind='acquire' AND o.state IN ('pending','running')
                   LIMIT 1""",
                connection_id,
            ):
                raise StorageConflict(ConflictCode.AUTOSCALING_CONNECTION_IN_USE)
            address = entered_for = None
            if provider_id == "cloudlab":
                address = provider_address(await saved_setting(conn, CLOUDLAB_ADDRESS))
                entered_for = address or None
            if expected_revision is None:
                row = await conn.fetchrow(
                    """INSERT INTO agent_compute_connections
                    (id,name,provider_id,configuration,secret_ciphertext,masked_summary,status,
                     entered_for)
                    VALUES ($1,$2,$3,$4::jsonb,$5,$6,COALESCE($7,'unverified'),$8)
                    ON CONFLICT (id) DO NOTHING RETURNING *""",
                    connection_id,
                    name,
                    provider_id,
                    _json(configuration),
                    secret_ciphertext,
                    masked_summary,
                    status,
                    entered_for,
                )
            else:
                row = await conn.fetchrow(
                    """UPDATE agent_compute_connections
                    SET name=$2,configuration=$4::jsonb,secret_ciphertext=$5,masked_summary=$6,
                        status=COALESCE($7,status),revision=revision+1,updated_at=NOW(),
                        entered_for=CASE WHEN $8 THEN $10 ELSE entered_for END,
                        observed_at=CASE WHEN $7='verified' THEN NOW() ELSE observed_at END
                    WHERE id=$1 AND provider_id=$3 AND revision=$9 RETURNING *""",
                    connection_id,
                    name,
                    provider_id,
                    _json(configuration),
                    secret_ciphertext,
                    masked_summary,
                    status,
                    entered,
                    expected_revision,
                    entered_for,
                )
            if row is None:
                raise StorageConflict(ConflictCode.REVISION_CONFLICT)
            return account_of(_row(row), address=address)

    async def accounts_to_report(self, connection_ids: Collection[str]) -> list[dict[str, Any]]:
        """The ``id`` and ``name`` of those that need their token for ``address``.

        Each is listed until :meth:`account_reported`, and again after its token was for the
        present address.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            address = provider_address(await saved_setting(conn, CLOUDLAB_ADDRESS))
            if not address:
                return []
            waiting = []
            for account in await conn.fetch(
                """SELECT id,name,entered_for,reported_address FROM agent_compute_connections
                   WHERE provider_id='cloudlab' ORDER BY id"""
            ):
                if provider_address(account["entered_for"]) != address:
                    if account["id"] in connection_ids and account["reported_address"] != address:
                        waiting.append(
                            {"id": account["id"], "name": account["name"], "address": address}
                        )
                elif account["reported_address"] is not None:
                    await conn.execute(
                        """UPDATE agent_compute_connections SET reported_address=NULL
                           WHERE id=$1 AND entered_for=$2""",
                        account["id"],
                        account["entered_for"],
                    )
            return waiting

    async def account_reported(self, *, connection_id: str, address: str) -> None:
        """Keep that administrators were told that the account needs its token for ``address``."""
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE agent_compute_connections SET reported_address=$2 WHERE id=$1",
                connection_id,
                address,
            )

    async def remove_connection(self, *, connection_id: str, expected_revision: int) -> None:
        """Delete an account or SSH key nothing names, and its encrypted credential with it.

        A server names its accounts until its records are removed, whether or
        not it has ended, and the autoscaling policy names its account
        whether or not it is enabled. Either keeps the account. The fence is
        the one new servers and autoscaling changes take to name an account.
        Server setup's saved request names the control-plane machine's SSH key,
        which a setup that has not finished needs to resume; that keeps the
        key too, and so does naming it as the SSH key every server signs in
        with. Saving either takes the runner policy exclusively, so it waits
        for this check, and this check for it.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await lock_compute_entry(conn, exclusive=True)
            revision = await conn.fetchval(
                "SELECT revision FROM agent_compute_connections WHERE id=$1 FOR UPDATE",
                connection_id,
            )
            if revision is None:
                raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
            if revision != expected_revision:
                raise StorageConflict(ConflictCode.REVISION_CONFLICT)
            if await conn.fetchval(
                """SELECT 1 FROM agent_compute_allocations
                   WHERE connection_id=$1 OR ssh_connection_id=$1
                   UNION ALL
                   SELECT 1 FROM agent_cloudlab_autoscaling_policy
                   WHERE connection_id=$1
                   LIMIT 1""",
                connection_id,
            ):
                raise StorageConflict(ConflictCode.CONNECTION_IN_USE)
            if await conn.fetchval(
                """SELECT 1 FROM agent_runner_policy WHERE id
                   AND compute_defaults #>> '{automatic_setup,request,control,connection_id}'=$1""",
                connection_id,
            ):
                raise StorageConflict(ConflictCode.SETUP_CONNECTION_IN_USE)
            if await conn.fetchval(
                """SELECT 1 FROM agent_runner_policy WHERE id
                   AND compute_defaults ->> 'ssh_connection_id'=$1""",
                connection_id,
            ):
                raise StorageConflict(ConflictCode.DEFAULTS_CONNECTION_IN_USE)
            await conn.execute("DELETE FROM agent_compute_connections WHERE id=$1", connection_id)

    async def reject_connection(self, *, connection_id: str, revision: int) -> bool:
        """Record that the provider refused the credential saved at ``revision``.

        This is an observation, not an edit, so the revision stays: an
        administrator already replacing the credential saves without a
        conflict, and a credential saved since (a newer revision) is never
        marked by its predecessor's failure.
        """
        return await self._mark(connection_id, revision, rejected=True)

    async def accept_connection(self, *, connection_id: str, revision: int) -> bool:
        """Record that the provider accepted the rejected credential saved at ``revision``.

        The refusal was passing (during a portal outage, for example), so the
        account is verified again. Like a refusal this keeps the revision, and
        only a rejected credential changes: an unverified one still waits for
        its own check.
        """
        return await self._mark(connection_id, revision, rejected=False)

    async def _mark(self, connection_id: str, revision: int, *, rejected: bool) -> bool:
        changeable = "status<>'rejected'" if rejected else "status='rejected'"
        async with self._pool.acquire() as conn:
            # Every read of a working account comes here, so a plain read settles the ones that
            # change nothing without waiting for the compute fence.
            if not await conn.fetchval(
                f"SELECT {changeable} FROM agent_compute_connections WHERE id=$1 AND revision=$2",
                connection_id,
                revision,
            ):
                return False
            async with conn.transaction():
                await lock_compute_entry(conn, exclusive=True)
                return bool(
                    await conn.fetchval(
                        f"""UPDATE agent_compute_connections
                            SET status=$3, observed_at=NOW()
                            WHERE id=$1 AND revision=$2 AND {changeable}
                            RETURNING TRUE""",
                        connection_id,
                        revision,
                        "rejected" if rejected else "verified",
                    )
                )
