"""Transactional owner-scoped environment history and execution snapshots.

``retire_changed_snapshots`` and ``bind_environment`` name the class, so the methods that call
them stay here instead of in a mixin.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from typing import TYPE_CHECKING, Any, override

import asyncpg

from cloud_agent.domain.execution_profiles import default_execution_profile
from cloud_agent.environments.environments import (
    EnvironmentBusy,
    EnvironmentChanged,
    EnvironmentConflict,
    EnvironmentEncryptionError,
    EnvironmentNotFound,
)
from cloud_agent.ports.environments import EnvironmentRepository
from cloud_agent.storage._sql.environment_snapshots import (
    lock_environment_snapshots,
    lock_team_environment_snapshots,
)
from cloud_agent.storage.repositories.environments._common import _id, _json
from cloud_agent.storage.repositories.environments.bindings import BindingsMixin
from cloud_agent.storage.repositories.environments.catalogue import CatalogueMixin
from cloud_agent.storage.repositories.environments.edits import EditsMixin
from cloud_agent.storage.repositories.environments.installations import (
    optional_setup_fingerprint,
    setup_fingerprint,
)
from cloud_agent.storage.repositories.environments.runs import RunsMixin
from cloud_agent_shared.environment import EnvironmentVariable, merge_variables

if TYPE_CHECKING:
    import builtins
    from collections.abc import Iterable

    from cloud_agent.ports.change_wakes import ChangeWakes
    from cloud_agent_shared.secret_redaction import SecretRedactor


async def retire_changed_snapshots(
    conn: Any, user_id: str, environment_ids: Iterable[str] | None = None
) -> None:
    """Retire the owner's ready snapshots of an installation they have since changed.

    A snapshot can hold a setup-time Secret, so a stale one is superseded, and deleted after a
    grace, instead of staying stored until it expires. Runs in the transaction that publishes a
    configuration and in the one that records a build, and from maintenance.

    A snapshot built with a replaced install script is checked against that script.
    ``environment_ids`` ``None`` checks all of the owner's, as a change to their globals needs.
    Without the deployment's key nothing is retired, matched or built.
    """
    await lock_environment_snapshots(conn, user_id)
    snapshots = await conn.fetch(
        """
        SELECT s.id, s.environment_id, s.setup_fingerprint,
               COALESCE(b.has_setup_override, FALSE) AS has_setup_override, b.setup_override
        FROM agent_environment_snapshots s
        LEFT JOIN agent_environment_runs r ON r.id = s.run_id
        LEFT JOIN agent_environment_bindings b ON b.id = r.binding_id
        WHERE s.user_id = $1 AND s.state = 'ready'
          AND ($2::text[] IS NULL OR s.environment_id = ANY($2::text[]))
        """,
        user_id,
        None if environment_ids is None else list(environment_ids),
    )
    if not snapshots:
        return
    stale = []
    try:
        installations = await PostgresEnvironmentRepository._environment_installations(
            conn, user_id, list({row["environment_id"] for row in snapshots})
        )
        for row in snapshots:
            # An archived environment's snapshots are maintenance's to retire.
            if (installation := installations.get(row["environment_id"])) is None:
                continue
            script, variables = installation
            if row["has_setup_override"]:
                script = row["setup_override"]
            current = setup_fingerprint(script, variables) if script else None
            if current != row["setup_fingerprint"]:
                stale.append(row["id"])
    except EnvironmentEncryptionError:
        return
    if stale:
        await conn.execute(
            "UPDATE agent_environment_snapshots SET state='superseded', "
            "detail='The installation changed', updated_at=NOW() "
            "WHERE id=ANY($1::text[]) AND state='ready'",
            stale,
        )


class PostgresEnvironmentRepository(
    CatalogueMixin, EditsMixin, RunsMixin, BindingsMixin, EnvironmentRepository
):
    """Serialize configuration changes and bindings per owner over one pool."""

    def __init__(self, pool: asyncpg.Pool, wakes: ChangeWakes) -> None:
        """Reuse the pool; ``wakes`` is told of each queued test once it has committed."""
        self._pool = pool
        self._wakes = wakes
        self._next_gc = 0.0
        self._redactors: OrderedDict[tuple[str, str, str], tuple[float, SecretRedactor]] = (
            OrderedDict()
        )
        self._fingerprints: OrderedDict[tuple[str, str | None], str] = OrderedDict()

    @staticmethod
    async def _environment_installations(
        conn: Any, user_id: str, environment_ids: builtins.list[str]
    ) -> dict[str, tuple[str, builtins.list[EnvironmentVariable]]]:
        """What a task bound now would install with: each active environment's setup and values.

        One whose configuration no longer merges is left out. A team environment installs with
        the team's values alone (:func:`runtime_only`), whoever ``user_id`` is.
        """
        rows = await conn.fetch(
            "SELECT e.id,e.team_id,v.id AS version_id,v.document FROM agent_environments e "
            "JOIN agent_environment_versions v ON v.environment_id=e.id AND v.revision=e.revision "
            "WHERE (e.user_id=$1 OR e.team_id IS NOT NULL) AND e.id=ANY($2::text[]) "
            "AND e.repo IS NOT NULL AND e.archived_at IS NULL",
            user_id,
            environment_ids,
        )
        if not rows:
            return {}
        global_id = await PostgresEnvironmentRepository._global_version_id(conn, user_id)
        decode = PostgresEnvironmentRepository._environment_decode
        stored = PostgresEnvironmentRepository._environment_stored_variables
        global_values = decode(await stored(conn, global_id))
        result = {}
        for row in rows:
            try:
                merged = merge_variables(
                    [] if row["team_id"] else global_values,
                    decode(await stored(conn, row["version_id"])),
                )
            except ValueError:
                continue
            result[row["id"]] = (_json(row["document"]).get("setup_script") or "", merged)
        return result

    async def _environment_publish(
        self,
        conn: Any,
        row: dict[str, Any],
        document: dict[str, Any],
        variables: builtins.list[dict[str, Any]],
        changes: builtins.list[dict[str, Any]],
    ) -> dict[str, Any]:
        revision = int(row["revision"]) + 1
        version_id = _id()
        await conn.execute(
            "INSERT INTO agent_environment_versions(id,environment_id,revision,document,changes) "
            "VALUES($1,$2,$3,$4::jsonb,$5::jsonb)",
            version_id,
            row["id"],
            revision,
            json.dumps(document),
            json.dumps(changes),
        )
        for v in variables:
            await conn.execute(
                "INSERT INTO agent_environment_version_variables "
                "(version_id,name,value_ciphertext,secret,phase,value_bytes) VALUES($1,$2,$3,$4,$5,$6)",
                version_id,
                v["name"],
                v["value_ciphertext"],
                v["secret"],
                v["phase"],
                v["value_bytes"],
            )
        await conn.execute(
            "UPDATE agent_environments SET revision=$2,updated_at=NOW() WHERE id=$1",
            row["id"],
            revision,
        )
        # Globals feed every environment of their owner, and a team environment's snapshots
        # are every member's.
        if row.get("team_id"):
            for owner in await lock_team_environment_snapshots(conn, [row["id"]]):
                await retire_changed_snapshots(conn, owner, [row["id"]])
        else:
            await retire_changed_snapshots(
                conn, row["user_id"], None if row["repo"] is None else [row["id"]]
            )
        row = {**row, "revision": revision}
        return await self._environment_public(conn, row)

    @override
    async def create_environment_run(
        self,
        user_id: str,
        *,
        repo: str,
        base_sha: str,
        selection: dict[str, Any],
        key: str | None,
        ref: str | None = None,
    ) -> dict[str, Any]:
        fingerprint = hashlib.sha256(
            json.dumps([selection, ref], sort_keys=True).encode()
        ).hexdigest()
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                await self._environment_lock(conn, user_id)
                if key:
                    old = await conn.fetchrow(
                        "SELECT * FROM agent_environment_runs WHERE user_id=$1 AND idempotency_key=$2",
                        user_id,
                        key,
                    )
                    if old:
                        if old["fingerprint"] != fingerprint:
                            raise EnvironmentConflict(
                                "Idempotency key already used for another test"
                            )
                        return self._environment_run_view(old)
                if await conn.fetchval(
                    "SELECT EXISTS(SELECT 1 FROM agent_environment_runs WHERE user_id=$1 AND purpose='test' AND state IN ('queued','running'))",
                    user_id,
                ):
                    raise EnvironmentBusy("An environment test is already queued or running")
                binding_id = await bind_environment(conn, user_id, repo, selection)
                row = await conn.fetchrow(
                    "INSERT INTO agent_environment_runs(id,user_id,repo,base_sha,binding_id,idempotency_key,fingerprint,execution_profile) VALUES($1,$2,$3,$4,$5,$6,$7,$8) RETURNING *",
                    _id(),
                    user_id,
                    repo,
                    base_sha,
                    binding_id,
                    key,
                    fingerprint,
                    default_execution_profile().value,
                )
        except asyncpg.UniqueViolationError:
            raise EnvironmentBusy("An environment test is already queued or running") from None
        await self._wakes.committed(environment_runs=(row["id"],))
        return self._environment_run_view(row)

    @override
    async def bind_current_environment(self, user_id: str, environment_id: str) -> tuple[str, str]:
        async with self._pool.acquire() as conn, conn.transaction():
            env = await self._environment_row(conn, user_id, environment_id)
            if env["repo"] is None:
                raise EnvironmentNotFound("Global or project variables have no single-repo test")
            binding_id = await bind_environment(
                conn,
                user_id,
                env["repo"],
                {"environment_id": environment_id, "environment_id_provided": True},
            )
            return binding_id, env["repo"]


async def bind_environment(
    conn: Any,
    user_id: str,
    repo: str | None,
    selection: dict[str, Any],
    *,
    project_id: str | None = None,
) -> str:
    """Freeze an environment snapshot in the caller's work-item transaction.

    Temporary workspaces bind globals only. Named Projects bind their built-in 1:1
    project environment (if configured) over personal globals without installation
    snapshots in v1. Team bindings use member globals at runtime.
    """
    ops = PostgresEnvironmentRepository
    await ops._environment_lock(conn, user_id)
    environment_id = selection.get("environment_id")
    env: dict[str, Any] | None = None
    if project_id is not None:
        if environment_id:
            raise EnvironmentNotFound("A named project uses its built-in environment")
        proj_env = await conn.fetchrow(
            "SELECT * FROM agent_environments "
            "WHERE user_id=$1 AND project_id=$2 AND archived_at IS NULL",
            user_id,
            project_id,
        )
        env = dict(proj_env) if proj_env is not None else None
    elif repo is None:
        if environment_id:
            raise EnvironmentNotFound("A temporary workspace has no repository environment")
    elif not selection.get("environment_id_provided", False):
        environment_id = await ops._repository_default(conn, user_id, repo)
    if project_id is None and environment_id:
        env = await ops._environment_row(conn, user_id, environment_id)
        if env and env["repo"] != repo:
            raise EnvironmentNotFound("Environment not found for this repository")
    global_row = await conn.fetchrow(
        "SELECT * FROM agent_environments WHERE user_id=$1 AND repo IS NULL AND project_id IS NULL",
        user_id,
    )
    for key, row in (("environment_revision", env), ("global_revision", global_row)):
        if selection.get(key) is not None and selection[key] != (row["revision"] if row else 0):
            raise EnvironmentChanged(
                "Environment version changed; refresh before creating",
                current_revision=row["revision"] if row else 0,
            )
    version = await ops._environment_version(conn, env["id"], env["revision"]) if env else None
    global_version = (
        await ops._environment_version(conn, global_row["id"], global_row["revision"])
        if global_row
        else None
    )
    team_id = env["team_id"] if env else None
    merged = await ops._environment_merged(
        conn,
        global_version["id"] if global_version else None,
        version["id"] if version else None,
        team=team_id is not None,
    )
    has_override = bool(selection.get("has_setup_override", False))
    setup = (
        selection.get("setup_override")
        if has_override
        else (_json(version["document"])["setup_script"] if version else None)
    )
    document = _json(version["document"]) if version else {}
    required = bool(merged or setup or document.get("start_script") or document.get("actions"))
    binding_id = _id()
    await conn.execute(
        "INSERT INTO agent_environment_bindings(id,user_id,repo,environment_version_id,global_version_id,setup_override,has_setup_override,required,setup_fingerprint,team_id,team_access_generation) VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)",
        binding_id,
        user_id,
        repo,
        version["id"] if version else None,
        global_version["id"] if global_version else None,
        selection.get("setup_override"),
        has_override,
        required,
        # Only a saved single-repository environment's installation can be snapshotted in v1.
        optional_setup_fingerprint(setup, merged) if (version and project_id is None) else None,
        team_id,
        env["team_access_generation"] if env and team_id else None,
    )
    return binding_id
