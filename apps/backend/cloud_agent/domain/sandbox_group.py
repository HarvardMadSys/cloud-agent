"""The two independent lifecycle axes of a sandbox group (``agent_sandboxes``).

Storage SQL names the values through :attr:`GroupStateValue.sql` and :func:`sql_list` instead of
spelling out literals.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, TypedDict

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime


class GroupStateValue(StrEnum):
    """A value of one of the two axes, with its SQL spelling."""

    @property
    def sql(self) -> str:
        """The value as an SQL string literal, e.g. ``'running'``."""
        return f"'{self.value}'"


class GroupState(GroupStateValue):
    """``agent_sandboxes.state``: where the group's container is."""

    PROVISIONING = "provisioning"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    STOPPED = "stopped"
    LOST = "lost"
    #: Handed over: the group lives in its checkpoint until a host restores it.
    COLD = "cold"
    RESTORING = "restoring"


class DeletionState(GroupStateValue):
    """``agent_sandboxes.deletion_state``: how far the group's deletion has gone."""

    NONE = "none"
    PENDING = "pending"
    ARCHIVED = "archived"
    DELETED = "deleted"
    FAILED = "failed"


#: Deletion in progress or done. A ``failed`` deletion kept its container, and the group serves its
#: chats like any other.
DELETED_GROUP_STATES = (DeletionState.PENDING, DeletionState.ARCHIVED, DeletionState.DELETED)


#: The column's default.
INITIAL_GROUP_STATE = GroupState.PROVISIONING

#: The other states the store's writes can move a group to. ``test_sandbox_group_transitions.py``
#: requires it to be exactly what the SQL statements can do; several do not test the state they
#: replace.
GROUP_STATE_TRANSITIONS: Mapping[GroupState, frozenset[GroupState]] = {
    GroupState.PROVISIONING: frozenset(
        {
            GroupState.STARTING,
            GroupState.RUNNING,
            GroupState.STOPPING,
            GroupState.STOPPED,
            GroupState.LOST,
        }
    ),
    GroupState.STARTING: frozenset(
        {GroupState.PROVISIONING, GroupState.RUNNING, GroupState.STOPPING, GroupState.LOST}
    ),
    GroupState.RUNNING: frozenset(
        {GroupState.PROVISIONING, GroupState.STOPPING, GroupState.STOPPED, GroupState.LOST}
    ),
    GroupState.STOPPING: frozenset(
        {GroupState.PROVISIONING, GroupState.RUNNING, GroupState.STOPPED, GroupState.LOST}
    ),
    GroupState.STOPPED: frozenset(
        {
            GroupState.PROVISIONING,
            GroupState.STARTING,
            GroupState.RUNNING,
            GroupState.STOPPING,
            GroupState.LOST,
            GroupState.COLD,
        }
    ),
    GroupState.LOST: frozenset(
        {
            GroupState.PROVISIONING,
            GroupState.RUNNING,
            GroupState.STOPPING,
            GroupState.STOPPED,
            GroupState.COLD,
        }
    ),
    GroupState.COLD: frozenset(
        {
            GroupState.PROVISIONING,
            GroupState.RUNNING,
            GroupState.STOPPING,
            GroupState.LOST,
            GroupState.RESTORING,
        }
    ),
    GroupState.RESTORING: frozenset(
        {GroupState.RUNNING, GroupState.STOPPING, GroupState.LOST, GroupState.COLD}
    ),
}

#: The column's default.
INITIAL_DELETION_STATE = DeletionState.NONE

#: As :data:`GROUP_STATE_TRANSITIONS`, for ``deletion_state``. An ``archived`` request keeps
#: its state when an attempt fails, until it is resumed and completes.
DELETION_STATE_TRANSITIONS: Mapping[DeletionState, frozenset[DeletionState]] = {
    DeletionState.NONE: frozenset({DeletionState.PENDING}),
    DeletionState.PENDING: frozenset(
        {DeletionState.ARCHIVED, DeletionState.DELETED, DeletionState.FAILED}
    ),
    DeletionState.ARCHIVED: frozenset({DeletionState.DELETED}),
    DeletionState.DELETED: frozenset(),
    DeletionState.FAILED: frozenset({DeletionState.PENDING}),
}


