"""Which members of the autoscaled pool are ready, which are given time, and which stopped counting.

Kept with each member's slot status in the autoscaling runtime, so that it outlives a
restart of the control plane.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute_clock import moment
from cloud_agent.schemas.capacity_protocol import FRESH_AFTER_SECONDS

if TYPE_CHECKING:
    from collections.abc import Mapping

#: Its Host reports and its slot limit is confirmed.
READY = "ready"
#: New, restarting or being updated: the pool waits for it before it grows under load.
SETTLING = "settling"
#: Its Host reports, but no slot limit was confirmed within ``MEMBER_GRACE``.
UNSIZED = "unsized"
#: Its Host has not reported for ``MEMBER_GRACE``: the pool no longer counts it.
SILENT = "silent"

#: Longer than a Host takes to restart, which includes rebooting a bare-metal machine and
#: archiving its sandboxes. A release update has no such limit, so a member is also given time
#: for as long as one runs.
MEMBER_GRACE = timedelta(minutes=15)
#: Above the longest scheduling interval (300 seconds). After a longer gap between two passes the
#: control plane itself was away, which says nothing about the Hosts, so their clocks start again.
_WATCH_GAP = timedelta(minutes=10)


def _since(earlier: object, holds: bool, now: datetime) -> str | None:
    """When a condition that ``holds`` now began, as the runtime stores it."""
    if not holds:
        return None
    return str(earlier) if earlier else now.isoformat()


def _overdue(since: str | None, now: datetime) -> bool:
    began = moment(since)
    return began is not None and now - began >= MEMBER_GRACE


def record_readiness(
    slot_status: list[dict[str, Any]],
    *,
    members: list[dict[str, Any]],
    hosts: list[dict[str, Any]],
    runtime: Mapping[str, Any],
    now: datetime,
    sizing: bool,
) -> None:
    """Add to each member's slot status its readiness and since when it has not been ready.

    ``runtime`` is the one the previous pass left. ``sizing`` says whether this pass confirms slot
    limits: without it a blocker says nothing about the member.
    """
    last_pass = moment(runtime.get("observed_at"))
    watched = last_pass is not None and now - last_pass <= _WATCH_GAP
    previous = {str(item.get("allocation_id")): item for item in (runtime.get("slot_status") or [])}
    by_allocation = {str(member["allocation_id"]): member for member in members}
    beats = {
        str(host["allocation_id"]): moment(host.get("last_heartbeat_at"))
        for host in hosts
        if host.get("allocation_id") is not None
    }
    for item in slot_status:
        member = by_allocation[item["allocation_id"]]
        earlier = previous.get(item["allocation_id"], {}) if watched else {}
        beat = beats.get(item["allocation_id"])
        # A server still being acquired has no Host to hear from yet.
        silent = member.get("latest_acquire_state") == "succeeded" and (
            beat is None or (now - beat).total_seconds() > FRESH_AFTER_SECONDS
        )
        unready = silent or (sizing and item["blocker_code"] is not None)
        silent_since = _since(earlier.get("silent_since"), silent, now)
        unready_since = _since(earlier.get("unready_since"), unready, now)
        if not unready:
            # The queue was read before this pass opened the member's claims, so its free slots
            # show only in the next one.
            readiness = SETTLING if sizing and earlier.get("unready_since") else READY
        elif member.get("updating") or not _overdue(unready_since, now):
            readiness = SETTLING
        elif _overdue(silent_since, now):
            readiness = SILENT
        else:
            readiness = SETTLING if silent else UNSIZED
        item.update(readiness=readiness, silent_since=silent_since, unready_since=unready_since)
