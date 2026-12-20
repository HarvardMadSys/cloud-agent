"""Making an in-memory fake reachable the way the real storage layer is.

Production hands every caller the assembly: one object per capability, reached
by name (``storage.host_pool.get_host(...)``). A test fake usually implements
several capabilities in one class, because the scenario it stands in for spans
them -- and it would otherwise have to carry sixteen aliases of itself.

``AllCapabilities`` supplies those aliases. A
capability name resolves to the fake itself, and any other missing attribute
still raises ``AttributeError``, so a typo in a fake is still a failure.

The names come from ``cloud_agent.ports`` at import time rather than from a
list kept here, so a seventeenth capability cannot be reachable in production
and silently unreachable in a fake.
"""

from __future__ import annotations

import pathlib
from typing import Any

from tests.support.owners import CONNECTION_ID, connection_row

from cloud_agent.environments.environments import EnvironmentAccessRevoked
from cloud_agent.ports.sandbox import TerminalControlRoute

_PORTS = pathlib.Path(__file__).resolve().parents[2] / "apps" / "backend" / "cloud_agent" / "ports"

#: One name per port module, which is also the assembly's attribute name. A
#: capability whose mirror port was removed is not here: its fake is a
#: ``create_autospec`` of the caller's Protocol (see ``tests.support.narrow_fakes``).
CAPABILITIES = frozenset(p.stem for p in _PORTS.glob("*.py") if p.name != "__init__.py") | {
    "admin_conversations",
    "admin_runs",
    "admin_usage",
}


class AllCapabilities:
    """Mixin: answer every capability name with the fake itself."""

    async def ssh_group_state(self, *, thread_id: str):
        """Legacy fixtures have no chat that ever selected an SSH server."""
        return None

    async def list_model_connections(self, *, user_id: str) -> list[dict[str, Any]]:
        """Every fixture owner has one verified model connection, as every working owner does."""
        return [connection_row(user_id)]

    async def get_model_connection(self, *, user_id: str, connection_id: str):
        """The owner's one connection (:data:`~tests.support.owners.CONNECTION_ID`); any other is missing."""
        return connection_row(user_id) if connection_id == CONNECTION_ID else None

    async def bind_residency(self, **_kwargs: Any) -> bool:
        """The connection is unchanged, so a residency binds at its current revision."""
        return True

    async def enabled_operator_connections(self) -> list[dict[str, Any]]:
        """Legacy fixtures' deployment provides no model of its own."""
        return []

    async def listed_models(self, *, user_id: str) -> dict[str, tuple[str, ...]]:
        """Legacy fixtures' owners never ran an agent on their own sign-in."""
        return dict(getattr(self, "owner_listed_models", {}).get(user_id, {}))

    async def record_listed_models(
        self, *, job_id: str, attempt_id: int, lease_generation: int, runtime: str, models: Any
    ) -> bool:
        """Kept in order for a test to read; the job's fence is the real store's (DB tier)."""
        self.__dict__.setdefault("recorded_listed_models", []).append(
            (job_id, runtime, tuple(models))
        )
        return True

    async def adopt_agent_title(
        self, *, job_id: str, attempt_id: int, lease_generation: int, title: str
    ) -> bool:
        """Kept in order for a test to read; the fence is the real store's (DB tier)."""
        self.__dict__.setdefault("adopted_agent_titles", []).append((job_id, title))
        return True

    async def untold_incidents(self, **_kwargs: Any) -> dict[str, Any] | None:
        """Legacy fixtures' sandboxes have no incident to tell."""
        return None

    async def owns_job(self, *, job_id: str, user_id: str) -> bool:
        """Ownership as a fake's full job read answers it, as the routes once asked it."""
        job = await self.get_job(job_id)  # type: ignore[attr-defined]
        return job is not None and job["user_id"] == user_id and job.get("deleted_at") is None

    async def terminal_control_route(
        self, *, job_id: str, user_id: str
    ) -> TerminalControlRoute | None:
        """A terminal control call's one read, from the reads the route once made.

        The fake's job, readiness and host reads. A shared group that records
        no state reads as running, which is how the fake's start fence treats
        it, and the fence's ``host_revoked`` state is the group's host removed.
        """
        if not await self.owns_job(job_id=job_id, user_id=user_id):
            return None
        job = await self.get_job(job_id)  # type: ignore[attr-defined]
        sandbox = job.get("thread_sandbox")
        thread_id = job.get("thread_id")
        group = isinstance(sandbox, dict)
        state = (sandbox.get("state") or "running") if group else None
        return TerminalControlRoute(
            thread_id=thread_id,
            workspace_ready=sandbox is not None
            and bool(thread_id)
            and await self.thread_workspace_ready(thread_id=str(thread_id)),  # type: ignore[attr-defined]
            terminal_resume_pending=bool(job.get("terminal_resume_pending")),
            group_state=state,
            host_revoked=state == "host_revoked",
            host=await self.host_for_job(job_id=job_id),  # type: ignore[attr-defined]
            team_access_revoked=job.get("environment_binding_id") in self._revoked_team_bindings(),
        )

    def _revoked_team_bindings(self) -> set[str]:
        """Team bindings whose owner a test made leave the team; none unless it did."""
        return set(getattr(self, "revoked_team_bindings", ()))

    async def require_binding_access(self, user_id: str, binding_id: str) -> None:
        """Refuse a binding a test revoked, as a team's departed member's is refused."""
        if binding_id in self._revoked_team_bindings():
            raise EnvironmentAccessRevoked(
                "This chat uses an environment of a team you are no longer a member of"
            )

    def __getattr__(self, name: str) -> Any:
        """Resolve a capability name to this object; anything else is an error."""
        if name in CAPABILITIES:
            return self
        raise AttributeError(name)