def sql_list(*values: GroupStateValue) -> str:
    """``values`` as a parenthesized SQL list, e.g. ``('cold', 'restoring')``."""
    return "(" + ", ".join(value.sql for value in values) + ")"


class SandboxMemberRow(TypedDict):
    """One member of a thread's group, as the read shape lists it beside the thread's own row.

    Built by ``jsonb_build_object``, so ``admitted_at`` is the timestamp's ISO text.
    """

    thread_id: str
    native_session_id: str | None
    native_state: str
    context_status: str
    activation_generation: int
    process_generation: int
    residency_generation: int
    resident_state: str
    resident_slot_id: int | None
    active_attempt_id: int | None
    admitted_job_id: str | None
    admitted_at: str | None
    last_settled_job_id: str | None
    forked_from_thread_id: str | None
    fork_anchor_job_id: str | None


class SandboxRestoreRow(TypedDict):
    """The checkpoint a restoring group is recreated from."""

    checkpoint_id: str
    object_key: str
    version_id: str | None
    sha256: str
    size_bytes: int
    base_image: str
    format_version: int


class ThreadSandboxRow(TypedDict):
    """A thread's sandbox as storage reads it: its group's row, its membership's and the peers.

    The columns of ``THREAD_SANDBOX_SOURCE``. A job's ``thread_sandbox`` is the same row read
    as JSON, so its timestamps are text there.
    """

    thread_id: str
    sandbox_id: str
    generation: int
    host: str
    container_id: str | None
    container_name: str
    runtime_id: str
    runtime_version: str | None
    sandbox_image_digest: str | None
    execution_profile: str
    state: str
    memory_limit: str
    cpu_limit: str
    disk_limit_mib: int
    stop_timeout_seconds: int
    context_status: str
    activation_generation: int
    process_generation: int
    active_attempt_id: int | None
    admitted_job_id: str | None
    admitted_at: datetime | None
    last_settled_job_id: str | None
    native_session_id: str | None
    idle_deadline: datetime | None
    last_error: str | None
    created_at: datetime
    updated_at: datetime
    fork_operation_id: str | None
    origin_thread_id: str
    resident_state: str
    residency_generation: int
    resident_slot_id: int | None
    resident_slot_capacity: int
    native_state: str
    forked_from_thread_id: str | None
    fork_anchor_job_id: str | None
    group_last_activity_at: datetime
    workspace_pr_url: str | None
    workspace_pull_requests: Any
    workspace_epoch: int
    native_fork_capable: bool
    mid_turn_input_capable: bool
    group_members: list[SandboxMemberRow]
    start_seq: int
    restore_attempts: int
    restore: SandboxRestoreRow | None


@dataclass(frozen=True, slots=True)
class LostRestorePoint:
    """The checkpoint a lost sandbox would be restored from, as its receipt records it."""

    checkpoint_id: str
    object_key: str
    version_id: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class TerminalControlRoute:
    """What an attached terminal's input, resize or kill needs, read at once.

    The answers of three reads for the job's owner: the job itself,
    ``Storage.sandbox.thread_workspace_ready``, and the host
    ``host_for_job`` names. Every other workspace request takes its group's
    state and host from here too, before it reaches the host.
    """

    thread_id: str | None
    #: Whether the chat's group lets its owner change the workspace now.
    workspace_ready: bool
    #: A settled turn's terminals still wait for the manager to resume them.
    terminal_resume_pending: bool
    #: The state of the chat's group; ``None`` when the chat has none.
    group_state: str | None
    #: Whether the group's host was removed from the pool.
    host_revoked: bool
    #: ``host`` and ``sandbox_manager_url``, as ``host_for_job`` returns them,
    #: or ``None`` when the job names no host.
    host: dict[str, Any] | None
    #: Whether the chat runs a team's environment whose owner is no longer the
    #: member who bound it: they left, or left and rejoined, or the team is gone.
    team_access_revoked: bool = False
