"""Why a failed turn ended, named without reading out what its message says.

``agent_jobs.detail`` can quote the owner's prompt, code or output, so admin reads match it in SQL
and return only the first matching reason and an exit code. The patterns use syntax Python and
PostgreSQL read alike. Anchored patterns come first, so words inside a quoted part never decide the
reason.
"""

from __future__ import annotations

from typing import Literal

TurnFailureReason = Literal[
    "agent_error",
    "agent_server_failed",
    "agent_exited",
    "setup_failed",
    "timed_out",
    "repository_too_large",
    "site_misconfigured",
    "sign_in_required",
    "sandbox_failed",
    "sandbox_service_silent",
    "sandbox_not_prepared",
    "sandbox_processes_full",
    "sandbox_disk_full",
    "agent_not_started",
    "agent_missing",
    "dispatch_failed",
    "host_error",
    "sandbox_not_restored",
    "finalization_expired",
    "server_lost",
    "interrupted",
    # A message none of the patterns names, and a failed turn with none.
    "unrecognized",
    "not_recorded",
]

#: Tried in order; the first match names the reason.
FAILURE_PATTERNS: tuple[tuple[TurnFailureReason, str], ...] = (
    # Messages that quote something else: the prefix decides.
    ("agent_error", r"^agent reported an error: "),
    ("agent_exited", r"^agent exited -?[0-9]+"),
    ("setup_failed", r"^(setup|Environment (setup|update|start)) failed \(-?[0-9]+\)"),
    ("agent_server_failed", r"^agent server failed: "),
    ("sandbox_failed", r"^sandbox failed: "),
    (
        "sandbox_not_prepared",
        r"^(?:sandbox could not be prepared for this message$"
        r"|The server could not run this message: )",
    ),
    ("sandbox_processes_full", r"^sandbox has no process left for this message$"),
    ("sandbox_disk_full", r"^sandbox has no disk space left for this message$"),
    ("agent_not_started", r"^agent could not be started for this message$"),
    (
        "sandbox_service_silent",
        r"^sandbox service stopped responding before the response finished$",
    ),
    ("host_error", r"^shared live chat failed unexpectedly"),
    ("timed_out", r"^shared Agent CLI turn exceeded its execution timeout"),
    ("site_misconfigured", r"^Site misconfigured: "),
    ("agent_missing", r"^runtime binary .+ is not installed$"),
    ("dispatch_failed", r"^attempt dispatch failed"),
    ("interrupted", r"^This run was interrupted\."),
    (
        "sandbox_not_restored",
        r"^(sandbox restore failed|not run because the sandbox could not be restored"
        r"|the sandbox could not be restored after)",
    ),
    # Matched after the start, so tried after every pattern above.
    ("repository_too_large", r"exceeds this host's .+ retained import size limit"),
    ("sign_in_required", r"\(subscription_sign_in_required\)$"),
    ("finalization_expired", r"job finalization expired"),
    (
        "server_lost",
        r"lease (expired|lost)|^retained Agent CLI turn became indeterminate",
    ),
)

#: The exit code a message names, as its one capture group; a longer number is none.
EXIT_CODE_PATTERN = (
    r"^(?:agent exited |(?:setup|Environment (?:setup|update|start)) failed \()"
    r"(-?[0-9]{1,9})(?:[^0-9]|$)"
)
