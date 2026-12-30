"""What a chat's host runs in the sandbox for the control plane: scripts, and terminals.

These requests take more than their one call. A host that has to run an environment's scripts is
asked first whether it answers, because it is sent the environment's Secrets and may take minutes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.call import NoFields
from cloud_agent_shared.contract.manager_environment import (
    PREPARE_ENVIRONMENT,
    EnvironmentPrepareRequest,
    PreparedEnvironment,
)
from cloud_agent_shared.contract.manager_terminals import (
    OPEN_TERMINAL,
    OPEN_WITHOUT_PREPARATION_S,
    READ_TERMINAL_OUTPUT,
    ActionOutput,
    OpenedShell,
    StartedAction,
    TerminalCreateRequest,
)
from cloud_agent_shared.storable_text import storable_json

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic import BaseModel

    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
    from cloud_agent_shared.contract.manager_terminals import TerminalSignIn
    from cloud_agent_shared.environment import BoundEnvironment


async def prepare_environment(
    host: SandboxManagerClient,
    workspace_id: str,
    environment: BoundEnvironment,
    *,
    reading: type[BaseModel] = PreparedEnvironment,
) -> dict[str, Any]:
    """Have the environment's scripts run, and return what they did, or the part named ``reading``.

    Their output is stored, so what Postgres cannot store is replaced.
    """
    await host.require_reachable()
    request = EnvironmentPrepareRequest.model_construct(environment=environment)
    prepared = await host.send(
        PREPARE_ENVIRONMENT, request, reading=reading, workspace_id=workspace_id
    )
    receipt: dict[str, Any] = storable_json(prepared.model_dump(exclude_unset=True))
    return receipt


async def open_terminal(
    host: SandboxManagerClient,
    workspace_id: str,
    *,
    rows: int,
    cols: int,
    environment: BoundEnvironment | None = None,
    action_id: str | None = None,
    run_id: str | None = None,
    sign_in: TerminalSignIn | None = None,
    profiling: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Open one interactive terminal in a durable workspace, or run one environment action in it.

    ``sign_in`` names a member whose own agent CLI runs its login there, not a shell.
    """
    if environment is not None and environment.required:
        try:
            await host.require_reachable()
        except SandboxManagerError as exc:
            # That check failed. The request that opens the terminal was not sent.
            exc.sent = False
            raise
    else:
        environment = None
    opened = await host.send(
        OPEN_TERMINAL,
        TerminalCreateRequest.model_construct(
            rows=rows,
            cols=cols,
            environment=environment,
            action_id=action_id,
            run_id=run_id,
            sign_in=sign_in,
        ),
        # Only an action's terminal answers with what its command wrote and how it ended.
        reading=OpenedShell if action_id is None else StartedAction,
        profiling=profiling,
        timeout=OPEN_WITHOUT_PREPARATION_S if environment is None else None,
        workspace_id=workspace_id,
    )
    return opened.model_dump(exclude_unset=True)


async def terminal_output(
    host: SandboxManagerClient, workspace_id: str, terminal_id: str
) -> dict[str, Any]:
    """What became of the action that a terminal runs, with the masked end of what it wrote."""
    output = await host.send(
        READ_TERMINAL_OUTPUT,
        NoFields(),
        reading=ActionOutput,
        workspace_id=workspace_id,
        terminal_id=terminal_id,
    )
    summary: dict[str, Any] = storable_json(output.model_dump(exclude_unset=True))
    return summary
