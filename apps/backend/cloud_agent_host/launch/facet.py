"""The contract every launch facet keeps, and what its trusted step is handed."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Protocol, Self

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands


#: The metadata of a facet field holding a credential the launch brings into the
#: sandbox; ``tests/unit/test_launch_secret_masking.py`` proves ``secrets()`` names it.
SECRET: Mapping[str, bool] = MappingProxyType({"secret": True})


@dataclass(frozen=True)
class PrepareContext:
    """Where a facet's trusted step runs: one member slot of one sandbox."""

    commands: SandboxCommands
    spec: ChatSandboxSpec
    slot_id: int


class LaunchFacet(Protocol):
    """Everything one platform capability adds to one member's CLI launch; defaults to nothing."""

    def fingerprint(self) -> Mapping[str, object]:
        """The process-fixed values, by the name a refused reuse reports.

        Only the names are recorded, so the values may be credentials.
        """
        return {}

    def differs_from(self, held: Self) -> tuple[str, ...]:
        """The names keeping this offered launch from borrowing ``held``'s process."""
        mine, theirs = self.fingerprint(), held.fingerprint()
        return tuple(name for name, value in mine.items() if theirs.get(name) != value)

    def prepare(self, context: PrepareContext) -> None:
        """What the trusted host does in the container before the CLI starts."""
        return

    def env(self) -> dict[str, str]:
        """The variables this capability gives the member's CLI."""
        return {}

    def secrets(self) -> dict[str, str]:
        """The values, by name, this capability brings into the sandbox and output must not show."""
        return {}
