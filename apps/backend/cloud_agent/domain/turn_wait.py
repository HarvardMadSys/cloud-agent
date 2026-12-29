"""Why one turn that has not begun waits.

A host that asks for work gets the oldest turn it may take, and nothing records why another was
left (:mod:`cloud_agent.storage.repositories.attempt_commands.claims`). :func:`why_turn_waits`
says it for one turn, from what that claim reads.

The order is the claim's: first what holds whichever host asks (the turn, then its owner), then the
hosts. A host's obstacles come in the order of the claim too, but for one thing. What a free slot
would not put right comes before a host that is full, as in the queue's alarm
(:func:`cloud_agent.deployment.operational_health.queue_alarm`).

Two things a host says only as it asks, so its last heartbeat stands in for them: whether its
storage is short, and its kernels, for which its sandbox runtime does. The limit on restores at once is
the claim's own and is not told apart here: such a turn waits for a cause that is not known.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from cloud_agent.domain.execution import QUEUED, RUNNING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

TurnWaitCause = Literal[
    # No host is handed any turn until the deployment has a signing key.
    "not_set_up",
    # The owner may not use agents, which ends the turn within a minute.
    "account_out_of_use",
    # A host took the turn, could not begin it and gave it back.
    "handed_back",
    "earlier_turn",
    "account_limit",
    # Of the one host that can run the turn, or, without one, of all that could.
    "server_removed",
    "server_offline",
    "server_outdated",
    "server_held",
    "server_draining",
    "server_not_ready",
    "server_short_of_room",
    "server_full",
    # Its sandbox is being stopped, deleted, copied or restored for another chat.
    "sandbox_busy",
    "archives_off",
    "restore_failed",
    # A host has the turn, and its agent does not have the message yet.
    "sign_in",
    "restoring",
    "starting",
    "unknown",
]

#: What can keep a host from a turn, from the farthest from taking it to the nearest.
_OBSTACLES: tuple[TurnWaitCause, ...] = (
    "server_removed",
    "server_offline",
    "server_outdated",
    "server_held",
    "server_draining",
    "server_not_ready",
    "server_short_of_room",
    "server_full",
)


@dataclass(frozen=True, slots=True)
class WaitServer:
    """What one host says to a waiting turn that it may run."""

    host: str
    #: The name of its machine, if it reported one.
    physical_host: str | None
    sandbox_manager_url: str | None
    removed: bool
    #: Enrolled, and heard from lately.
    heard_from: bool
    draining: bool
    #: Whether it runs a release that may take this turn.
    current: bool
    #: What its lease and the operations on it admit: a turn, and one that needs a new sandbox.
    admits_turns: bool
    admits_new_sandboxes: bool
    #: Nothing else keeps it from claiming turns.
    ready: bool
    has_room: bool
    slots_used: int
    #: ``None`` for a host without a limit.
    slots: int | None


@dataclass(frozen=True, slots=True)
class EarlierTurn:
    """The unfinished turn that its conversation runs first."""

    id: str
    turn_no: int
    state: str


@dataclass(frozen=True, slots=True)
class WaitingTurn:
    """What a claim reads of one turn, its owner, its sandbox and the hosts that could run it."""

    state: str
    user_id: str
    #: Until when no host is offered it; ``None`` when it was never given back, or taken since.
    retry_at: datetime | None
    backing_off: bool
    hand_back_reason: str | None
    #: The host that has the turn, or had it last, and the name of its machine.
    tried_host: str | None
    tried_physical_host: str | None
    earlier: EarlierTurn | None
    #: Whether a claim may still hand it out. A sweep ends one that never will be.
    runnable: bool
    running_turns: int
    turn_limit: int | None
    #: The limit is the account's own, not the deployment's.
    own_limit: bool
    #: It starts a new chat, or its sandbox is only in its checkpoint.
    needs_new_sandbox: bool
    #: ``None`` before its task has a sandbox.
    sandbox_id: str | None
    cold: bool
    archives_on: bool
    #: A restore failed, and the next one is not due.
    restore_waits: bool
    sandbox_busy: bool
    #: The one host that can run it.
    only_host: str | None
    servers: Sequence[WaitServer]
    #: Of a running turn: how far it is.
    waits_for_sign_in: bool
    restoring: bool
    begun: bool


@dataclass(frozen=True, slots=True)
class TurnWait:
    """The one cause a turn waits for, and what it is about."""

    cause: TurnWaitCause
    #: The one host it waits for, or that gave it back.
    host: str | None = None
    physical_host: str | None = None
    #: Its sandbox, when the cause is about that.
    sandbox_id: str | None = None
    #: The slots of that host, or of every host that could run the turn.
    slots_used: int | None = None
    slots: int | None = None
    earlier: EarlierTurn | None = None
    running_turns: int | None = None
    turn_limit: int | None = None
    own_limit: bool | None = None
    retry_at: datetime | None = None
    reason: str | None = None


UNKNOWN_WAIT = TurnWait("unknown")


def _obstacle(server: WaitServer, *, new_sandbox: bool) -> TurnWaitCause | None:
    """The first thing that keeps ``server`` from the turn, or ``None``."""
    admitted = server.admits_new_sandboxes if new_sandbox else server.admits_turns
    in_the_way: dict[TurnWaitCause, bool] = {
        "server_removed": server.removed,
        "server_offline": not server.heard_from,
        "server_outdated": not server.current,
        "server_held": not admitted,
        "server_draining": server.draining,
        "server_not_ready": not server.ready,
        "server_short_of_room": new_sandbox and not server.has_room,
        "server_full": server.slots is not None and server.slots_used >= server.slots,
    }
    return next((cause for cause in _OBSTACLES if in_the_way[cause]), None)


def _of_one_server(turn: WaitingTurn, host: str) -> TurnWait | None:
    server = next((one for one in turn.servers if one.host == host), None)
    if server is None:
        return TurnWait("server_removed", host=host)
    cause = _obstacle(server, new_sandbox=turn.needs_new_sandbox)
    if cause is None:
        return None
    full = cause == "server_full"
    return TurnWait(
        cause,
        host=host,
        physical_host=server.physical_host,
        slots_used=server.slots_used if full else None,
        slots=server.slots if full else None,
    )


def _of_any_server(turn: WaitingTurn) -> TurnWait | None:
    """What keeps every host from the turn: the obstacle of those nearest to taking it."""
    obstacles = [
        (server, _obstacle(server, new_sandbox=turn.needs_new_sandbox)) for server in turn.servers
    ]
    if any(cause is None for _server, cause in obstacles):
        return None
    causes = {cause for _server, cause in obstacles}
    nearest: TurnWaitCause = next(
        (cause for cause in reversed(_OBSTACLES) if cause in causes), "server_removed"
    )
    if nearest == "server_removed":
        # No host is left that is not removed: to an administrator, none is online.
        return TurnWait("server_offline")
    if nearest != "server_full":
        return TurnWait(nearest)
    full = [server for server, cause in obstacles if cause == "server_full"]
    return TurnWait(
        "server_full",
        slots_used=sum(server.slots_used for server in full),
        slots=sum(server.slots or 0 for server in full),
    )


def _handed_back(turn: WaitingTurn) -> TurnWait:
    return TurnWait(
        "handed_back",
        host=turn.tried_host,
        physical_host=turn.tried_physical_host,
        retry_at=turn.retry_at if turn.backing_off else None,
        reason=turn.hand_back_reason,
    )


def _on_its_host(turn: WaitingTurn) -> TurnWait | None:
    """What a running turn does before its agent has the message."""
    if turn.waits_for_sign_in:
        return TurnWait("sign_in")
    if turn.begun:
        return None
    cause: TurnWaitCause = "restoring" if turn.restoring else "starting"
    return TurnWait(
        cause,
        host=turn.tried_host,
        physical_host=turn.tried_physical_host,
        sandbox_id=turn.sandbox_id if turn.restoring else None,
    )


def _of_the_hosts(turn: WaitingTurn) -> TurnWait | None:
    """What keeps the hosts from a turn that nothing else keeps back."""
    if turn.cold:
        if not turn.archives_on:
            return TurnWait("archives_off", sandbox_id=turn.sandbox_id)
        if turn.restore_waits:
            return TurnWait("restore_failed", sandbox_id=turn.sandbox_id)
    busy = TurnWait("sandbox_busy", sandbox_id=turn.sandbox_id) if turn.sandbox_busy else None
    if turn.only_host is None:
        return busy or _of_any_server(turn)
    return _of_one_server(turn, turn.only_host) or busy


def why_turn_waits(turn: WaitingTurn) -> TurnWait | None:
    """The first cause in the order of the claim; ``None`` for a turn that does not wait."""
    if turn.state == RUNNING:
        return _on_its_host(turn)
    if turn.state != QUEUED:
        return None
    if turn.backing_off:
        return _handed_back(turn)
    if turn.earlier is not None:
        return TurnWait("earlier_turn", earlier=turn.earlier)
    if not turn.runnable:
        return UNKNOWN_WAIT
    if turn.turn_limit is not None and turn.running_turns >= turn.turn_limit:
        return TurnWait(
            "account_limit",
            running_turns=turn.running_turns,
            turn_limit=turn.turn_limit,
            own_limit=turn.own_limit,
        )
    kept = _of_the_hosts(turn)
    if kept is None and turn.retry_at is not None:
        # A host may take it again, and none has since it was given back.
        return _handed_back(turn)
    return kept or UNKNOWN_WAIT
