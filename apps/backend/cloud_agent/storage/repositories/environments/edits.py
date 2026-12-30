"""Editing environments: save, archive, default, copy and restore."""

from __future__ import annotations

import hashlib
import json
from typing import TYPE_CHECKING, Any

import asyncpg

from cloud_agent.environments.environments import (
    EnvironmentConflict,
    EnvironmentForbidden,
    EnvironmentNotFound,
)
from cloud_agent.storage.repositories.environments._common import (
    _TEAM_EDITORS,
    _id,
    _json,
)
from cloud_agent.storage.repositories.environments.catalogue import CatalogueMixin
from cloud_agent_shared.environment import (
    MAX_VARIABLES,
    EnvironmentInputError,
    EnvironmentScripts,
    EnvironmentVariable,
    VariableEdit,
    merge_variables,
)

if TYPE_CHECKING:
    import builtins
    from collections.abc import Mapping


class EditsMixin(CatalogueMixin):
    """Save, archive, copy and restore environments."""

    @staticmethod
    async def _team_environment_audit(
        conn: Any, row: Mapping[str, Any], actor: str, action: str, **details: Any
    ) -> None:
        """Record a change to a team's environment in that team's audit log."""
        if row.get("team_id") is None:
            return
        await conn.execute(
            "INSERT INTO agent_team_audit_events (team_id, actor_user_id, action, target_id, details) "
            "VALUES ($1, $2, $3, $4, $5::jsonb)",
            row["team_id"],
            actor,
            action,
            row["id"],
            json.dumps({"name": row.get("name"), "repo": row.get("repo"), **details}),
        )

    async def _default_first_save(
        self, conn: Any, user_id: str, repo: str, environment_id: str, *, created: bool
    ) -> None:
        """Make a personal environment's first save its repository's default, if it has none.

        An edit only fills a repository that has no default row at all. A cleared default keeps
        its row, holding NULL and the revision a change of default is compared against.
        """
        if created:
            await self._repository_default(conn, user_id, repo)
        await conn.execute(
            "INSERT INTO agent_repository_environment_defaults AS d"
            "(user_id,repo,environment_id) VALUES($1,$2,$3) "
            "ON CONFLICT(user_id,repo) DO UPDATE SET "
            "environment_id=EXCLUDED.environment_id,revision=d.revision+1 "
            "WHERE d.environment_id IS NULL AND $4",
            user_id,
            repo,
            environment_id,
            created,
        )

    async def _environment_check_merged(
        self,
        conn: Any,
        user_id: str,
        repo: str | None,
        environment_id: str,
        candidate: builtins.list[EnvironmentVariable],
        *,
        team: bool = False,
        project_id: str | None = None,
    ) -> None:
        if len(candidate) > MAX_VARIABLES:
            raise EnvironmentInputError("An environment accepts at most 100 variables")
        if team:
            # The combined limits are checked per member, when a task binds it.
            merge_variables(candidate)
        elif repo is None and project_id is None:
            merge_variables(candidate)
            rows = await conn.fetch(
                "SELECT e.name,v.id FROM agent_environments e JOIN agent_environment_versions v "
                "ON v.environment_id=e.id AND v.revision=e.revision WHERE e.user_id=$1 "
                "AND e.team_id IS NULL AND (e.repo IS NOT NULL OR e.project_id IS NOT NULL) "
                "AND e.archived_at IS NULL",
                user_id,
            )
            for row in rows:
                try:
                    merge_variables(
                        candidate,
                        self._environment_decode(
                            await self._environment_stored_variables(conn, row["id"])
                        ),
                    )
                except ValueError:
                    raise EnvironmentInputError(
                        f"Combined limits exceeded for environment {row['name']}"
                    ) from None
        else:
            global_id = await self._global_version_id(conn, user_id)
            merge_variables(
                self._environment_decode(await self._environment_stored_variables(conn, global_id)),
                candidate,
            )

    @staticmethod
    def _save_input(
        repo: str | None,
        name: str,
        document: dict[str, Any],
        edits: builtins.list[dict[str, Any]],
        *,
        project_id: str | None = None,
    ) -> tuple[dict[str, Any], str, builtins.list[VariableEdit]]:
        """The scripts, name and variable edits of a save, checked on their own."""
        scripts = EnvironmentScripts.model_validate(document).model_dump(mode="json")
        name = name.strip()
        if not 1 <= len(name) <= 80:
            raise EnvironmentInputError("Environment name must have 1-80 characters")
        if repo is None and project_id is None and any(scripts.values()):
            raise EnvironmentInputError("Global scope accepts only variables")
        parsed = [VariableEdit.model_validate(e) for e in edits]
        if len(parsed) != len({e.name for e in parsed}):
            raise EnvironmentInputError("Duplicate variable edit")
        return scripts, name, parsed

    @staticmethod
    async def _check_global_revision(conn: Any, user_id: str, expected: int) -> None:
        """Refuse an import previewed against other global variables than the current ones."""
        actual_global = (
            await conn.fetchval(
                "SELECT revision FROM agent_environments "
                "WHERE user_id=$1 AND repo IS NULL AND project_id IS NULL",
                user_id,
            )
            or 0
        )
        if expected != actual_global:
            raise EnvironmentConflict(
                "Global variables changed; preview the import again",
                current_revision=actual_global,
            )

    async def _create_environment_row(
        self,
        conn: Any,
        user_id: str,
        *,
        repo: str | None,
        name: str,
        team_id: str | None,
        copy_key: str | None = None,
        copy_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        """Insert an environment at revision 0, for the account or a team it may add to."""
        team: dict[str, Any] = {"team_role": None, "team_access_generation": None}
        if team_id is not None:
            if repo is None:
                raise EnvironmentInputError("A team environment belongs to one repository")
            access = await self._team_access(conn, user_id, team_id)
            if access is None:
                raise EnvironmentNotFound("Team not found")
            if access[0] not in _TEAM_EDITORS:
                raise EnvironmentForbidden(
                    "Only the team's owner and admins can add its environments"
                )
            team = {
                "team_role": access[0],
                "team_access_generation": access[1],
                "team_name": await conn.fetchval(
                    "SELECT name FROM agent_teams WHERE id=$1", team_id
                ),
            }
        return {
            **dict(
                await conn.fetchrow(
                    "INSERT INTO agent_environments"
                    "(id,user_id,repo,name,normalized_name,team_id,"
                    "copy_request_key,copy_request_fingerprint) "
                    "VALUES($1,$2,$3,$4,$5,$6,$7,$8) RETURNING *",
                    _id(),
                    user_id,
                    repo,
                    name,
                    name.casefold(),
                    team_id,
                    copy_key,
                    copy_fingerprint,
                )
            ),
            **team,
        }

    async def _row_to_save(
        self,
        conn: Any,
        user_id: str,
        *,
        repo: str | None,
        name: str,
        environment_id: str | None,
        revision: int,
        team_id: str | None,
        project_id: str | None,
    ) -> tuple[dict[str, Any], bool]:
        """The environment a save changes, at ``revision``, and whether the save created it."""
        if environment_id is None and repo is None:
            existing = await conn.fetchrow(
                "SELECT * FROM agent_environments "
                "WHERE user_id=$1 AND repo IS NULL AND project_id IS NULL",
                user_id,
            )
            environment_id = existing["id"] if existing else None
        created = not environment_id
        if environment_id:
            row = await self._environment_row(conn, user_id, environment_id, edit=True)
            if row["repo"] != repo:
                raise EnvironmentInputError("Environment repository cannot be changed")
        else:
            if revision != 0:
                raise EnvironmentConflict("Environment changed", current_revision=0)
            row = await self._create_environment_row(
                conn, user_id, repo=repo, name=name, team_id=team_id
            )
        if row["project_id"] != project_id:
            raise EnvironmentInputError("Environment project cannot be changed")
        if row["revision"] != revision:
            raise EnvironmentConflict(
                "Environment changed; refresh before saving",
                current_revision=row["revision"],
            )
        return row, created

    def _apply_variable_edits(
        self, stored: builtins.list[dict[str, Any]], edits: builtins.list[VariableEdit]
    ) -> tuple[builtins.list[dict[str, Any]], builtins.list[dict[str, Any]]]:
        """The edited variables, still encrypted, and the changes to record, without values."""
        values = {v["name"]: v for v in stored}
        changes: builtins.list[dict[str, Any]] = []
        for edit in edits:
            prior = values.get(edit.name)
            if edit.operation == "remove":
                values.pop(edit.name, None)
            elif edit.operation == "keep":
                if prior is None or (prior["secret"] and not edit.secret):
                    raise EnvironmentInputError(
                        "Secret values must be replaced when changing to ordinary variables"
                    )
                values[edit.name] = {**prior, "secret": edit.secret, "phase": edit.phase}
            else:
                assert edit.value is not None
                values[edit.name] = self._environment_encode(
                    [
                        EnvironmentVariable(
                            name=edit.name,
                            value=edit.value,
                            secret=edit.secret,
                            phase=edit.phase,
                        )
                    ]
                )[0]
            changes.append(
                {
                    "name": edit.name,
                    "operation": edit.operation,
                    "secret": edit.secret,
                    "phase": edit.phase,
                }
            )
        return list(values.values()), changes

    async def _wrote_version(
        self, conn: Any, row: Mapping[str, Any], user_id: str, revision: int
    ) -> bool:
        """Whether the team's audit log names ``user_id`` as who saved this version."""
        return bool(
            await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM agent_team_audit_events "
                "WHERE team_id=$1 AND target_id=$2 AND actor_user_id=$3 "
                "AND action IN ('environment_created','environment_updated') "
                "AND details->'revision'=to_jsonb($4::bigint))",
                row["team_id"],
                row["id"],
                user_id,
                revision,
            )
        )

    async def _took_effect(
        self,
        conn: Any,
        user_id: str,
        row: Mapping[str, Any],
        *,
        name: str,
        revision: int,
        scripts: dict[str, Any],
        edits: builtins.list[VariableEdit],
    ) -> bool:
        """Whether this save, made at ``revision``, already wrote the current version of ``row``.

        A client whose answer was lost sends the save again. Only the very next version counts, so
        that a save never hides one made in between, and only for the person and the changes that
        wrote it.
        """
        if row["revision"] != revision + 1 or row["name"] != name:
            return False
        before = await self._environment_version(conn, row["id"], revision) if revision else None
        saved = await self._environment_version(conn, row["id"], revision + 1)
        if saved is None or _json(saved["document"]) != scripts:
            return False
        if row.get("team_id") and not await self._wrote_version(conn, row, user_id, revision + 1):
            return False
        stored = await self._environment_stored_variables(conn, before["id"] if before else None)
        try:
            edited, changes = self._apply_variable_edits(stored, edits)
        except EnvironmentInputError:
            return False
        if _json(saved["changes"]) != changes:
            return False
        held = await self._environment_stored_variables(conn, saved["id"])
        wanted, current = (
            {v.name: v for v in self._environment_decode(values)} for values in (edited, held)
        )
        return wanted == current

    async def _repeated_save(
        self,
        conn: Any,
        user_id: str,
        *,
        repo: str | None,
        name: str,
        environment_id: str | None,
        revision: int,
        team_id: str | None,
        project_id: str | None,
        scripts: dict[str, Any],
        edits: builtins.list[VariableEdit],
    ) -> dict[str, Any] | None:
        """The environment, when this very save was stored before; else None."""
        if environment_id is None:
            environment_id = await conn.fetchval(
                "SELECT id FROM agent_environments WHERE user_id=$1 "
                "AND repo IS NOT DISTINCT FROM $2 AND team_id IS NOT DISTINCT FROM $3 "
                "AND project_id IS NULL AND archived_at IS NULL "
                "AND ($2::text IS NULL OR normalized_name=$4)",
                user_id,
                repo,
                team_id,
                name.casefold(),
            )
            if environment_id is None:
                return None
        row = await self._environment_row(conn, user_id, environment_id, edit=True)
        if (row["repo"], row["project_id"]) != (repo, project_id) or not await self._took_effect(
            conn, user_id, row, name=name, revision=revision, scripts=scripts, edits=edits
        ):
            return None
        return await self._environment_public(conn, row)

    async def save_environment(
        self,
        user_id: str,
        *,
        repo: str | None,
        name: str,
        environment_id: str | None,
        revision: int,
        document: dict[str, Any],
        edits: builtins.list[dict[str, Any]],
        expected_global_revision: int | None = None,
        team_id: str | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Publish one atomic validated revision, never storing raw values.

        ``team_id`` creates the environment for that team, which only its owner
        and admins may do; it is ignored when saving an existing environment,
        whose owner never changes. A team's environment is edited by its owner
        and admins, and each change is recorded in the team's audit log.

        ``project_id`` names the project whose existing environment this saves: it
        has no ``repo`` either, and is not to be taken for the account's globals.

        A save sent again after its answer was lost is answered with the version it made.
        """
        scripts, name, parsed = self._save_input(repo, name, document, edits, project_id=project_id)
        try:
            async with self._pool.acquire() as conn, conn.transaction():
                await self._environment_lock(conn, user_id)
                repeated = await self._repeated_save(
                    conn,
                    user_id,
                    repo=repo,
                    name=name,
                    environment_id=environment_id,
                    revision=revision,
                    team_id=team_id,
                    project_id=project_id,
                    scripts=scripts,
                    edits=parsed,
                )
                if repeated is not None:
                    return repeated
                if expected_global_revision is not None:
                    await self._check_global_revision(conn, user_id, expected_global_revision)
                row, created = await self._row_to_save(
                    conn,
                    user_id,
                    repo=repo,
                    name=name,
                    environment_id=environment_id,
                    revision=revision,
                    team_id=team_id,
                    project_id=project_id,
                )
                version = await self._environment_version(conn, row["id"], revision)
                old = await self._environment_stored_variables(
                    conn, version["id"] if version else None
                )
                values, changes = self._apply_variable_edits(old, parsed)
                await self._environment_check_merged(
                    conn,
                    user_id,
                    repo,
                    row["id"],
                    self._environment_decode(values),
                    team=row["team_id"] is not None,
                    project_id=project_id,
                )
                await conn.execute(
                    "UPDATE agent_environments SET name=$2,normalized_name=$3 WHERE id=$1",
                    row["id"],
                    name,
                    name.casefold(),
                )
                await self._team_environment_audit(
                    conn,
                    {**row, "name": name},
                    user_id,
                    "environment_created" if created else "environment_updated",
                    revision=revision + 1,
                )
                if repo is not None and row["team_id"] is None:
                    await self._default_first_save(conn, user_id, repo, row["id"], created=created)
                return await self._environment_publish(
                    conn, {**row, "name": name}, scripts, values, changes
                )
        except asyncpg.UniqueViolationError:
            raise EnvironmentConflict("An environment already uses this name") from None

    async def archive_environment(self, user_id: str, environment_id: str, revision: int) -> None:
        """Retain history and bindings while removing future default selection.

        Every account's default that named it is cleared, a team's members'
        included: none of them can select it any more. The owner of a personal
        one keeps a default while another of their own remains for the
        repository: the first of those created, the one that would have
        become the default had the removed one never been saved.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await self._environment_lock(conn, user_id)
            row = await self._environment_row(conn, user_id, environment_id, edit=True)
            if row["revision"] != revision or row["repo"] is None:
                raise EnvironmentConflict(
                    "Environment changed or cannot be archived", current_revision=row["revision"]
                )
            await conn.execute(
                "UPDATE agent_environments SET archived_at=NOW(),updated_at=NOW() WHERE id=$1",
                environment_id,
            )
            successor = None
            if row["team_id"] is None:
                successor = await conn.fetchval(
                    "SELECT id FROM agent_environments WHERE user_id=$1 AND repo=$2 "
                    "AND team_id IS NULL AND archived_at IS NULL ORDER BY created_at,id LIMIT 1",
                    row["user_id"],
                    row["repo"],
                )
            await conn.execute(
                "UPDATE agent_repository_environment_defaults "
                "SET environment_id=$2,revision=revision+1 WHERE environment_id=$1",
                environment_id,
                successor,
            )
            await self._team_environment_audit(conn, row, user_id, "environment_archived")

    async def set_environment_default(
        self, user_id: str, repo: str, environment_id: str | None, revision: int
    ) -> dict[str, Any]:
        """Set or clear the repository default with compare-and-swap."""
        async with self._pool.acquire() as conn, conn.transaction():
            await self._environment_lock(conn, user_id)
            if environment_id is not None:
                env = await self._environment_row(conn, user_id, environment_id)
                if env["repo"] != repo:
                    raise EnvironmentNotFound("Environment not found for this repository")
            current = await conn.fetchrow(
                "SELECT * FROM agent_repository_environment_defaults WHERE user_id=$1 AND repo=$2",
                user_id,
                repo,
            )
            if (current["revision"] if current else 0) != revision:
                raise EnvironmentConflict(
                    "Default environment changed",
                    current_revision=current["revision"] if current else 0,
                )
            return dict(
                await conn.fetchrow(
                    "INSERT INTO agent_repository_environment_defaults(user_id,repo,environment_id,revision) "
                    "VALUES($1,$2,$3,$4) ON CONFLICT(user_id,repo) DO UPDATE SET environment_id=$3,revision=$4 RETURNING *",
                    user_id,
                    repo,
                    environment_id,
                    revision + 1,
                )
            )

    async def copy_environment(
        self,
        user_id: str,
        environment_id: str,
        *,
        repo: str,
        name: str,
        revision: int,
        idempotency_key: str | None = None,
        team_id: str | None = None,
    ) -> dict[str, Any]:
        """Duplicate encrypted configuration without sharing future revisions.

        The source is any environment the account may use. The copy is the
        account's own, or with ``team_id`` that team's, which only its owner
        and admins may add to.
        """
        async with self._pool.acquire() as conn, conn.transaction():
            await self._environment_lock(conn, user_id)
            name = name.strip()
            if not 1 <= len(name) <= 80:
                raise EnvironmentInputError("Environment name must have 1-80 characters")
            fingerprint = hashlib.sha256(
                json.dumps(
                    [environment_id, revision, repo, name]
                    + ([team_id] if team_id is not None else []),
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            if idempotency_key:
                existing = await conn.fetchrow(
                    "SELECT * FROM agent_environments WHERE user_id=$1 AND copy_request_key=$2",
                    user_id,
                    idempotency_key,
                )
                if existing:
                    if existing["copy_request_fingerprint"] != fingerprint:
                        raise EnvironmentConflict("Idempotency key already used for another copy")
                    if existing["archived_at"] is not None:
                        raise EnvironmentConflict("Previous copy has been archived")
                    return await self._environment_public(
                        conn, await self._environment_row(conn, user_id, existing["id"])
                    )
            source = await self._environment_row(conn, user_id, environment_id)
            if source["revision"] != revision:
                raise EnvironmentConflict(
                    "Source environment changed", current_revision=source["revision"]
                )
            version = await self._environment_version(conn, environment_id, revision)
            assert version is not None
            values = await self._environment_stored_variables(conn, version["id"])
            row = await self._create_environment_row(
                conn,
                user_id,
                repo=repo,
                name=name,
                team_id=team_id,
                copy_key=idempotency_key,
                copy_fingerprint=fingerprint if idempotency_key else None,
            )
            await self._environment_check_merged(
                conn,
                user_id,
                repo,
                row["id"],
                self._environment_decode(values),
                team=team_id is not None,
            )
            await self._team_environment_audit(
                conn, row, user_id, "environment_created", copied_from=environment_id
            )
            if team_id is None:
                await self._default_first_save(conn, user_id, repo, row["id"], created=True)
            return await self._environment_publish(
                conn, row, _json(version["document"]), values, [{"operation": "copy"}]
            )

    async def restore_environment(
        self, user_id: str, environment_id: str, *, revision: int, source_revision: int
    ) -> dict[str, Any]:
        """Publish an owned historical snapshot as a new revision, with compare-and-swap."""
        async with self._pool.acquire() as conn, conn.transaction():
            await self._environment_lock(conn, user_id)
            row = await self._environment_row(conn, user_id, environment_id, edit=True)
            if row["revision"] != revision:
                raise EnvironmentConflict("Environment changed", current_revision=row["revision"])
            source = await self._environment_version(conn, environment_id, source_revision)
            if source is None:
                raise EnvironmentNotFound("Version not found")
            values = await self._environment_stored_variables(conn, source["id"])
            await self._environment_check_merged(
                conn,
                user_id,
                row["repo"],
                environment_id,
                self._environment_decode(values),
                team=row["team_id"] is not None,
                project_id=row["project_id"],
            )
            await self._team_environment_audit(
                conn, row, user_id, "environment_updated", restored_revision=source_revision
            )
            return await self._environment_publish(
                conn,
                row,
                _json(source["document"]),
                values,
                [{"operation": "restore", "source_revision": source_revision}],
            )

    async def _publish_project_environment(
        self,
        conn: Any,
        user_id: str,
        project_id: str,
        existing: Mapping[str, Any] | None,
        *,
        name: str,
        revision: int,
        scripts: dict[str, Any],
        edits: builtins.list[VariableEdit],
    ) -> dict[str, Any]:
        """Publish the next version of a project's environment, made here when it has none."""
        current_rev = int(existing["revision"]) if existing is not None else 0
        if current_rev != revision:
            raise EnvironmentConflict(
                "Environment changed; refresh before saving",
                current_revision=current_rev,
            )
        if existing is None:
            row = dict(
                await conn.fetchrow(
                    "INSERT INTO agent_environments"
                    "(id,user_id,repo,project_id,name,normalized_name) "
                    "VALUES($1,$2,NULL,$3,$4,$5) RETURNING *",
                    _id(),
                    user_id,
                    project_id,
                    name,
                    name.casefold(),
                )
            )
        else:
            row = dict(existing)
            await conn.execute(
                "UPDATE agent_environments SET name=$2,normalized_name=$3 WHERE id=$1",
                row["id"],
                name,
                name.casefold(),
            )
        version = (
            await self._environment_version(conn, row["id"], revision) if revision > 0 else None
        )
        old = await self._environment_stored_variables(conn, version["id"] if version else None)
        values, changes = self._apply_variable_edits(old, edits)
        await self._environment_check_merged(
            conn,
            user_id,
            None,
            row["id"],
            self._environment_decode(values),
            project_id=project_id,
        )
        return await self._environment_publish(
            conn, {**row, "name": name}, scripts, values, changes
        )

    async def save_project_environment(
        self,
        user_id: str,
        project_id: str,
        *,
        revision: int,
        document: dict[str, Any],
        edits: builtins.list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Create or publish a new revision of a Named Project's built-in 1:1 environment."""
        from cloud_agent.domain.projects import ProjectNotFound

        async with self._pool.acquire() as conn, conn.transaction():
            await self._environment_lock(conn, user_id)
            project = await conn.fetchrow(
                "SELECT id, name FROM agent_projects "
                "WHERE id=$1 AND user_id=$2 AND deleted_at IS NULL FOR SHARE",
                project_id,
                user_id,
            )
            if project is None:
                raise ProjectNotFound("Project not found.")
            scripts, env_name, parsed = self._save_input(
                None, project["name"], document, edits, project_id=project_id
            )
            existing = await conn.fetchrow(
                "SELECT * FROM agent_environments "
                "WHERE user_id=$1 AND project_id=$2 AND archived_at IS NULL FOR UPDATE",
                user_id,
                project_id,
            )
            if existing is not None and await self._took_effect(
                conn,
                user_id,
                existing,
                name=env_name,
                revision=revision,
                scripts=scripts,
                edits=parsed,
            ):
                published = await self._environment_public(conn, existing)
            else:
                published = await self._publish_project_environment(
                    conn,
                    user_id,
                    project_id,
                    existing,
                    name=env_name,
                    revision=revision,
                    scripts=scripts,
                    edits=parsed,
                )
        return {
            "environment": published,
            "globals": await self.get_global_environment(user_id),
        }
