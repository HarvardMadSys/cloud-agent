"""What the control plane itself says of a turn, beside what the turn's host tells."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True, slots=True, kw_only=True)
class Notice:
    """One thing it says, of this moment. It is stored as an event span of the attempt."""

    name: str
    data: Mapping[str, Any] = field(default_factory=dict)
    #: ``open``: it goes on until a later notice ends it.
    state: Literal["open", "done", "failed"] = "done"
    #: The name of the open notice it ends, in whose place it stands. If none is open it stands for
    #: itself.
    ends: str | None = None


#: The workspace is made ready while nobody may write to it from a terminal.
WORKSPACE_PREPARING: Final = Notice(name="workspace_preparing", state="open")
WORKSPACE_READY: Final = Notice(name="workspace_ready", ends=WORKSPACE_PREPARING.name)


def attempt_aborted(reason: str) -> Notice:
    """The attempt was given back before its agent started."""
    return Notice(name="attempt_aborted", data={"reason": reason})


def attempt_superseded(attempt_no: int) -> Notice:
    """The attempt's host was not heard from any more, so another may take the turn."""
    data = {"attempt_no": attempt_no, "reason": "lease_expired"}
    return Notice(name="attempt_superseded", data=data)


def sandbox_incident(kind: str, **what: Any) -> Notice:
    """Something went wrong in the turn's sandbox."""
    return Notice(name="sandbox_incident", data={"incident": kind, **what})


def records_lost(**what: Any) -> Notice:
    """The log lacks something that the host sent, or that it gave up sending."""
    return Notice(name="records_lost", data=what, state="failed")
