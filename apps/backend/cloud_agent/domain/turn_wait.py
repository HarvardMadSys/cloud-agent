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

Of a turn that several hosts could run, "every" is said only when the same thing is in the way of
all of them. Otherwise the host nearest to taking it is named, with what keeps it.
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
    # Of hosts: ``TurnWaitScope`` says of which.
    "server_removed",
    "server_without_isolation",
    "server_offline",
    "server_outdated",
    "server_held",
    # Its cloud provider says so, or was not read lately.
    "server_provider_not_ready",
    "server_provider_not_read",
    "server_draining",
    "server_not_ready",
    "server_short_of_room",
    "server_full",
    # Its sandbox was moved away from the host, which cannot take it back, and no other could.
    "sandbox_left_server",
    # Its sandbox is being stopped, deleted, copied or restored for another chat.
    "sandbox_busy",
    "archives_off",
    # The next restore is not due; of one host, that another gets the next try.
    "restore_failed",
    # A host has the turn, and its agent does not have the message yet.
    "sign_in",
    "restoring",
    "starting",
    "unknown",
]

#: Of which hosts a cause is said: the one that can run the turn, every one that could, or, where
#: they differ, the one nearest to taking it.
TurnWaitScope = Literal["only", "every", "nearest"]

#: What can keep a host from a turn, from the farthest from taking it to the nearest.
_OBSTACLES: tuple[TurnWaitCause, ...] = (
    "server_removed",
    "server_without_isolation",
    "sandbox_left_server",
    "server_offline",
    "server_outdated",
    "server_held",
    "server_provider_not_ready",
    "server_provider_not_read",
    "server_draining",
    "server_not_ready",
    "restore_failed",
    "server_short_of_room",
    "server_full",
)

#: A host with one of these could not run the turn, whatever else changes.
_COULD_NOT: frozenset[TurnWaitCause] = frozenset(
    {"server_removed", "server_without_isolation", "sandbox_left_server"}
)


@dataclass(frozen=True, slots=True)
class WaitServer:
    """What one host says to a waiting turn."""

    host: str
    #: The name of its machine, if it reported one.
    physical_host: str | None
    sandbox_manager_url: str | None
    removed: bool
    #: Whether it isolates a sandbox as the turn asks.
    isolates: bool
    #: The turn's sandbox was moved away from it. It may still have the container, so it does not
    #: restore the sandbox, and only another host can.
    left_behind: bool
    #: Whether the turn needs a new sandbox there, for a new chat or for a restore.
    needs_new_sandbox: bool
    #: The last restore of the turn's sandbox failed there, and another host gets the next try.
    leaves_restore: bool
    #: Enrolled, and heard from lately.
    heard_from: bool
    draining: bool
    #: Whether it runs a release that may take this turn.
    current: bool
    #: What its lease and the operations on it admit: a turn, and one that needs a new sandbox.
    admits_turns: bool
    admits_new_sandboxes: bool
    #: What its cloud provider said last that keeps this turn from it: that it is not ready, or not
    #: lately enough.
    provider_refuses: Literal["not_ready", "not_read"] | None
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
    #: ``None`` before its task has a sandbox.
    sandbox_id: str | None
    cold: bool
    archives_on: bool
    #: A restore failed, and the next one is not due on any host.
    restore_waits: bool
    sandbox_busy: bool
    #: The one host that can run it; ``None`` too once its sandbox may move to another.
    only_host: str | None
    servers: Sequence[WaitServer]
    #: Of a running turn: how far it is.
    waits_for_sign_in: bool
    restoring: bool
    begun: bool
    #: Its owner, or the platform, stops it.
    stopping: bool


@dataclass(frozen=True, slots=True)
class TurnWait:
    """The one cause a turn waits for, and what it is about."""

    cause: TurnWaitCause
    #: With a cause that is said of hosts.
    said_of: TurnWaitScope | None = None
    #: The one host the cause is about. Without one it is about every host that could run the turn.
    host: str | None = None
    physical_host: str | None = None
    #: Its sandbox, when the cause is about that.
    sandbox_id: str | None = None
    #: The slots of that host, or of all those hosts together.
    slots_used: int | None = None
    slots: int | None = None
    earlier: EarlierTurn | None = None
    running_turns: int | None = None
    turn_limit: int | None = None
    own_limit: bool | None = None
    retry_at: datetime | None = None
    reason: str | None = None


