"""Owner environment persistence and frozen execution bindings."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    import builtins

    from cloud_agent_shared.environment import BoundEnvironment


class EnvironmentConfigurationRepository(Protocol):
    """Owned configuration, immutable history, defaults, and snapshot metadata."""

    async def list_environments(
        self, user_id: str, repo: str | None = None
    ) -> builtins.list[dict[str, Any]]:
        """List the account's own active configurations, then its teams', with test facts.

        A team's environments appear while the account is an active member of
        that active team. Defaults are the account's own, whichever kind they name.
        """
        ...

    async def get_environment(self, user_id: str, environment_id: str) -> dict[str, Any]:
        """Read an owned environment without exposing secret values."""
        ...

    async def get_global_environment(self, user_id: str) -> dict[str, Any]:
        """Read personal global variables, or the empty configuration without creating one."""
        ...

    async def get_project_environment(self, user_id: str, project_id: str) -> dict[str, Any]:
        """Read a Named Project's built-in 1:1 environment plus personal global variables."""
        ...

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
        ...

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
    ) -> dict[str, Any]:
        """Publish one atomic validated revision, never storing raw values.

        ``team_id`` creates the environment for that team, which only its owner
        and admins may do; it is ignored when saving an existing environment,
        whose owner never changes. A team's environment is edited by its owner
        and admins, and each change is recorded in the team's audit log.

        A save sent again after its answer was lost is answered with the version it made.
        """
        ...

    async def archive_environment(self, user_id: str, environment_id: str, revision: int) -> None:
        """Retain history and bindings while removing future default selection.

        Every account's default that named it is cleared, a team's members'
        included: none of them can select it any more. The owner of a personal
        one keeps a default while another of their own remains for the
        repository: the first of those created, the one that would have
        become the default had the removed one never been saved.
        """
        ...

    async def set_environment_default(
        self, user_id: str, repo: str, environment_id: str | None, revision: int
    ) -> dict[str, Any]:
        """Set or clear the repository default with compare-and-swap."""
        ...

    async def list_environment_versions(
        self, user_id: str, environment_id: str, before: int | None = None
    ) -> builtins.list[dict[str, Any]]:
        """Read at most fifty immutable history entries with secret-free values."""
        ...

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
        ...

    async def restore_environment(
        self, user_id: str, environment_id: str, *, revision: int, source_revision: int
    ) -> dict[str, Any]:
        """Publish an owned historical snapshot as a new revision, with compare-and-swap."""
        ...

    async def current_setup_fingerprints(
        self, user_id: str, environment_ids: builtins.list[str]
    ) -> dict[str, str | None]:
        """What a task started now would install, per environment; ``None`` without setup."""
        ...


class EnvironmentBindingRepository(Protocol):
    """Frozen bindings and the runtime views derived from them."""

    async def get_environment_binding(self, user_id: str, binding_id: str) -> BoundEnvironment:
        """Decrypt the exact immutable binding after proving ownership.

        Values bound from a team's environment are handed out only while the
        owner is still the member who bound them: every path that gives them
        to a container (a turn, a terminal, an action, a Fork, preparation, a
        test) reads them here. ``for_masking`` reads them anyway, for the
        redaction that must keep finding them after the owner leaves; such a
        caller never passes them on.
        """
        ...

    async def require_binding_access(self, user_id: str, binding_id: str) -> None:
        """Refuse a team binding whose owner is no longer the member who bound it.

        What :meth:`get_environment_binding` checks before it hands values out,
        for a path that hands none out itself but serves a process that holds
        them: an open terminal's output and input.
        """
        ...

    async def refresh_runtime_environment(
        self, user_id: str, binding_id: str, expected_revision: int
    ) -> dict[str, Any]:
        """Select latest runtime variables, preserving original setup inputs and scripts."""
        ...

    async def request_skip_environment_start(
        self, user_id: str, binding_id: str, job_id: str
    ) -> None:
        """Arm one user turn after a failed startup."""
        ...

    async def environment_for_claim(
        self, user_id: str, binding_id: str, job_id: str
    ) -> BoundEnvironment:
        """Read execution variables and consume one turn's startup recovery, retries included."""
        ...

    async def workspace_environment_view(self, user_id: str, thread_id: str) -> dict[str, Any]:
        """Read bound configuration, masked variables, preparation and each action's latest run."""
        ...

    async def redact_environment_steps(
        self, user_id: str, binding_id: str, steps: builtins.list[dict[str, Any]]
    ) -> builtins.list[dict[str, Any]]:
        """Mask read-only host output using the exact immutable binding."""
        ...

    async def bind_current_environment(self, user_id: str, environment_id: str) -> tuple[str, str]:
        """Freeze a configuration as a task would; return the binding and repository."""
        ...


