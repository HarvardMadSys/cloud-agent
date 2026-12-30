"""Sandbox incidents: what went wrong in a chat's sandbox, as a host reports it.

A host sends each incident with its heartbeat until the control plane confirms
it. Every row is final: repeats go as one ``<kind>.repeated`` row and those past
an hourly cap as one ``dropped`` row, and ids are deterministic, so a row sent
twice is one row. A row holds no stderr, URL, command line or environment, any
of which may hold a key.
"""

from __future__ import annotations

from typing import Any, Final, Literal, get_args

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    ValidationError,
    field_validator,
)

from cloud_agent_shared.storable_fields import StorableName
from cloud_agent_shared.storable_text import storable_json

#: What was not stored, and why: its size, a disk without room to build it, or any other fault. It is
#: a stop's checkpoint. The first three come only from hosts of earlier releases, which also archived
#: a sandbox before its first prompt and at each stop. Stored records keep these names.
UnarchivedKind = Literal[
    "initial_archive_too_large",
    "archive_too_large",
    "archive_no_space",
    "checkpoint_too_large",
    "checkpoint_no_space",
    "checkpoint_failed",
]
#: ``memory_high`` and ``pids_high`` are the host's own peaks.
INCIDENT_KINDS = frozenset(
    {
        "out_of_memory",
        "container_exited",
        "memory_high",
        "pids_high",
        "browser_crashed",
        "mcp_server_failed",
        *get_args(UnarchivedKind),
    }
)
REPEATED_SUFFIX = ".repeated"
DROPPED_KIND = "dropped"
#: Kinds that concern one chat rather than the whole sandbox.
MEMBER_KINDS = frozenset({"mcp_server_failed"})
#: Kinds the chat shows a line for, in the turn they broke.
KINDS_SHOWN_TO_USER = frozenset({"out_of_memory", "container_exited", "mcp_server_failed"})
#: Kinds after which a stopped sandbox has no copy of its last run, which the chat shows in its next
#: turn. A full disk only delayed the archive of a stop, so that kind is not among them.
KINDS_SHOWN_IN_NEXT_TURN = frozenset(
    {"archive_too_large", "checkpoint_too_large", "checkpoint_no_space", "checkpoint_failed"}
)
#: Kinds that are over once the sandbox has a later checkpoint.
KINDS_ENDED_BY_CHECKPOINT: frozenset[str] = frozenset(get_args(UnarchivedKind))
#: Not an incident, and no host reports it: the owner put the files back. The control plane records
#: it among them, so that every agent of the sandbox is told at its next turn.
FILES_RESTORED_KIND = "files_restored"
#: Kinds the agent is told about at its next turn.
KINDS_TOLD_TO_AGENT = frozenset(
    {
        "out_of_memory",
        "container_exited",
        "browser_crashed",
        "mcp_server_failed",
        FILES_RESTORED_KIND,
    }
)
MCP_PHASES = frozenset({"start", "crashed"})
MAX_INCIDENTS_PER_BEAT = 256
#: The last second of the year 9999, past which no timestamp is stored.
_LAST_TIMESTAMP: Final = 253_402_300_799
#: A heartbeat answer's word that the incidents are stored.
INCIDENTS_ACCEPTED: Literal["accepted"] = "accepted"

_DETAIL_KEYS = frozenset(
    {
        "exit_code",
        "signal",
        "oom_killed",
        "limit",
        "peak",
        "alias",
        "phase",
        "window_end",
    }
)


def base_kind(kind: str) -> str:
    """The observed kind a row is about, without its ``.repeated`` suffix."""
    return kind.removesuffix(REPEATED_SUFFIX)


def known_kind(kind: str) -> bool:
    """Whether ``kind`` is one a host may report: observed, repeated, or dropped."""
    return kind == DROPPED_KIND or base_kind(kind) in INCIDENT_KINDS


class SandboxIncident(BaseModel):
    """One final incident row, as a host sends it."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    incident_id: str = Field(min_length=1, max_length=200, pattern=r"^[!-~]+$")
    kind: str = Field(min_length=1, max_length=64)
    scope: Literal["sandbox", "member"]
    #: The chat a member-scoped incident concerns, resolved when it was seen.
    thread_id: StorableName | None = Field(None, min_length=1, max_length=128)
    observed_at: StrictFloat = Field(ge=0, le=_LAST_TIMESTAMP)
    count: StrictInt = Field(1, ge=1, le=1_000_000)
    details: dict[str, StrictInt | StrictFloat | str | bool | None] = Field(
        default_factory=dict, max_length=len(_DETAIL_KEYS)
    )

    @field_validator("details")
    @classmethod
    def _storable(cls, value: dict[str, Any]) -> dict[str, Any]:
        """The sandbox chose these strings, and one that cannot be stored would hold the row back."""
        return storable_json(value)

    def is_valid(self) -> bool:
        """Whether this row is one the control plane stores."""
        if not known_kind(self.kind) or set(self.details) - _DETAIL_KEYS:
            return False
        if self.scope == "member" and self.thread_id is None:
            return False
        if any(isinstance(value, str) and len(value) > 64 for value in self.details.values()):
            return False
        phase = self.details.get("phase")
        return phase is None or phase in MCP_PHASES

    def wire(self) -> dict[str, Any]:
        """The row as JSON."""
        return self.model_dump(mode="json")


def parse_incidents(raw: object) -> list[SandboxIncident]:
    """The valid rows of a beat's ``incidents``; anything else is dropped, never refused."""
    if not isinstance(raw, list):
        return []
    parsed: list[SandboxIncident] = []
    for item in raw[:MAX_INCIDENTS_PER_BEAT]:
        try:
            incident = SandboxIncident.model_validate(item)
        except ValidationError:
            continue
        if incident.is_valid():
            parsed.append(incident)
    return parsed
