"""Which listed CloudLab experiments an unanswered create may have made.

Split from :mod:`cloud_agent.providers.compute.cloudlab`. CloudLab refuses a
second experiment with a name the project already uses, so an experiment that
carries an acquisition's allocation-derived name, its profile and its server's
key, created after the acquisition began, is that acquisition's create.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

#: How long an unanswered create may still land. CloudLab has answered a
#: create only after its 60-second read limit; none has been seen to appear
#: later than a few minutes.
UNANSWERED_CREATE_GRACE = timedelta(minutes=15)
#: CloudLab stamps creation itself; allow for its clock running behind.
_CREATE_CLOCK_SKEW = timedelta(minutes=5)


def created_by_this_acquisition(
    listed: list[Any],
    *,
    names: set[str],
    project: str,
    profile: tuple[str | None, str | None],
    key: str | None,
    requested_at: datetime,
) -> list[dict[str, Any]]:
    """The listed experiments that match the acquisition on every field CloudLab shows."""
    earliest = requested_at - _CREATE_CLOCK_SKEW
    profile_name, profile_project = profile
    return [
        item
        for item in listed
        if isinstance(item, dict)
        and item.get("name") in names
        and item.get("project") in {None, project}
        and item.get("profile_name") in {None, profile_name}
        and item.get("profile_project") in {None, profile_project}
        and (key is None or not item.get("sshpubkey") or _same_key(item["sshpubkey"], key))
        and _created_since(item.get("created_at"), earliest)
    ]


def _same_key(listed: Any, key: str) -> bool:
    """Whether a listed experiment's public key is this one, comment aside."""
    if not isinstance(listed, str):
        return False
    return listed.split()[:2] == key.split()[:2]


def _created_since(value: Any, earliest: datetime) -> bool:
    """Whether CloudLab's creation time is known and not before ``earliest``."""
    if not isinstance(value, str):
        return False
    try:
        created = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    return created >= earliest
