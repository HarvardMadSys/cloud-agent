"""The placeholder a sandbox holds for one relay, in place of the credential the relay uses.

Each relay has a kind of its own, with its own prefix and signature, and takes no other. A
placeholder only names a residency, for as long as that sandbox lives. Whether it is good for a
request now is what ``relays.live_turn`` finds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Callable


class Residency(NamedTuple):
    """One sandbox of one chat, which another one replaces under the next generation."""

    thread_id: str
    residency_generation: int


class NotAPlaceholder(Exception):
    """A request came with another credential than this relay's placeholder, or with none."""


@dataclass(frozen=True)
class Placeholder:
    """The kind of placeholder that one relay takes."""

    #: Whether a credential says that it is one, by its prefix.
    names: Callable[[str], bool]
    #: The claims of one whose signature holds.
    parse: Callable[[str], dict[str, Any]]

    def residency(self, presented: str | None) -> Residency:
        """The residency that ``presented`` names.

        Raises :class:`NotAPlaceholder`, or what ``tokens`` raises: ``InvalidAgentToken`` for one
        this deployment did not sign, and ``SigningKeyMissing`` while it cannot tell.
        """
        if presented is None or not self.names(presented):
            raise NotAPlaceholder
        return Residency(**self.parse(presented))
