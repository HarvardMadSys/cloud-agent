"""The values an Admin profiling command produces."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

#: Why a Start or a Stop was refused.
CONTROL_REFUSED_NOT_ADMIN_MODE = "not_admin_mode"
CONTROL_REFUSED_STALE_REVISION = "stale_revision"
CONTROL_REFUSED_ALREADY_ACTIVE = "already_active"
CONTROL_REFUSED_UNKNOWN_RUN = "unknown_run"
CONTROL_REFUSED_ALREADY_FINISHED = "run_already_finished"
CONTROL_REFUSED_CONFLICTING_REQUEST = "request_id_conflict"
CONTROL_REFUSED_INVALID = "invalid_request"

#: ``replayed``: the same request id had already changed the control row.
CONTROL_OUTCOME_APPLIED = "applied"
CONTROL_OUTCOME_REPLAYED = "replayed"
CONTROL_OUTCOME_REFUSED = "refused"

#: Lifecycle values, in the order an experiment moves through them.
LIFECYCLE_PENDING = "pending"
LIFECYCLE_ACTIVE = "active"
LIFECYCLE_STOPPED = "stopped"
LIFECYCLE_EXPIRED = "expired"
LIFECYCLE_FAILED = "failed"

#: Nothing more will be collected, and a new experiment may start.
TERMINAL_LIFECYCLES = frozenset({LIFECYCLE_STOPPED, LIFECYCLE_EXPIRED, LIFECYCLE_FAILED})


@dataclass(frozen=True)
class ControlCommandResult:
    """The answer a Start or a Stop produces: ``kind`` is a ``CONTROL_OUTCOME_*``.

    A refusal still carries the current revision, which the caller needs before trying again.
    """

    kind: str
    revision: int
    run_id: str | None = None
    reason: str = ""
    detail: str = ""
    #: The run's absolute expiry, for a Start that created one.
    expires_at: datetime | None = None
    #: The control row after this call, applied or refused.
    state: Mapping[str, Any] = field(default_factory=dict)

    @property
    def applied(self) -> bool:
        """Return whether this call is the one that changed the control row."""
        return self.kind == CONTROL_OUTCOME_APPLIED

    @property
    def accepted(self) -> bool:
        """Return whether the request was accepted, first time or replayed."""
        return self.kind in {CONTROL_OUTCOME_APPLIED, CONTROL_OUTCOME_REPLAYED}
