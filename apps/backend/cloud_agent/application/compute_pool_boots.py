"""The auto-scaling pool's servers that did not boot, one after another.

The pool releases a server its provider never shows ready and adds another. If the cause is
the account, the node type or the disk image, the next one fails too, and the pool would rent
one every two hours without end. After ``MAX_BOOT_TIMEOUTS`` in a row it adds no more until
an administrator saves its settings. It still releases idle servers.

The count is kept with the pool's last decision, because the records of a released server are
deleted about an hour later.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute_clock import moment

if TYPE_CHECKING:
    from collections.abc import Mapping

MAX_BOOT_TIMEOUTS = 3
#: The pool's blocker code, and the key of the count in its last decision.
BOOT_TIMEOUTS = "boot_timeouts"


def boot_timeouts(decision: Mapping[str, Any] | None) -> int:
    """How many servers in a row did not boot, as the pool's last decision says."""
    return int(((decision or {}).get(BOOT_TIMEOUTS) or {}).get("count") or 0)


def counted_boots(decision: Mapping[str, Any], members: list[dict[str, Any]]) -> dict[str, Any]:
    """What to keep in the next decision: the count with the acquisitions that ended since.

    A server that became ready sets it back to zero. Empty while there is nothing to count.
    """
    kept = decision.get(BOOT_TIMEOUTS) or {}
    until = moment(kept.get("until"))
    count = int(kept.get("count") or 0)
    ended = [
        (at, member)
        for member in members
        if (at := moment(member.get("latest_acquire_completed_at"))) is not None
        and (until is None or at > until)
    ]
    for at, member in sorted(ended, key=lambda item: item[0]):
        if member.get("latest_acquire_state") == "succeeded":
            count = 0
        elif member.get("latest_acquire_boot_timed_out"):
            count += 1
        until = at
    if until is None or (not kept and not count):
        return {}
    return {BOOT_TIMEOUTS: {"count": count, "until": until.isoformat()}}


def kept_boots(runtime: Mapping[str, Any]) -> dict[str, Any]:
    """The count as the pool's stored decision has it, for a decision that replaces it."""
    decision = runtime.get("last_decision") or {}
    return {BOOT_TIMEOUTS: decision[BOOT_TIMEOUTS]} if BOOT_TIMEOUTS in decision else {}
