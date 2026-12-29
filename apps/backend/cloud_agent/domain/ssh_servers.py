"""SSH server values the API, the application layer and the store share."""

from __future__ import annotations

import re
from typing import Literal

from cloud_agent.domain.errors import Refused

#: An owner's note to the agent.
MAX_DESCRIPTION_CHARS = 200
MAX_ADDRESS_CHARS = 253
#: Checks one owner may run per hour, across replicas. A check dials an address nobody has shown is
#: theirs, so this bounds its use for probing.
CHECKS_PER_HOUR = 20
#: Event kinds that count as a check.
CHECK_EVENTS = ("scanned", "verified", "check_failed")
#: Why a check failed, as the owner is told it. Never the remote's own output.
CheckError = Literal[
    "not_public",
    "ipv6_only",
    "unresolvable",
    "refused",
    "timeout",
    "no_host_key",
    "host_key_changed",
    "auth_failed",
    "failed",
]
_HOST_NAME = re.compile(
    r"(?=.{1,253}\Z)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
)
#: A last label that makes a name no host name: every name ``inet_aton`` reads as an IPv4 address
#: (``127.1``, ``0177.0.0.1``, ``0x7f.1``) ends in one, and no top-level domain does.
_NUMBER = re.compile(r"[0-9]+|0x[0-9a-f]+")


def require_host_name(name: str) -> str:
    """Return ``name`` (lowercase, no trailing dot) if a check may resolve it, or refuse it.

    Saving an address and checking a server apply this one rule: a resolver reads ``8.8`` as
    8.0.0.8, an address the owner never wrote.
    """
    if not _HOST_NAME.fullmatch(name):
        raise ValueError("Enter a host name or an IPv4 address")
    if _NUMBER.fullmatch(name.rpartition(".")[2]):
        raise ValueError(
            "Write an IPv4 address as four decimal numbers from 0 to 255 with no "
            "leading zeros; a host name cannot end in a number"
        )
    return name


class SshServerConflict(Refused):
    """Another of the owner's servers already has this name."""

    def __init__(self, name: str) -> None:
        super().__init__(
            "conflict", "ssh_server_name_taken", f"You already have a server named {name}."
        )


class SshServerUnavailable(Refused):
    """A chat asked for servers that are not the owner's ready servers."""

    def __init__(self, server_ids: list[str]) -> None:
        super().__init__(
            "invalid",
            "ssh_server_unavailable",
            "Only servers that passed their check can be selected.",
        )
        self.server_ids = server_ids
