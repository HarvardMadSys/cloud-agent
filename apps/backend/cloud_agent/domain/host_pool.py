"""The host pool's vocabulary: statuses, transitions, and enrollment secrets."""

from __future__ import annotations

import hashlib
import secrets
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: Registered, credential issued, no heartbeat yet. Cannot claim.
HOST_ENROLLING = "enrolling"
#: Heartbeating and taking work.
HOST_ONLINE = "online"
#: Finishing what it has; no new claims.
HOST_DRAINING = "draining"
#: Credential revoked. A sink: only re-enrollment brings it back.
HOST_DISABLED = "disabled"
#: Missed its heartbeats. Comes back on its own if the machine returns.
HOST_OFFLINE = "offline"

HOST_STATUSES: tuple[str, ...] = (
    HOST_ENROLLING,
    HOST_ONLINE,
    HOST_DRAINING,
    HOST_DISABLED,
    HOST_OFFLINE,
)

#: The only status in which a host may take a new claim.
CLAIMABLE_STATUSES: tuple[str, ...] = (HOST_ONLINE,)

#: Which statuses each may move to, the no-op self-edge included.
_TRANSITIONS: dict[str, frozenset[str]] = {
    HOST_ENROLLING: frozenset({HOST_ENROLLING, HOST_ONLINE, HOST_OFFLINE, HOST_DISABLED}),
    HOST_ONLINE: frozenset({HOST_ONLINE, HOST_DRAINING, HOST_OFFLINE, HOST_DISABLED}),
    HOST_DRAINING: frozenset({HOST_DRAINING, HOST_ONLINE, HOST_OFFLINE, HOST_DISABLED}),
    HOST_OFFLINE: frozenset({HOST_OFFLINE, HOST_ONLINE, HOST_DRAINING, HOST_DISABLED}),
    HOST_DISABLED: frozenset({HOST_DISABLED}),
}

#: Why a removal ends a Host's work at once, which the store checks as it removes it: the Host has
#: been silent (``gone``), its removal is under way (``now``) or a deployment holds it.
ForceReason = Literal["gone", "now", "deployment"]

#: How often an enrolled host is expected to report in.
HEARTBEAT_INTERVAL_S = 30.0
#: Three, because one missed beat is a network hiccup, and an offline host stops claiming.
MISSED_HEARTBEATS_BEFORE_OFFLINE = 3
#: Silence after which a Host counts as gone: another Host may take its covered stopped groups, and
#: an administrator may delete a ``cold`` group that still names it.
SILENT_HOST_HANDOVER_SECONDS = 1800
#: Long enough to paste into a machine being set up, short enough that a leftover is worthless.
ENROLL_TOKEN_TTL_S = 900.0


def transition_allowed(current: str, target: str) -> bool:
    """Whether a host in ``current`` may move to ``target``; an unknown ``current`` may not."""
    return target in _TRANSITIONS.get(current, frozenset())


def new_enroll_token() -> str:
    """Mint a one-time enrollment secret, safe to paste into an env file or a shell."""
    return secrets.token_urlsafe(32)


def hash_secret(value: str) -> str:
    """Hash a credential for storage; a fast hash, because these are 256-bit random tokens."""
    return hashlib.sha256(value.encode()).hexdigest()


def room_for_a_turn(host: Mapping[str, Any]) -> float:
    """How many CPUs each turn of ``host`` would have if it ran one more.

    So a large host is preferred to a small one, and as it fills the others get their share.
    One that has not reported its CPUs counts as having one.
    """
    return (host.get("cpu_logical_count") or 1) / ((host.get("slots_used") or 0) + 1)


def normalize_capabilities(values: Iterable[str] | None) -> list[str]:
    """Return capabilities as a sorted, de-duplicated list of non-empty strings."""
    if not values:
        return []
    return sorted({str(value).strip() for value in values if str(value).strip()})
