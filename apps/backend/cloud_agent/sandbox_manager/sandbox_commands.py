"""The requests to a host that take more than their one call.

A host that has to run an environment's scripts is asked first whether it answers, because it is
sent the environment's Secrets and may take minutes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerError,
    identity_from_row,
)
from cloud_agent_shared.contract.call import NoFields, Unread
from cloud_agent_shared.contract.manager_environment import (
    PREPARE_ENVIRONMENT,
    EnvironmentPrepareRequest,
    PreparedEnvironment,
)
from cloud_agent_shared.contract.manager_host import READ_INVENTORY, HeldSandboxes, InventoryRequest
from cloud_agent_shared.contract.manager_sessions import (
    FORK_S,
    FORK_SESSION,
    FORK_WITH_PLUGINS_S,
    REGISTER_GROUP,
    RecordedFork,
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
from cloud_agent_shared.sandbox_manager_wire import SharedGroupIdentity, member_manifest
from cloud_agent_shared.shared_protocol import FORK_FILES_MARGIN_S, FORK_FILES_S
from cloud_agent_shared.storable_text import storable_json

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pydantic import BaseModel

    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
    from cloud_agent_shared.contract.manager_sessions import SharedForkRequest
    from cloud_agent_shared.contract.manager_terminals import TerminalSignIn
    from cloud_agent_shared.environment import BoundEnvironment


async def register_group(host: SandboxManagerClient, sandbox: Mapping[str, Any]) -> None:
    """Tell the host which chats the group of a durable sandbox row has.

    A Sandbox Manager that was restarted reads the group and the chat it was made for from the
    container's labels. Only the control plane knows the chats that were forked into it.
    """
    members = member_manifest(
        raw for raw in sandbox.get("group_members") or [] if isinstance(raw, dict)
    )
    origin = str(sandbox.get("origin_thread_id") or "")
    if not origin or not members:
        raise SandboxManagerError(502, "The shared sandbox manifest is incomplete.")
    group = SharedGroupIdentity.model_construct(**identity_from_row(sandbox, members=members))
    await host.send(REGISTER_GROUP, group, reading=Unread, thread_id=origin)


def fork_timeout_s(*, plugins: bool, own_files: bool) -> float:
    """How long a request to fork a session waits: longer than its host may work on it."""
    session = FORK_WITH_PLUGINS_S if plugins else FORK_S
    return session + (FORK_FILES_S + FORK_FILES_MARGIN_S if own_files else 0.0)


async def fork_session(
    host: SandboxManagerClient, source_thread_id: str, fork: SharedForkRequest, *, plugins: bool
) -> dict[str, Any] | None:
    """Make a child of the chat's session, and return the receipt as it is stored.

    Nothing if a field of the receipt that is compared is wrong. The host may have made the child.

    ``plugins`` says whether the child installs any before its agent starts.
    """
    try:
        receipt = await host.send(
            FORK_SESSION,
            fork,
            reading=RecordedFork,
            timeout=fork_timeout_s(plugins=plugins, own_files=fork.copy_to is not None),
            thread_id=source_thread_id,
        )
    except SandboxManagerError as exc:
        if exc.unreadable:
            return None
        raise
    return receipt.model_dump(exclude_unset=True)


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


async def held_sandboxes(
    host: SandboxManagerClient, *, thread_id: str | None = None, timeout: float | None = None
) -> list[dict[str, Any]]:
    """The sandboxes that the host holds, or only that of the chat ``thread_id``.

    A container whose files a move could only set aside counts as a stopped one: deleting it
    deletes those files.

    Raises:
        SandboxManagerError: Also while the host holds a container that Docker cannot read. The rows
            are then not all of what it holds, and releasing a server asks for them to learn that it
            holds nothing.
    """
    asked = InventoryRequest.model_construct(thread_id=thread_id)
    held = await host.send(READ_INVENTORY, asked, reading=HeldSandboxes, timeout=timeout)
    if held.unreadable:
        raise SandboxManagerError(
            503, "The server holds a sandbox container that Docker cannot read."
        )
    return [row.model_dump() for row in (*held.sandboxes, *held.aside)]
