"""The two independent lifecycle axes of a sandbox group (``agent_sandboxes``).

Storage SQL names the values through :attr:`GroupStateValue.sql` and :func:`sql_list` instead of
spelling out literals.
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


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
        {GroupState.PROVISIONING, GroupState.RUNNING, GroupState.STOPPING, GroupState.STOPPED}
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

#: As :data:`GROUP_STATE_TRANSITIONS`, for ``deletion_state``. An ``archived`` request always holds
#: an archive, so it never goes back to ``pending``.
DELETION_STATE_TRANSITIONS: Mapping[DeletionState, frozenset[DeletionState]] = {
    DeletionState.NONE: frozenset({DeletionState.PENDING}),
    DeletionState.PENDING: frozenset(
        {DeletionState.ARCHIVED, DeletionState.DELETED, DeletionState.FAILED}
    ),
    DeletionState.ARCHIVED: frozenset({DeletionState.DELETED, DeletionState.FAILED}),
    DeletionState.DELETED: frozenset(),
    DeletionState.FAILED: frozenset({DeletionState.PENDING, DeletionState.ARCHIVED}),
}


def sql_list(*values: GroupStateValue) -> str:
    """``values`` as a parenthesized SQL list, e.g. ``('cold', 'restoring')``."""
    return "(" + ", ".join(value.sql for value in values) + ")"
