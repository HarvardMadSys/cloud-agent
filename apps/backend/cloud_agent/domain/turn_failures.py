"""Why a failed turn ended, named without reading out what its message says.

A failed turn stores its reason as free text (``agent_jobs.detail``). The
platform writes most of it, but much of it carries what the agent, its model
provider, a setup script or the sandbox said, and that can quote the owner's
prompt, code or output. Admin reads therefore never return the text. They
match it in SQL against the patterns below and return only the name of the
first one that matches, and an exit code where the platform wrote one.

The patterns are written in the part of regular-expression syntax that Python
and PostgreSQL read alike, so a unit test checks them with Python's ``re``
against the messages the platform writes. Order matters: a message that
quotes something (the agent's error, its last output, a setup script's
output, the sandbox's error, an unexpected exception) starts with a fixed
prefix. Every pattern anchored at the start is tried before any that is not,
so words inside the quoted part never decide the reason.
"""

from __future__ import annotations

from typing import Literal

TurnFailureReason = Literal[
    "agent_error",
    "agent_exited",
    "setup_failed",
    "timed_out",
    "repository_too_large",
    "site_misconfigured",
    "sign_in_required",
    "sandbox_failed",
    "agent_missing",
    "dispatch_failed",
    "host_error",
    "sandbox_not_restored",
    "finalization_expired",
    "server_lost",
    # A message none of the patterns names, and a failed turn with none.
    "unrecognized",
    "not_recorded",
]

#: ``(reason, pattern)``, tried in order; the first match names the reason.
FAILURE_PATTERNS: tuple[tuple[TurnFailureReason, str], ...] = (
    # Messages that quote what something else said: the prefix decides.
    ("agent_error", r"^agent reported an error: "),
    ("agent_exited", r"^agent exited -?[0-9]+"),
    ("setup_failed", r"^setup failed \(-?[0-9]+\)"),
    ("sandbox_failed", r"^sandbox failed: "),
    ("host_error", r"^shared live chat failed unexpectedly"),
    # The platform's own messages that start with fixed text.
    ("timed_out", r"^shared Agent CLI turn exceeded its execution timeout"),
    ("site_misconfigured", r"^Site misconfigured: "),
    ("agent_missing", r"^runtime binary .+ is not installed$"),
    ("dispatch_failed", r"^attempt dispatch failed"),
    (
        "sandbox_not_restored",
        r"^(not run because the sandbox could not be restored"
        r"|the sandbox could not be restored after)",
    ),
    # Matched by text after the start, so tried after every pattern above. The
    # first two are the runner's refusals, which name what an administrator
    # can change.
    ("repository_too_large", r"exceeds this host's .+ retained import size limit"),
    ("sign_in_required", r"\(subscription_sign_in_required\)$"),
    ("finalization_expired", r"job finalization expired"),
    (
        "server_lost",
        r"lease (expired|lost)|^retained Agent CLI turn became indeterminate",
    ),
)

#: The exit code a message names, as its one capture group; a longer number is none.
EXIT_CODE_PATTERN = r"^(?:agent exited |setup failed \()(-?[0-9]{1,9})(?:[^0-9]|$)"
