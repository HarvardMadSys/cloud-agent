"""In-memory named multi-repository projects mixin for test storage fakes."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.ids import new_project_id
from cloud_agent.domain.projects import (
    ProjectConflict,
    ProjectNameTaken,
    ProjectNotFound,
    ResolvedProjectRepository,
    trimmed_project_name,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.ports.projects import ProjectConversationsAction


class FakeProjectsMixin:
    """In-memory implementation of :class:`~cloud_agent.ports.projects.ProjectRepository`."""

    def _named_projects_map(self) -> dict[str, dict[str, Any]]:
        return self.__dict__.setdefault("named_projects", {})

    def _thread_repos_map(self) -> dict[str, list[dict[str, Any]]]:
        return self.__dict__.setdefault("thread_repositories_by_thread", {})

    def _project_stats(self, user_id: str, project_id: str) -> tuple[int, int, Any]:
        jobs = getattr(self, "jobs", {})
        archived = getattr(self, "archived_threads", {})
        threads: set[str] = set()
        active = 0
        latest = None
        for job in jobs.values():
            if job.get("user_id") != user_id or job.get("project_id") != project_id:
                continue
            if job.get("deleted_at") is not None or job["thread_id"] in archived:
                continue
            threads.add(job["thread_id"])
            if job.get("state") in {"queued", "running"}:
                active += 1
            created = job.get("created_at")
            if created is not None and (latest is None or created > latest):
                latest = created
        return len(threads), active, latest

    def _project_view(self, row: dict[str, Any]) -> dict[str, Any]:
        tasks, active, last_activity = self._project_stats(row["user_id"], row["id"])
        return {
            **row,
            "repositories": [dict(item) for item in row["repositories"]],
            "task_count": tasks,
            "active_count": active,
            "last_activity_at": last_activity,
        }

    async def list_named_projects(self, *, user_id: str) -> list[dict[str, Any]]:
        rows = [
            self._project_view(row)
            for row in self._named_projects_map().values()
            if row["user_id"] == user_id and row["deleted_at"] is None
        ]
        minimum = datetime.min.replace(tzinfo=UTC)
        rows.sort(
            key=lambda item: (
                item["last_activity_at"] or item["updated_at"] or minimum,
                item["id"],
            ),
            reverse=True,
        )
        return rows

    async def get_named_project(
        self, *, user_id: str, project_id: str, include_deleted: bool = False
    ) -> dict[str, Any] | None:
        row = self._named_projects_map().get(project_id)
        if row is None or row["user_id"] != user_id:
            return None
        if not include_deleted and row["deleted_at"] is not None:
            return None
        return self._project_view(row)

    async def create_named_project(
        self,
        *,
        user_id: str,
        name: str,
        repositories: Sequence[ResolvedProjectRepository],
    ) -> dict[str, Any]:
        trimmed = trimmed_project_name(name)
        normalized = trimmed.lower()
        for existing in self._named_projects_map().values():
            if (
                existing["user_id"] == user_id
                and existing["deleted_at"] is None
                and existing["normalized_name"] == normalized
            ):
                raise ProjectNameTaken(f"A project named {trimmed!r} already exists.")
        now = datetime.now(UTC)
        project_id = new_project_id()
        row = {
            "id": project_id,
            "user_id": user_id,
            "name": trimmed,
            "normalized_name": normalized,
            "revision": 1,
            "repositories": [
                {"repo": item.repo, "mount_path": item.mount_path, "ordinal": item.ordinal}
                for item in repositories
            ],
            "created_at": now,
            "updated_at": now,
            "deleted_at": None,
        }
        self._named_projects_map()[project_id] = row
        return self._project_view(row)

    async def update_named_project(
        self,
        *,
        user_id: str,
        project_id: str,
        expected_revision: int,
        name: str,
        repositories: Sequence[ResolvedProjectRepository],
    ) -> dict[str, Any]:
        trimmed = trimmed_project_name(name)
        normalized = trimmed.lower()
        row = self._named_projects_map().get(project_id)
        if row is None or row["user_id"] != user_id or row["deleted_at"] is not None:
            raise ProjectNotFound("Project not found.")
        if row["revision"] != expected_revision:
            raise ProjectConflict(
                "This project changed since you opened it.", current_revision=row["revision"]
            )
        for other in self._named_projects_map().values():
            if (
                other["id"] != project_id
                and other["user_id"] == user_id
                and other["deleted_at"] is None
                and other["normalized_name"] == normalized
            ):
                raise ProjectNameTaken(f"A project named {trimmed!r} already exists.")
        row["name"] = trimmed
        row["normalized_name"] = normalized
        row["revision"] += 1
        row["updated_at"] = datetime.now(UTC)
        row["repositories"] = [
            {"repo": item.repo, "mount_path": item.mount_path, "ordinal": item.ordinal}
            for item in repositories
        ]
        return self._project_view(row)

    async def delete_named_project(
        self,
        *,
        user_id: str,
        project_id: str,
        conversations_action: ProjectConversationsAction = "keep",
    ) -> dict[str, Any]:
        row = self._named_projects_map().get(project_id)
        if row is None or row["user_id"] != user_id or row["deleted_at"] is not None:
            raise ProjectNotFound("Project not found.")
        now = datetime.now(UTC)
        row["deleted_at"] = now
        row["revision"] += 1
        row["updated_at"] = now
        jobs = getattr(self, "jobs", {})
        archived = getattr(self, "archived_threads", {})
        threads = {
            job["thread_id"]
            for job in jobs.values()
            if job.get("user_id") == user_id
            and job.get("project_id") == project_id
            and job.get("deleted_at") is None
        }
        affected = 0
        if conversations_action == "archive":
            for tid in threads:
                archived.setdefault(tid, now)
                affected += 1
        elif conversations_action == "delete":
            for job in jobs.values():
                if job["thread_id"] in threads:
                    job["deleted_at"] = now
            affected = len(threads)
        return {
            "project_id": project_id,
            "conversations_action": conversations_action,
            "affected_conversations": affected,
            "released_residencies": [],
        }

    async def list_thread_repositories(self, *, thread_id: str) -> list[dict[str, Any]]:
        return [dict(item) for item in self._thread_repos_map().get(thread_id, [])]

    async def record_thread_repository_bases(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        repository_bases: Sequence[tuple[str, str]],
    ) -> bool:
        fenced = getattr(self, "_fenced", None)
        if callable(fenced) and not fenced(attempt_id, lease_generation):
            return False
        job = getattr(self, "jobs", {}).get(job_id)
        if job is None:
            return False
        bases = {repo.casefold(): sha for repo, sha in repository_bases}
        for item in self._thread_repos_map().get(job["thread_id"], []):
            if not item.get("base_sha") and item["repo"].casefold() in bases:
                item["base_sha"] = bases[item["repo"].casefold()]
        job["thread_repositories"] = [
            dict(item) for item in self._thread_repos_map().get(job["thread_id"], [])
        ]
        return True

    async def _rollup_projects(
        self, *, user_id: str, archived: bool = False
    ) -> list[dict[str, Any]]:
        projects: dict[tuple[str | None, str | None], dict[str, Any]] = {}
        named = self._named_projects_map()
        if not archived:
            for row in named.values():
                if row["user_id"] == user_id and row["deleted_at"] is None:
                    projects[(row["id"], None)] = {
                        "repo": None,
                        "project_id": row["id"],
                        "project_name": row["name"],
                        "repositories": [dict(r) for r in row["repositories"]],
                        "task_count": 0,
                        "active_count": 0,
                        "last_activity_at": row["updated_at"],
                        "pinned_at": None,
                        "_threads": set(),
                    }
        jobs = getattr(self, "jobs", {})
        archived_threads = getattr(self, "archived_threads", {})
        pinned_threads = getattr(self, "pinned_threads", {})
        for job in jobs.values():
            if job["user_id"] != user_id or job.get("deleted_at") is not None:
                continue
            if (job["thread_id"] in archived_threads) is not archived:
                continue
            pid = job.get("project_id")
            if pid is not None:
                p_row = named.get(pid)
                if p_row is None or p_row["deleted_at"] is not None:
                    key = (None, None)
                    p_name, p_repos = None, None
                else:
                    key = (pid, None)
                    p_name = p_row["name"]
                    p_repos = [dict(r) for r in p_row["repositories"]]
            else:
                key = (None, job["repo"])
                p_name, p_repos = None, None
            entry = projects.setdefault(
                key,
                {
                    "repo": key[1],
                    "project_id": key[0],
                    "project_name": p_name,
                    "repositories": p_repos,
                    "task_count": 0,
                    "active_count": 0,
                    "last_activity_at": None,
                    "pinned_at": None,
                    "_threads": set(),
                },
            )
            entry["_threads"].add(job["thread_id"])
            entry["task_count"] = len(entry["_threads"])
            if job["state"] in {"queued", "running"}:
                entry["active_count"] += 1
            pinned_at = pinned_threads.get(job["thread_id"])
            if pinned_at is not None and (
                entry["pinned_at"] is None or pinned_at > entry["pinned_at"]
            ):
                entry["pinned_at"] = pinned_at
            created = job.get("created_at")
            if created is not None and (
                entry["last_activity_at"] is None or created > entry["last_activity_at"]
            ):
                entry["last_activity_at"] = created
        for entry in projects.values():
            entry.pop("_threads")
        minimum = datetime.min.replace(tzinfo=UTC)
        return sorted(
            projects.values(),
            key=lambda entry: (
                entry["pinned_at"] is not None,
                entry["pinned_at"] or minimum,
                entry["last_activity_at"] or minimum,
            ),
            reverse=True,
        )

    def _project_envs_map(self) -> dict[str, dict[str, Any]]:
        return self.__dict__.setdefault("project_environments", {})

    async def get_project_environment(self, user_id: str, project_id: str) -> dict[str, Any]:
        from cloud_agent_shared.environment import EnvironmentScripts

        project = await self.get_named_project(user_id=user_id, project_id=project_id)
        if project is None:
            raise ProjectNotFound("Project not found.")
        env = self._project_envs_map().get(project_id) or {
            "id": None,
            "repo": None,
            "project_id": project_id,
            "name": project["name"],
            "revision": 0,
            "variables": [],
            **EnvironmentScripts().model_dump(),
        }
        return {
            "environment": dict(env),
            "globals": {
                "id": None,
                "repo": None,
                "name": "Global",
                "revision": 0,
                "variables": [],
                **EnvironmentScripts().model_dump(),
            },
        }

    async def save_project_environment(
        self,
        user_id: str,
        project_id: str,
        *,
        revision: int,
        document: dict[str, Any],
        edits: Sequence[dict[str, Any]],
    ) -> dict[str, Any]:
        from cloud_agent.environments.environments import EnvironmentConflict
        from cloud_agent_shared.environment import EnvironmentScripts, VariableEdit

        project = await self.get_named_project(user_id=user_id, project_id=project_id)
        if project is None:
            raise ProjectNotFound("Project not found.")
        scripts = EnvironmentScripts.model_validate(document).model_dump(mode="json")
        current = self._project_envs_map().get(project_id)
        cur_rev = int(current["revision"]) if current is not None else 0
        if cur_rev != revision:
            raise EnvironmentConflict("Environment changed", current_revision=cur_rev)
        now = datetime.now(UTC)
        vars_by_name = {v["name"]: dict(v) for v in (current or {}).get("variables", [])}
        for raw in edits:
            edit = VariableEdit.model_validate(raw)
            if edit.operation == "remove":
                vars_by_name.pop(edit.name, None)
            elif edit.operation == "replace":
                vars_by_name[edit.name] = {
                    "name": edit.name,
                    "secret": edit.secret,
                    "phase": edit.phase,
                    "value": None if edit.secret else edit.value,
                    "is_set": True,
                    "updated_at": now,
                }
            elif edit.operation == "keep" and edit.name in vars_by_name:
                vars_by_name[edit.name]["phase"] = edit.phase
        saved = {
            "id": (current or {}).get("id") or f"env_{project_id}",
            "repo": None,
            "project_id": project_id,
            "name": project["name"],
            "revision": cur_rev + 1,
            "can_edit": True,
            "archived": False,
            "updated_at": now,
            "variables": sorted(vars_by_name.values(), key=lambda item: item["name"]),
            **scripts,
        }
        self._project_envs_map()[project_id] = saved
        return await self.get_project_environment(user_id, project_id)
