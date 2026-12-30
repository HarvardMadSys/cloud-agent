"""The auto-scaling pool's servers that failed before they were ready, one after another.

The pool releases a server that fails, does not boot or never registers its host keys, and adds
another. If the cause is the account, the node type or the disk image, the next one fails too,
and the pool would rent servers without end. After ``MAX_FAILED_SERVERS`` in a row it adds no
more until an administrator lets it try again or saves its settings. It still releases idle
servers.

A server that fails counts from when its release begins, because its provider may not confirm
the release for hours.

A server that got no node does not count. Usually none was free, and one may be later, so the
pool goes on trying. After any failure it waits for its cooldown, and for ``FAILURE_PAUSE`` when
the cooldown is shorter or off. That pause doubles with each server in a row that the provider
accepted and then failed without a node, up to ``LONGEST_PAUSE``. A refused credential, quota or
profile stops the acquisition instead, and with it the pool.

The count is kept with the pool's last decision, and with it when and why the last server failed,
because the records of a released server are deleted about an hour later.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute.compute_clock import moment

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

MAX_FAILED_SERVERS = 3
#: The least time between a failed acquisition and the next server.
FAILURE_PAUSE = timedelta(seconds=60)
LONGEST_PAUSE = timedelta(hours=1)
#: The pool's blocker code, and the key of what is kept in its last decision.
FAILED_SERVERS = "failed_servers"


def failed_servers(decision: Mapping[str, Any] | None) -> int:
    """How many servers in a row failed, as the pool's last decision says."""
    return int(((decision or {}).get(FAILED_SERVERS) or {}).get("count") or 0)


def last_failure(decision: Mapping[str, Any]) -> datetime | None:
    """When the pool's newest acquisition failed, with or without a node; None if it did not."""
    return moment((decision.get(FAILED_SERVERS) or {}).get("failed_at"))


def failure_pause(decision: Mapping[str, Any]) -> timedelta:
    """The least time to wait after ``last_failure``."""
    unplaced = int((decision.get(FAILED_SERVERS) or {}).get("unplaced") or 0)
    return min(FAILURE_PAUSE * 2 ** min(max(unplaced - 1, 0), 10), LONGEST_PAUSE)


def counted_failures(decision: Mapping[str, Any], members: list[dict[str, Any]]) -> dict[str, Any]:
    """What to keep in the next decision: the count with the acquisitions that ended since.

    A server that became ready sets it back to zero. Empty until an acquisition fails.
    """
    kept = decision.get(FAILED_SERVERS) or {}
    until = moment(kept.get("until"))
    count = int(kept.get("count") or 0)
    unplaced = int(kept.get("unplaced") or 0)
    reason = str(kept.get("reason") or "")
    failed_at = last_failure(decision)
    ended = [
        (at, member)
        for member in members
        if (at := moment(member.get("latest_acquire_completed_at"))) is not None
        and (until is None or at > until)
    ]
    for at, member in sorted(ended, key=lambda item: item[0]):
        if member.get("latest_acquire_state") == "succeeded":
            count, reason = 0, ""
        elif member.get("latest_acquire_server_failed"):
            count += 1
            reason = str(
                member.get("latest_acquire_failure") or member.get("latest_acquire_message") or ""
            )
        failed = member.get("latest_acquire_state") == "failed" or member.get("given_up")
        failed_at = at if failed else None
        unplaced = unplaced + 1 if member.get("latest_acquire_unplaced") else 0
        until = at
    if until is None or (not kept and failed_at is None and not count):
        return {}
    return {
        FAILED_SERVERS: {
            "count": count,
            "unplaced": unplaced,
            "until": until.isoformat(),
            "reason": reason,
            "failed_at": None if failed_at is None else failed_at.isoformat(),
        }
    }


def kept_failures(runtime: Mapping[str, Any]) -> dict[str, Any]:
    """The count as the pool's stored decision has it, for a decision that replaces it."""
    decision = runtime.get("last_decision") or {}
    return {FAILED_SERVERS: decision[FAILED_SERVERS]} if FAILED_SERVERS in decision else {}