UNKNOWN_WAIT = TurnWait("unknown")


def _obstacle(server: WaitServer) -> TurnWaitCause | None:
    """The first thing that keeps ``server`` from the turn, or ``None``."""
    new_sandbox = server.needs_new_sandbox
    admitted = server.admits_new_sandboxes if new_sandbox else server.admits_turns
    provider = server.provider_refuses
    in_the_way: dict[TurnWaitCause, bool] = {
        "server_removed": server.removed,
        "server_without_isolation": not server.isolates,
        "sandbox_left_server": server.left_behind,
        "server_offline": not server.heard_from,
        "server_outdated": not server.current,
        "server_held": not admitted and provider is None,
        "server_provider_not_ready": provider == "not_ready",
        "server_provider_not_read": provider == "not_read",
        "server_draining": server.draining,
        "server_not_ready": not server.ready,
        "restore_failed": server.leaves_restore,
        "server_short_of_room": new_sandbox and not server.has_room,
        "server_full": server.slots is not None and server.slots_used >= server.slots,
    }
    return next((cause for cause in _OBSTACLES if in_the_way[cause]), None)


def _of_server(
    turn: WaitingTurn, server: WaitServer, cause: TurnWaitCause, said_of: TurnWaitScope
) -> TurnWait:
    full = cause == "server_full"
    return TurnWait(
        cause,
        said_of=said_of,
        host=server.host,
        physical_host=server.physical_host,
        sandbox_id=turn.sandbox_id if cause == "restore_failed" else None,
        slots_used=server.slots_used if full else None,
        slots=server.slots if full else None,
    )


def _of_one_server(turn: WaitingTurn, host: str) -> TurnWait | None:
    server = next((one for one in turn.servers if one.host == host), None)
    if server is None:
        return TurnWait("server_removed", said_of="only", host=host)
    cause = _obstacle(server)
    return None if cause is None else _of_server(turn, server, cause, "only")


def _of_none(turn: WaitingTurn, kept: Sequence[tuple[WaitServer, TurnWaitCause]]) -> TurnWait:
    """Why there is no host that could run the turn."""
    left = next((server for server, cause in kept if cause == "sandbox_left_server"), None)
    if left is not None:
        return TurnWait(
            "sandbox_left_server",
            host=left.host,
            physical_host=left.physical_host,
            sandbox_id=turn.sandbox_id,
        )
    if any(cause == "server_without_isolation" for _server, cause in kept):
        return TurnWait("server_without_isolation", said_of="every")
    # To an administrator, a removed host is no host.
    return TurnWait("server_offline", said_of="every")


def _of_any_server(turn: WaitingTurn) -> TurnWait | None:
    """What keeps every host from the turn, or ``None`` when one may take it."""
    kept: list[tuple[WaitServer, TurnWaitCause]] = []
    for server in turn.servers:
        cause = _obstacle(server)
        if cause is None:
            return None
        kept.append((server, cause))
    could = [(server, cause) for server, cause in kept if cause not in _COULD_NOT]
    if not could:
        return _of_none(turn, kept)
    nearest = max((cause for _server, cause in could), key=_OBSTACLES.index)
    servers = [server for server, cause in could if cause == nearest]
    if len(servers) < len(could):
        return _of_server(turn, servers[0], nearest, "nearest")
    full = nearest == "server_full"
    return TurnWait(
        nearest,
        said_of="every",
        sandbox_id=turn.sandbox_id if nearest == "restore_failed" else None,
        slots_used=sum(server.slots_used for server in servers) if full else None,
        slots=sum(server.slots or 0 for server in servers) if full else None,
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
    if turn.stopping:
        return None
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