class EnvironmentRunRepository(Protocol):
    """Disposable environment-test scheduling, leases, and receipts."""

    async def find_environment_run(
        self, user_id: str, key: str, selection: dict[str, Any], ref: str | None
    ) -> dict[str, Any] | None:
        """Return the original logical test request before resolving a branch."""
        ...

    async def fail_environment_preflight(
        self,
        run_id: str,
        host: str,
        generation: int,
        detail: str = "Environment credentials or repository access are unavailable",
    ) -> bool:
        """Release a fenced test claim before any host execution starts."""
        ...

    async def requeue_environment_run(self, run_id: str, host: str, generation: int) -> bool:
        """Put a claimed run that nothing executed yet back in the queue, for a later claim.

        False when it was claimed too often, was cancelled, or is not this claim's any more.
        """
        ...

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
        """Queue one isolated test per owner with an immutable binding."""
        ...

    async def get_environment_run(self, user_id: str, run_id: str) -> dict[str, Any]:
        """Read an owned test run and sanitized output."""
        ...

    async def cancel_environment_run(self, user_id: str, run_id: str) -> dict[str, Any]:
        """Fence cancellation and release queued or running tests."""
        ...

    async def list_environment_orphans(self, host: str) -> builtins.list[dict[str, Any]]:
        """Return this host's fenced tests awaiting exact cleanup."""
        ...

    async def maintain_environments(self) -> None:
        """Expire tests and collect only released archived references."""
        ...

    async def claim_environment_run(
        self,
        host: str,
        credential_hash: str,
        attestation: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Lease a queued test or prebuild within slot capacity."""
        ...

    async def update_environment_run(
        self, run_id: str, host: str, generation: int, update: dict[str, Any]
    ) -> bool:
        """Heartbeat or finish only the live matching test execution, with bounded masked output."""
        ...


class EnvironmentWorkspaceRepository(Protocol):
    """Retained-workspace actions and environment-preparation receipts."""

    async def create_environment_action_run(
        self, user_id: str, thread_id: str, binding_id: str, action_id: str, key: str
    ) -> dict[str, Any]:
        """Reserve an idempotent owner operation in a retained workspace.

        ``created`` is true in the answer to the call that made the run, and absent for a repeat.
        """
        ...

    async def get_environment_action_run(self, user_id: str, run_id: str) -> dict[str, Any]:
        """Read one owned manual operation."""
        ...

    async def update_environment_action_run(
        self, user_id: str, run_id: str, update: dict[str, Any]
    ) -> dict[str, Any]:
        """Record terminal identity and masked terminal status."""
        ...

    async def record_environment_preparation(
        self, user_id: str, thread_id: str, receipt: dict[str, Any]
    ) -> None:
        """Persist host receipts against the matching owned group binding."""
        ...

    async def record_worker_environment_preparation(
        self, job_id: str, attempt_id: int, generation: int, receipt: dict[str, Any]
    ) -> bool:
        """Persist a lifecycle receipt only under the matching live attempt fence."""
        ...


class EnvironmentExecutionRepository(
    EnvironmentBindingRepository, EnvironmentWorkspaceRepository, Protocol
):
    """Binding and preparation operations used while executing a turn."""


class EnvironmentRepository(
    EnvironmentConfigurationRepository,
    EnvironmentBindingRepository,
    EnvironmentRunRepository,
    EnvironmentWorkspaceRepository,
    Protocol,
):
    """The composed environment capability used by assembly and the full API."""
