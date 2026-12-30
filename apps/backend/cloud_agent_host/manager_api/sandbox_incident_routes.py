"""The sandbox manager's side of sandbox incidents: reading journals, and confirming rows."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.manager_api.routing import serves
from cloud_agent_host.sandbox_incidents import (
    DRAIN_REPLY_MAX_BYTES,
    DRAIN_SCRIPT,
    SandboxIncidents,
)
from cloud_agent_shared.contract.manager_host import (
    CONFIRM_INCIDENTS,
    IncidentsForgotten,
    IncidentsStored,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.manager_api.context import ManagerContext

DRAIN_TIMEOUT_S = 15
ROOT_UID = 0


def sandbox_incidents_for(
    supervisor: Callable[[], Any], manager: ChatSandboxManager | None
) -> SandboxIncidents:
    """The observer, reading journals through ``manager`` in groups ``supervisor`` runs.

    As root in the ``agent`` group: the journals are group-readable.
    """

    def read_journals(sandbox_id: str, request: bytes) -> bytes | None:
        owner = supervisor()
        found = None if manager is None or owner is None else owner.running_group(sandbox_id)
        if found is None or manager is None:
            return None
        spec, _container_id = found
        try:
            result = manager.exec_capture(
                spec,
                ["python3", "-I", "-c", DRAIN_SCRIPT],
                workdir="/",
                timeout_s=DRAIN_TIMEOUT_S,
                input_bytes=request,
                user_uid=ROOT_UID,
                user_gid=manager.backend.gid,
                max_stdout_bytes=DRAIN_REPLY_MAX_BYTES,
            )
        except SandboxError:
            return None
        return result.stdout if result.returncode == 0 else None

    return SandboxIncidents(read_journals=read_journals)


class IncidentRoutes:
    """``POST /sandbox-incidents/confirm``: forget rows the control plane stored."""

    def __init__(self, context: ManagerContext) -> None:
        self._context = context

    @serves(CONFIRM_INCIDENTS)
    async def confirm_incidents(self, body: IncidentsStored) -> IncidentsForgotten:
        """Forget the incidents the control plane confirmed it stored."""
        await self._context.endpoint_calls.run(self._context.incidents.confirm, body.confirmed)
        return IncidentsForgotten.model_construct(confirmed=True)
