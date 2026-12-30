"""The patterns that name a failed turn's reason for admin pages.

Admin reads run these in PostgreSQL (the database tier checks that path); here
Python's ``re``, which reads the same syntax, checks them against the messages
the platform writes.
"""

from __future__ import annotations

import re

import pytest

from cloud_agent.domain.turn_failures import EXIT_CODE_PATTERN, FAILURE_PATTERNS
from cloud_agent_host.cli_events.normalized_event import SERVER_FAILED_PREFIX
from cloud_agent_host.turn import run_failure
from cloud_agent_host.turn.group_reservation import SITE_MISCONFIGURED_MCP
from cloud_agent_shared.subscriptions import SIGN_IN_REQUIRED


def reason(detail: str) -> str:
    for name, pattern in FAILURE_PATTERNS:
        if re.search(pattern, detail):
            return name
    return "unrecognized"


def exit_code(detail: str) -> int | None:
    match = re.search(EXIT_CODE_PATTERN, detail)
    return int(match.group(1)) if match else None


#: Each message the platform writes, and the reason it names.
PLATFORM_MESSAGES = [
    ("agent reported an error: 429 rate limited", "agent_error"),
    ("agent exited 137: Killed", "agent_exited"),
    (f"{SERVER_FAILED_PREFIX}event stream lost: timed out", "agent_server_failed"),
    ("setup failed (2): npm ERR! missing script", "setup_failed"),
    ("Environment setup failed (3): npm ERR! 401", "setup_failed"),
    ("Environment update failed (1): It wrote no output.", "setup_failed"),
    ("Environment start failed (124): It ran longer than 120 seconds.", "setup_failed"),
    ("shared Agent CLI turn exceeded its execution timeout", "timed_out"),
    (
        "shared Agent CLI turn exceeded its execution timeout of 7200 seconds; "
        "send a message to continue",
        "timed_out",
    ),
    (
        "source checkout (3.1 GiB including its Git objects) exceeds this host's "
        "2.0 GiB retained import size limit",
        "repository_too_large",
    ),
    (
        "source archive exceeds this host's 2.0 GiB retained import size limit",
        "repository_too_large",
    ),
    (SITE_MISCONFIGURED_MCP, "site_misconfigured"),
    (
        "Codex is not signed in to ChatGPT in this chat. Open this chat's Terminal tab, "
        f"and send your message again. ({SIGN_IN_REQUIRED})",
        "sign_in_required",
    ),
    ("sandbox failed: container exited unexpectedly", "sandbox_failed"),
    (run_failure.SANDBOX_FAILED, "sandbox_failed"),
    (run_failure.SANDBOX_NOT_PREPARED, "sandbox_not_prepared"),
    (run_failure.SANDBOX_PROCESSES_FULL, "sandbox_processes_full"),
    (run_failure.SANDBOX_DISK_FULL, "sandbox_disk_full"),
    (run_failure.AGENT_NOT_STARTED, "agent_not_started"),
    (run_failure.SERVER_AWAY, "sandbox_not_prepared"),
    (run_failure.SANDBOX_SERVICE_SILENT, "sandbox_service_silent"),
    (run_failure.UNEXPECTED, "host_error"),
    ("sandbox restore failed", "sandbox_not_restored"),
    ("runtime binary 'codex' is not installed", "agent_missing"),
    ("attempt dispatch failed (OSError)", "dispatch_failed"),
    ("shared live chat failed unexpectedly: RuntimeError", "host_error"),
    ("not run because the sandbox could not be restored", "sandbox_not_restored"),
    ("the sandbox could not be restored after 3 attempts", "sandbox_not_restored"),
    (
        "Agent CLI context settled, but job finalization expired; the prompt was not replayed",
        "finalization_expired",
    ),
    ("exhausted 3 attempts (lease expired)", "server_lost"),
    ("attempt lease lost during shared live execution", "server_lost"),
    ("retained sandbox activation lease expired; context marked lost", "server_lost"),
    ("retained Agent CLI turn became indeterminate after prompt admission", "server_lost"),
    ("PRIVATE-ERROR", "unrecognized"),
]


@pytest.mark.parametrize(("detail", "expected"), PLATFORM_MESSAGES)
def test_each_platform_message_names_its_reason(detail: str, expected: str) -> None:
    assert reason(detail) == expected


@pytest.mark.parametrize(
    "detail",
    [
        # What the agent, its provider or a setup script said never decides
        # the reason: the fixed prefix in front of it does.
        "agent reported an error: lease expired while Site misconfigured: ",
        "agent exited 1: sandbox failed: (subscription_sign_in_required)",
        "setup failed (1): exhausted 3 attempts (lease expired)",
        "Environment start failed (1): exhausted 3 attempts (lease expired)",
        # The sandbox's error and an unexpected exception are quoted too.
        "sandbox failed: build.log: Grok is not signed in. (subscription_sign_in_required)",
        "sandbox failed: exceeds this host's 1 GiB retained import size limit",
        "shared live chat failed unexpectedly: x (subscription_sign_in_required)",
    ],
)
def test_quoted_text_cannot_change_the_reason(detail: str) -> None:
    assert reason(detail) == reason(detail.split(":", 1)[0] + ": ")


#: Each prefix in front of quoted text, and the reason it names.
QUOTING_PREFIXES = {
    "agent reported an error: ": "agent_error",
    "agent exited 1: ": "agent_exited",
    SERVER_FAILED_PREFIX: "agent_server_failed",
    "setup failed (1): ": "setup_failed",
    "Environment setup failed (1): ": "setup_failed",
    "sandbox failed: ": "sandbox_failed",
    "shared live chat failed unexpectedly: ": "host_error",
}


@pytest.mark.parametrize("prefix", QUOTING_PREFIXES)
def test_no_platform_message_quoted_after_a_prefix_changes_its_reason(prefix: str) -> None:
    """What the agent, its provider, a script or the sandbox said never decides the reason."""
    for quoted, _reason in PLATFORM_MESSAGES:
        assert reason(prefix + quoted) == QUOTING_PREFIXES[prefix], quoted


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        ("agent exited 137: Killed", 137),
        ("agent exited -9: ", -9),
        ("setup failed (2): missing script", 2),
        ("Environment start failed (127): serve: not found", 127),
        ("agent reported an error: exit 3", None),
        ("agent exited 12345678901: overflow", None),
    ],
)
def test_the_exit_code_is_the_number_the_platform_wrote(detail: str, expected: int | None) -> None:
    assert exit_code(detail) == expected


def test_reasons_are_unique_and_tried_in_a_fixed_order() -> None:
    names = [name for name, _ in FAILURE_PATTERNS]
    assert len(names) == len(set(names))
    assert names[:3] == ["agent_error", "agent_exited", "setup_failed"]
    # Every pattern anchored at the start is tried before any that is not.
    anchored = [pattern.startswith("^") for _, pattern in FAILURE_PATTERNS]
    assert anchored == sorted(anchored, reverse=True)
