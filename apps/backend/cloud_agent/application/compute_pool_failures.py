"""The auto-scaling pool's servers that failed before they were ready, one after another.

The pool releases a server that fails, does not boot or never registers its host keys, and adds
another. If the cause is the account, the node type or the disk image, the next one fails too,
and the pool would rent servers without end. After ``MAX_FAILED_SERVERS`` in a row it adds no
more until an administrator saves its settings. It still releases idle servers.

A server that got no node does not count. Usually none was free, and one may be later, so the
pool goes on trying, once per cooldown.

The count is kept with the pool's last decision, and with it why the last server failed, because
the records of a released server are deleted about an hour later.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute_clock import moment

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

MAX_FAILED_SERVERS = 3
#: The pool's blocker code, and the key of the count in its last decision.
FAILED_SERVERS = "failed_servers"


def failed_servers(decision: Mapping[str, Any] | None) -> int:
    """How many servers in a row failed, as the pool's last decision says."""
    return int(((decision or {}).get(FAILED_SERVERS) or {}).get("count") or 0)


def _ended(members: list[dict[str, Any]]) -> list[tuple[datetime, dict[str, Any]]]:
    """The members whose acquisition ended, with when it did, the oldest first."""
    ended = [
        (at, member)
        for member in members
        if (at := moment(member.get("latest_acquire_completed_at"))) is not None
    ]
    return sorted(ended, key=lambda item: item[0])


def counted_failures(decision: Mapping[str, Any], members: list[dict[str, Any]]) -> dict[str, Any]:
    """What to keep in the next decision: the count with the acquisitions that ended since.

    A server that became ready sets it back to zero. Empty while there is nothing to count.
    """
    kept = decision.get(FAILED_SERVERS) or {}
    until = moment(kept.get("until"))
    count = int(kept.get("count") or 0)
    reason = str(kept.get("reason") or "")
    for at, member in _ended(members):
        if until is not None and at <= until:
            continue
        if member.get("latest_acquire_state") == "succeeded":
            count, reason = 0, ""
        elif member.get("latest_acquire_server_failed"):
            count, reason = count + 1, str(member.get("latest_acquire_message") or "")
        until = at
    if until is None or (not kept and not count):
        return {}
    return {FAILED_SERVERS: {"count": count, "until": until.isoformat(), "reason": reason}}


def kept_failures(runtime: Mapping[str, Any]) -> dict[str, Any]:
    """The count as the pool's stored decision has it, for a decision that replaces it."""
    decision = runtime.get("last_decision") or {}
    return {FAILED_SERVERS: decision[FAILED_SERVERS]} if FAILED_SERVERS in decision else {}


def last_acquisition_failed(members: list[dict[str, Any]]) -> bool:
    """Whether the pool's newest ended acquisition gave it no server, for whatever reason."""
    ended = _ended(members)
    return bool(ended) and ended[-1][1].get("latest_acquire_state") == "failed"