class OneFake(AllCapabilities):
    """Wrap one flat fake so that every capability name resolves to it.

    For fakes built inline -- a ``SimpleNamespace`` of ``AsyncMock``s, say --
    where subclassing is not available. Attribute lookup falls through to the
    wrapped object, so the fake's own methods stay reachable under their own
    names as well as under a capability.
    """

    def __init__(self, inner: Any) -> None:
        """Hold the fake every capability will resolve to."""
        self._inner = inner

    def __getattr__(self, name: str) -> Any:
        """A capability name is this object; anything else is the fake's own.

        Unless the wrapped fake answers for it itself. That exception is what
        lets a test model a deployment assembled *without* one capability —
        ``goals = None`` on the inner object — instead of being handed this
        wrapper back and quietly getting a fake that pretends to have it.
        """
        try:
            return getattr(self._inner, name)
        except AttributeError:
            pass
        if name in CAPABILITIES:
            return self
        raise AttributeError(name)


class NoAccounts:
    """Opt-in for fakes whose owners have connected neither GitLab nor GitHub."""

    async def get_gitlab_connection(self, *, user_id: str) -> dict[str, Any] | None:
        """No GitLab account connected."""
        del user_id
        return None

    async def get_github_account(self, *, user_id: str) -> dict[str, Any] | None:
        """No GitHub account connected either."""
        del user_id
        return None


class EmptySkillLibrary:
    """Opt-in library for execution fakes whose scenarios do not select skills."""

    async def select_skills(
        self, *, user_id: str, skill_ids: list[int] | None
    ) -> list[dict[str, Any]]:
        """Return no defaults for these execution-only scenarios."""
        return []


class EmptyAttachments:
    """Opt-in upload store for execution fakes whose scenarios attach nothing.

    The claim path asks every turn how many uploads its conversation holds, so
    a fake that stands in for execution needs an answer even when the scenario
    is not about uploads at all.
    """

    async def count_thread_attachments(self, *, thread_id: str) -> int:
        """No conversation in these scenarios carries an upload."""
        return 0
