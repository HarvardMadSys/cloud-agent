"""Shared retained-session lifecycle primitives."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_shared.contract import manager_members, manager_start
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY

if TYPE_CHECKING:
    from cloud_agent_shared.contract.call import Refusal

DEFAULT_CHAT_IDLE_TIMEOUT_S = float(HOST_SETTINGS_BY_KEY["chat_idle_timeout_s"].default)
DEFAULT_SWEEP_INTERVAL_S = 5.0


class SessionBusy(SandboxError):
    """Another fenced owner is already using this chat member."""

    #: What the refused acquire had already done to the container (``ContainerChange``).
    container_action: str | None = None
    #: The group's final archive waits for the disk to have room.
    disk_full: bool = False


class SessionInTransition(SessionBusy):
    """An operation in progress holds the group, and ends by itself: ask again.

    Any other :class:`SessionBusy` lasts until someone acts.
    """


class RunsNotEnded(SessionBusy):
    """The workspace's files may still change under a run, which a copy or a restore waits for."""


class SessionLeaseLost(SandboxError):
    """A local operation carried a stale or unknown activation lease."""

    container_action: str | None = None


class SessionChanged(SessionLeaseLost):
    """The group changed while a request worked outside the lock; the same request may be retried."""


class ActivationUnknown(SessionLeaseLost):
    """The token is no activation that this process gave out: it started since.

    Nothing was done for it, and a new activation may serve the same turn.
    """

    def __init__(self) -> None:
        super().__init__("shared member activation lease is stale")


class StaleStartFence(SessionLeaseLost):
    """A request would start a stopped group under a start fence already sealed.

    A checkpoint of the group's last stop may name that fence, so a start under it
    would change the group after its checkpoint. The control plane fences again and retries.
    """


#: A sandbox manager's 503 to every request for a chat: after its start, until this host's service
#: has confirmed the archive policy, and while it stops.
MANAGER_NOT_READY = "sandbox archive policy has not been confirmed"
MANAGER_STOPPING = "sandbox manager is shutting down"

#: On the 409 of a sandbox manager's route that answers no :class:`.Call` yet: the code of the
#: refusal it is. A route that answers one sends ``REFUSAL_HEADER`` instead.
CONFLICT_HEADER = "X-Sandbox-Conflict"
CONFLICTS = frozenset(refusal.code for refusal in manager_members.CONFLICTS)

#: What a refused acquire says that did nothing to the group's container.
CONTAINER_ACTION_NONE = "none"
#: On a sandbox manager's error: ``1`` when its whole detail is written for the chat's owner. Any
#: other detail may quote Docker, the host or the agent's CLI, and stays on this host.
OWNER_READABLE_HEADER = "X-Sandbox-Owner-Readable"
#: Longest a request waits at any one conflict without its own ``conflict_wait_s``.
CONFLICT_WAIT_S = 30.0

#: How long the runner waits for a member's CLI to start, and for one whose plugin packages are
#: installed first.
RESIDENT_START_TIMEOUT_S = manager_start.OPEN_RESIDENT.timeout_s
RESIDENT_PLUGIN_START_TIMEOUT_S = 960.0
#: How much earlier the sandbox manager gives a start up, so the runner still reads why.
_RESIDENT_START_ANSWER_S = 10.0

#: How long the sandbox manager gives one archive operation, from its wait for a capture slot to
#: the last Docker call. Loading a checkpoint or an installation snapshot is one.
ARCHIVE_OPERATION_TIMEOUT_S = 12 * 60.0
#: How long the runner waits for an acquire that loads one: the whole of that, then what any
#: acquire gets to create and start the container.
LOADING_ACQUIRE_TIMEOUT_S = ARCHIVE_OPERATION_TIMEOUT_S + 180.0


def resident_start_timeout_s(*, plugins: bool) -> float:
    """How long the runner waits for a resident start."""
    return RESIDENT_PLUGIN_START_TIMEOUT_S if plugins else RESIDENT_START_TIMEOUT_S


def resident_start_deadline(*, plugins: bool) -> float:
    """When a resident start that begins now is given up, on the monotonic clock."""
    return time.monotonic() + resident_start_timeout_s(plugins=plugins) - _RESIDENT_START_ANSWER_S


def conflict_deadline(shared: float | None) -> float:
    """The deadline of one conflict wait: the request's ``shared`` one, or its own."""
    return shared if shared is not None else time.monotonic() + CONFLICT_WAIT_S


def conflict_refusal(exc: SessionBusy | SessionLeaseLost) -> Refusal:
    """The refusal that ``exc`` is to the caller of the sandbox manager."""
    if isinstance(exc, SessionInTransition):
        return manager_members.TRANSITION
    if isinstance(exc, SessionBusy):
        return manager_members.DISK_FULL if exc.disk_full else manager_members.BUSY
    if isinstance(exc, SessionChanged):
        return manager_members.CHANGED
    if isinstance(exc, ActivationUnknown):
        return manager_members.ACTIVATION_UNKNOWN
    return manager_members.LEASE_LOST
