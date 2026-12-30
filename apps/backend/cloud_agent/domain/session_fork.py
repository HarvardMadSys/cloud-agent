"""Rules and vocabulary of a Fork: a native session continued in a new chat."""

from __future__ import annotations

from typing import Literal

#: Why the store refused to start a Fork. ``prepare_session_fork`` raises
#: :class:`ForkRefused` with one of these; the caller words it for the owner.
ForkRefusalCode = Literal[
    "anchor_not_settled",
    "fork_given_up",
    "fork_in_progress",
    "host_removed",
    "idempotency_conflict",
    "native_context_unavailable",
    "native_fork_unavailable",
    "no_sandbox_group",
    "resident_capacity_exhausted",
    "resource_admission_blocked",
    "runtime_mismatch",
    "sandbox_not_ready",
    "session_archived",
    "source_busy",
    "workspace_busy",
    "workspace_copy_unavailable",
]


class ForkRefused(ValueError):
    """The store refused to start a Fork; ``code`` says why."""

    code: ForkRefusalCode

    def __init__(self, code: ForkRefusalCode) -> None:
        self.code = code
        super().__init__(code)
