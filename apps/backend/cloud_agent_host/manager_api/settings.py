"""What the runner tells the sandbox manager, and what it reads back: settings and health."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent_host.archive.sandbox_archive_s3 import SandboxArchiveConfigError
from cloud_agent_host.manager_api import sandbox_manager_profiling_policy
from cloud_agent_host.manager_api.routing import route, serves
from cloud_agent_host.network.guest_network_resync import resync_interval
from cloud_agent_host.refused_call import Refused
from cloud_agent_host.terminal_session import _TerminalLimits
from cloud_agent_shared.contract.call import CONFLICT, INVALID
from cloud_agent_shared.contract.manager_host import (
    APPLY_ARCHIVE_SETTINGS,
    APPLY_HOST_SETTINGS,
    APPLY_PROFILING_POLICY,
    AppliedHostSettings,
    AppliedProfilingPolicy,
    ArchiveSettingsPush,
    ArchiveStatus,
    HostSettingsPush,
    ProfilingPolicyPush,
)
from cloud_agent_shared.host_settings import (
    SANDBOX_MANAGER_SETTING_KEYS,
    admin_values,
    default_values,
    resolve,
)
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicyError

if TYPE_CHECKING:
    from cloud_agent_host.manager_api.context import ManagerContext

_DEFAULT_SETTINGS = default_values(SANDBOX_MANAGER_SETTING_KEYS)


class SettingsRoutes:
    """The runner's configuration pushes and its health probe."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context

    @serves(APPLY_PROFILING_POLICY)
    async def profiling_policy(self, body: ProfilingPolicyPush) -> AppliedProfilingPolicy:
        """Accept the profiling policy this host's runner pushes."""
        return await self._context.endpoint_calls.run(
            sandbox_manager_profiling_policy.apply_received_policy, body
        )

    @serves(APPLY_HOST_SETTINGS)
    async def host_settings(self, body: HostSettingsPush) -> AppliedHostSettings:
        """Apply the complete admin configuration, with defaults for missing keys.

        Answers with what it now applies and what its own would be, this host's confirmation.
        """
        return await self._context.endpoint_calls.run(self._apply_host_settings, body)

    def _apply_host_settings(self, body: HostSettingsPush) -> AppliedHostSettings:
        settings = self._context.settings
        admin = {
            **_DEFAULT_SETTINGS,
            **admin_values(body.settings, SANDBOX_MANAGER_SETTING_KEYS),
        }
        applied = resolve(admin, settings.local)
        # Checked before anything changes, so that a push applies whole or not at all.
        resync_s = resync_interval(applied["kata_guest_network_resync_s"])
        self._context.terminals.configure(
            idle_ttl_s=float(applied["terminal_idle_ttl_s"]),
            hard_ttl_s=float(applied["terminal_hard_ttl_s"]),
            max_sessions=int(applied["terminal_max_sessions"]),
            max_sessions_per_workspace=int(applied["terminal_max_sessions_per_workspace"]),
            limits=_TerminalLimits.from_settings(applied),
        )
        self._context.supervisor.set_idle_timeout_s(float(applied["chat_idle_timeout_s"]))
        if self._context.retained_manager is not None:
            self._context.retained_manager.network.guest_resync.configure(resync_s)
        settings.apply(applied)
        return AppliedHostSettings.model_construct(applied=applied, local=settings.local)

    @serves(APPLY_ARCHIVE_SETTINGS)
    async def sandbox_archive_settings(self, body: ArchiveSettingsPush) -> ArchiveStatus:
        """Apply one complete DB policy and confirm its exact revision.

        The policy carries no access key: the control plane signs each S3 request.
        """
        controller = self._context.archive_controller
        if controller is None:
            raise Refused(CONFLICT, "sandbox manager does not use dynamic sandbox archive settings")

        context = self._context
        try:
            # Apply first: reconciliation may at once archive an orphaned container.
            status = await context.endpoint_calls.run(controller.apply, body.settings)
            if not context.supervisor_start.ready:
                # It reads every container of the host, and the runner sends the policy again
                # when that takes longer than it waits.
                await context.joined_reads.read(
                    "supervisor start", context.container_pool, context.supervisor_start
                )
            return ArchiveStatus.model_construct(**status)
        except (SandboxArchivePolicyError, SandboxArchiveConfigError) as exc:
            raise Refused(INVALID, str(exc)) from exc
        except ValueError as exc:
            raise Refused(CONFLICT, str(exc)) from exc

    @route("GET", "/health")
    async def health(self) -> dict[str, Any]:
        """Answer for this sandbox manager, with its archive's state."""
        return await self._context.endpoint_calls.run(self._health)

    def _health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "sandbox_archives": self._archive_health(),
            "retained_docker_data_root": self._context.retained_docker_data_root,
        }

    def _archive_health(self) -> dict[str, Any]:
        context = self._context
        if context.archive_controller is None:
            return {"enabled": False}
        return {
            **context.archive_controller.status(),
            "supervisor_ready": context.supervisor_start.ready,
            "shutdown_candidates": (
                context.supervisor.shutdown_archive_candidate_count()
                if context.supervisor_start.ready
                else 0
            ),
        }
