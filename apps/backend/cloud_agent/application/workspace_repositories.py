"""Which of a conversation's repositories its owner may still see in the workspace.

A project's conversation has several, each in its own folder. One that GitHub no longer lets the
owner work on closes that folder and leaves the others open. What reaches every file at once, a
terminal, the whole download or a restore, needs all of them.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, NoReturn

from cloud_agent.application.conversation_access import Denied, Unknown, closed_repositories
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.projects import conversation_repositories
from cloud_agent.source_control.entitlement import RepoNotAllowed, RepoRenamed, project_refusal
from cloud_agent_shared.contract.manager_workspaces import REPOSITORY_CLOSED
from cloud_agent_shared.shared_protocol import CLOSED_REPOSITORIES_CAPABILITY
from cloud_agent_shared.workspace_browser import repository_folders

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent.domain.execution import JobRow
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
    from cloud_agent_shared.workspace_browser import ClosedReason

_Closed = Denied[RepoNotAllowed] | Unknown


def _reason(closed: _Closed) -> ClosedReason:
    return "access_unconfirmed" if isinstance(closed, Unknown) else "no_access"


def _raise(closed: _Closed, project: str | None, before: str = "") -> NoReturn:
    """Answer for a closed repository: 503 if a retry may open it, else 403 with what to do."""
    if isinstance(closed, Unknown):
        raise closed.reason
    message = f"{before}{project_refusal(closed.reason, project)}"
    raise Refused("forbidden", "repo_not_allowed", message) from closed.reason


def _settled(closed: Mapping[str, _Closed]) -> _Closed:
    """The answer to what needs every repository: a denied one, which no retry opens, first."""
    denied = (access for access in closed.values() if isinstance(access, Denied))
    return next(denied, None) or next(iter(closed.values()))


def _passing(closed: Mapping[str, _Closed]) -> _Closed:
    """The answer to what one repository would do for: one that a retry may open first."""
    unknown = (access for access in closed.values() if isinstance(access, Unknown))
    return next(unknown, None) or next(iter(closed.values()))


def _compact(value: list[Any]) -> str:
    return json.dumps(value, separators=(",", ":"))


@dataclass(frozen=True)
class WorkspaceRepositories:
    """The repositories of one workspace, and why each that is closed is, by its folder."""

    entries: list[dict[str, Any]]
    closed: dict[str, _Closed]
    project: str | None

    def require_open(self, path: str) -> None:
        """Refuse a path in a closed repository's folder, with that repository's own message."""
        closed = self.closed.get(path.split("/", 1)[0])
        if closed is not None:
            _raise(closed, self.project)

    def require_led_open(self, exc: SandboxManagerError) -> None:
        """Answer the host's refusal of a path that led into a closed repository's folder."""
        if self.closed and exc.status_code == REPOSITORY_CLOSED.status:
            _raise(_passing(self.closed), self.project)

    @property
    def closed_folders(self) -> str | None:
        """What a file request tells the host, which finds where a path leads."""
        if not self.closed:
            return None
        folders = [(str(entry["mount_path"]), str(entry["repo"])) for entry in self.entries]
        return _compact(
            repository_folders((folder, repo, folder in self.closed) for folder, repo in folders)
        )

    @property
    def git_mounts(self) -> str | None:
        """What a Git request tells the host of the project's repositories."""
        if not self.entries:
            return None
        return _compact(
            [
                {
                    "repo": entry["repo"],
                    "mount_path": entry["mount_path"],
                    "base_sha": entry.get("base_sha"),
                    **(
                        {"closed": _reason(self.closed[entry["mount_path"]])}
                        if entry["mount_path"] in self.closed
                        else {}
                    ),
                }
                for entry in self.entries
            ]
        )

    def mark_closed(self, body: dict[str, Any]) -> dict[str, Any]:
        """Say in the listing of the workspace's own folder which repositories are closed."""
        if not self.closed or body.get("path") or not body.get("entries"):
            return body
        entries = [
            {**entry, "omitted_reason": _reason(self.closed[entry["path"]])}
            if entry["path"] in self.closed
            else entry
            for entry in body["entries"]
        ]
        return {**body, "entries": entries}


async def _closed(
    *, job: JobRow, user: dict[str, Any], store: Any, app_credentials: Any | None
) -> dict[str, _Closed]:
    """The chat's repositories that are closed to the owner.

    One renamed or moved since the chat started stays open to an owner who may still push to it:
    a workspace operation asks GitHub for nothing by name.
    """
    closed = await closed_repositories(
        conversation_repositories(job),
        user["user_id"],
        store=store,
        app_credentials=app_credentials,
    )
    return {
        repo: access
        for repo, access in closed.items()
        if not isinstance(access.reason, RepoRenamed)
    }


async def _host_closes_folders(job: JobRow, store: Any) -> bool:
    sandbox: Mapping[str, Any] = job.get("thread_sandbox") or {}
    host = sandbox.get("host")
    return host is not None and await store.sandbox.host_advertises(
        host=str(host), capability=CLOSED_REPOSITORIES_CAPABILITY
    )


async def open_repositories(
    *, job: JobRow, user: dict[str, Any], store: Any, app_credentials: Any | None
) -> WorkspaceRepositories:
    """Recheck which of the workspace's repositories the owner may still access, at least one.

    A host that does not know of closed folders would serve them, so there every repository has to
    pass.
    """
    closed = await _closed(job=job, user=user, store=store, app_credentials=app_credentials)
    project = job.get("project_name")
    if closed and len(closed) == len(conversation_repositories(job)):
        _raise(_passing(closed), project)
    if closed and not await _host_closes_folders(job, store):
        _raise(_settled(closed), project)
    repositories = every_repository(job)
    folders = {
        str(entry["mount_path"]): closed[entry["repo"]]
        for entry in repositories.entries
        if entry["repo"] in closed
    }
    return replace(repositories, closed=folders)


def every_repository(job: JobRow) -> WorkspaceRepositories:
    """The workspace's repositories, none of them closed, for a request that needs all."""
    entries = [dict(entry) for entry in job.get("thread_repositories") or []]
    return WorkspaceRepositories(entries, {}, job.get("project_name"))


async def every_repository_open(
    *, job: JobRow, user: dict[str, Any], store: Any, app_credentials: Any | None
) -> bool:
    """Whether :func:`require_every_repository` passes, for what can also do without."""
    return not await _closed(job=job, user=user, store=store, app_credentials=app_credentials)


async def require_every_repository(
    *, job: JobRow, user: dict[str, Any], store: Any, app_credentials: Any | None
) -> WorkspaceRepositories:
    """Recheck every repository, for what shows the whole workspace at once."""
    closed = await _closed(job=job, user=user, store=store, app_credentials=app_credentials)
    if not closed:
        return every_repository(job)
    before = (
        "Terminals, the workspace download and restoring files reach every repository of this chat's "
        "project, and one of them is closed to you. "
        if len(conversation_repositories(job)) > 1
        else ""
    )
    _raise(_settled(closed), job.get("project_name"), before)
