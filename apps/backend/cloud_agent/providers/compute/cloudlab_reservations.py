"""Reservation-aware node choice for the CloudLab adapter.

Nodes that CloudLab's hardware page counts as free are often promised to other
projects' reservations. An experiment that needs one is accepted, then fails
about a minute later with no reason the API shows; the Portal's experiment page
says "Resource reservation violation". So before creating an experiment, the
adapter asks the reservation search when one node of each preferred type fits:
it submits a type that fits now, and otherwise names, or reserves, the earliest
slot. This module holds the parts of that which need no HTTP.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from cloud_agent.ports.external.compute_provider import ProviderError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

# The search needs each type's cluster. A type missing from this map (checked
# against CloudLab's hardware pages and its search on 2026-11-28) is submitted
# unchecked, as every type was before.
CLUSTER_URNS = {
    "Utah": "urn:publicid:IDN+utah.cloudlab.us+authority+cm",
    "Wisconsin": "urn:publicid:IDN+wisc.cloudlab.us+authority+cm",
    "Clemson": "urn:publicid:IDN+clemson.cloudlab.us+authority+cm",
    "Emulab": "urn:publicid:IDN+emulab.net+authority+cm",
    "APT": "urn:publicid:IDN+apt.emulab.net+authority+cm",
}
NODE_TYPE_CLUSTERS = {
    **dict.fromkeys(("c6525-25g", "c6525-100g", "c6620", "d6515", "m510", "xl170"), "Utah"),
    **dict.fromkeys(("c220g2", "c220g5", "c240g5", "sm110p", "sm220u"), "Wisconsin"),
    **dict.fromkeys(("c6320", "c6420", "c8220", "r650", "r6525", "r6615"), "Clemson"),
    **dict.fromkeys(("d430", "d710", "d820"), "Emulab"),
    **dict.fromkeys(("c6220", "r320"), "APT"),
}
#: The reservation search plans in whole hours: a slot that starts within the
#: hour counts as free now.
FITS_NOW_WITHIN = timedelta(hours=1)
#: The furthest ahead an acquisition reserves a node and schedules its experiment.
LONGEST_SCHEDULE = timedelta(days=7)
#: Outputs of a submission that reserved a node; they never steer a new one.
SCHEDULE_FIELDS = ("reservation_id", "scheduled_start_at")


def portal_timestamp(value: object) -> datetime | None:
    """A timezone-aware Portal timestamp, or None."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def wire_time(moment: datetime) -> str:
    """The Portal's UTC timestamp form."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def reservation_body(project: str, group: str | None, node_type: str) -> dict[str, Any]:
    """One node of ``node_type`` at its cluster, for the experiment's project."""
    body: dict[str, Any] = {
        "project": project,
        "nodetypes": {
            "nodetypes": [
                {
                    "urn": CLUSTER_URNS[NODE_TYPE_CLUSTERS[node_type]],
                    "nodetype": node_type,
                    "count": 1,
                }
            ]
        },
    }
    if group:
        body["group"] = group
    return body


def reservation_request(
    project: str, group: str | None, node_type: str, start: datetime, hours: int, name: str
) -> dict[str, Any]:
    """Reserve one node from ``start`` for ``hours``, for server ``name``."""
    return {
        **reservation_body(project, group, node_type),
        "reason": f"Cloud Agent server {name}: one {node_type} node for {hours} h",
        "start_at": wire_time(start),
        "expires_at": wire_time(start + timedelta(hours=hours)),
    }


def schedule_window(payload: dict[str, Any], start: datetime, hours: int) -> None:
    """Give an experiment request its reservation's window.

    CloudLab starts the experiment itself when the reservation begins, and
    stops it when the reservation ends: an explicit window, since a duration
    might be counted from now rather than from the start.
    """
    payload.pop("duration", None)
    payload["start_at"] = wire_time(start)
    payload["stop_at"] = wire_time(start + timedelta(hours=hours))


async def plan(
    candidates: list[str], earliest_fit: Callable[[str], Awaitable[datetime | None]]
) -> tuple[list[str], tuple[str, datetime] | None]:
    """Order node types to submit now, or name the earliest slot when none fits.

    A type that fits now goes first and ends the search; the types not checked
    stay behind it, in their order, for a synchronous capacity refusal. Types
    whose fit is unknown (None) keep their place. Only when every type fits
    later is the order empty: the earliest slot is returned.
    """
    now = datetime.now(UTC)
    unknown: list[str] = []
    earliest: tuple[str, datetime] | None = None
    for index, node_type in enumerate(candidates):
        start = await earliest_fit(node_type)
        if start is None:
            unknown.append(node_type)
        elif start - now <= FITS_NOW_WITHIN:
            return [node_type, *unknown, *candidates[index + 1 :]], None
        elif earliest is None or start < earliest[1]:
            earliest = (node_type, start)
    return unknown, earliest


def may_wait(start: datetime, *, allowed: bool) -> bool:
    """Whether an acquisition may reserve this slot and wait for it."""
    return allowed and start - datetime.now(UTC) <= LONGEST_SCHEDULE


def slot_refusal(
    node_type: str, start: datetime, diagnostics: dict[str, str | int | bool]
) -> ProviderError:
    """A retryable refusal that names the earliest slot."""
    return ProviderError(
        "capacity_unavailable",
        "No preferred CloudLab node type is free now: other projects have reserved "
        f"them. The earliest slot is {node_type} from {start:%Y-%m-%d %H:%M} UTC.",
        retryable=True,
        diagnostics={
            **diagnostics,
            "reserved_node_type": node_type,
            "earliest_fit_at": wire_time(start),
        },
    )
