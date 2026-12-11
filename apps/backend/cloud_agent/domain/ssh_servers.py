"""SSH server values the API, the application layer and the store share."""

from __future__ import annotations

import re
from typing import Literal

#: Characters an owner's note to the agent may hold.
MAX_DESCRIPTION_CHARS = 200
#: Characters of a domain name or IPv4 address as typed.
MAX_ADDRESS_CHARS = 253
#: Checks one owner may run per hour, across every control-plane replica.
#: A check is the platform dialling an address the owner typed before anyone
#: has shown it is theirs, so this bounds how far it can be used to probe
#: other people's ports.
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
#: A host name as DNS writes one: labels of letters, digits and inner hyphens.
_HOST_NAME = re.compile(
    r"(?=.{1,253}\Z)[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*"
)
#: A last label that makes a name no host name: all digits, or ``0x`` and at
#: least one hex digit. Every name ``inet_aton`` reads as an IPv4 address
#: (``127.1``, ``0177.0.0.1``, ``0x7f.1``) ends in one, and so do some it
#: refuses (``127.08``, ``example.127``, a number too large for its place):
#: those are refused too, since no top-level domain is a number. A bare
#: ``0x`` is not one: glibc's ``inet_aton`` refuses it, so ``127.0x`` is a
#: name to resolve.
_NUMBER = re.compile(r"[0-9]+|0x[0-9a-f]+")


def require_host_name(name: str) -> str:
    """Return ``name`` if a check may resolve it as a host name, or refuse it.

    ``name`` comes lowercased and without its trailing dot. Saving an address
    and checking a server apply this one rule, so a check never resolves a
    name a save would refuse: one saved before the rule, such as ``8.8``,
    which a resolver reads as 8.0.0.8, would otherwise be pinned to an
    address its owner never wrote as one.
    """
    if not _HOST_NAME.fullmatch(name):
        raise ValueError("Enter a host name or an IPv4 address")
    if _NUMBER.fullmatch(name.rpartition(".")[2]):
        # No example address: the documentation ranges are ones this field refuses.
        raise ValueError(
            "Write an IPv4 address as four decimal numbers from 0 to 255 with no "
            "leading zeros; a host name cannot end in a number"
        )
    return name


class SshServerConflict(Exception):
    """Another of the owner's servers already has this name."""


class SshServerUnavailable(Exception):
    """A chat asked for servers that are not the owner's ready servers."""

    def __init__(self, server_ids: list[str]) -> None:
        """Name the servers that were refused."""
        super().__init__(", ".join(server_ids))
        self.server_ids = server_ids


__all__ = [
    "CHECKS_PER_HOUR",
    "CHECK_EVENTS",
    "MAX_ADDRESS_CHARS",
    "MAX_DESCRIPTION_CHARS",
    "CheckError",
    "SshServerConflict",
    "SshServerUnavailable",
    "require_host_name",
]
