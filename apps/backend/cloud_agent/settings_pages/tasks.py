"""Settings → Tasks: what a user's work may use, and how unfinished work goes on."""

from __future__ import annotations

import re

from cloud_agent.setting_definition import Ordered, Setting, SettingGroup, SettingsPage

_MIB = 1024 * 1024

#: Extensions, publishers or ``*``, separated by commas.
_EXTENSION = r"\s*(?:\*|[a-zA-Z0-9][\w-]*(?:\.[a-zA-Z0-9][\w-]*)?)\s*"
_EXTENSIONS = re.compile(rf"\s*|{_EXTENSION}(?:,{_EXTENSION})*", re.ASCII)

#: Each was tried in the browser. The web app's ``extensions.ts`` says which needs no install.
DEFAULT_VSCODE_EXTENSIONS = (
    "esbenp.prettier-vscode, redhat.vscode-yaml, vscodevim.vim, "
    "dracula-theme.theme-dracula, PKief.material-icon-theme"
)


PAGE = SettingsPage(
    key="tasks",
    title="Tasks",
    section="Work",
    groups=(
        SettingGroup(
            "Limits per user",
            (
                Setting(
                    "turns.max_running_per_user",
                    "Running turns",
                    former_label="Running turns per user",
                    default=4,
                    minimum=0,
                    maximum=10_000,
                    zero="No limit",
                    applies_to="New turns",
                    description=(
                        "How many turns of one user, administrators included, may run at once. The "
                        "rest wait in the queue. 0 means no limit."
                    ),
                    guide="operations.md#running-turns-per-user",
                ),
                Setting(
                    "turns.max_queued_per_user",
                    "Queued turns",
                    former_label="Queued turns per user",
                    default=20,
                    minimum=0,
                    maximum=10_000,
                    zero="No limit",
                    applies_to="New turns",
                    description=(
                        "How many turns of one user may wait to start, administrators included; 0 "
                        "means no limit. A new turn over it is refused with 429."
                    ),
                    guide="operations.md#queued-turns-per-user",
                ),
                Setting(
                    "streams.max_per_user",
                    "Open live views",
                    former_label="Live streams per account",
                    search_words="Retry-After",
                    default=24,
                    minimum=1,
                    maximum=1_000_000,
                    applies_to="New connections",
                    env="AGENT_MAX_STREAMS_PER_USER",
                    description=(
                        "Live-update streams one account may hold open on one control-plane "
                        "process. A browser tab holds one, plus one per open conversation."
                    ),
                    guide="configuration.md#behaviour-switches-read-by-the-control-plane",
                ),
            ),
        ),
        SettingGroup(
            "Attachments",
            (
                Setting(
                    "attachments.max_file_bytes",
                    "Largest file",
                    former_label="Maximum upload file size (bytes)",
                    default=5 * _MIB,
                    minimum=1,
                    maximum=5 * _MIB,
                    unit="bytes",
                    applies_to="New uploads",
                ),
                Setting(
                    "attachments.max_total_bytes",
                    "Largest upload",
                    former_label="Maximum upload total size (bytes)",
                    default=20 * _MIB,
                    minimum=1,
                    maximum=20 * _MIB,
                    unit="bytes",
                    applies_to="New uploads",
                ),
                Setting(
                    "attachments.max_files",
                    "Files per upload",
                    former_label="Maximum upload file count",
                    default=50,
                    minimum=1,
                    maximum=50,
                    applies_to="New uploads",
                ),
                # Attached bytes stay until the conversation is deleted, so per-turn bounds alone
                # would not stop one account from growing the database without end.
                Setting(
                    "attachments.max_user_bytes",
                    "Stored files per user",
                    former_label="Maximum stored upload bytes per user",
                    default=1024 * _MIB,
                    minimum=1,
                    maximum=64 * 1024 * _MIB,
                    unit="bytes",
                    applies_to="New uploads",
                    description=(
                        "Everything one user's uploads keep, staged or in conversations not yet "
                        "deleted. Applies to subsequent uploads after settings synchronize."
                    ),
                ),
            ),
        ),
        SettingGroup(
            "Skills",
            (
                Setting(
                    "skills.max_skill_bytes",
                    "Largest skill",
                    former_label="Maximum skill size (bytes)",
                    default=64 * 1024,
                    minimum=1,
                    maximum=64 * 1024,
                    unit="bytes",
                ),
                Setting(
                    "skills.max_selected",
                    "Skills per task",
                    former_label="Maximum selected skills",
                    default=16,
                    minimum=1,
                    maximum=16,
                ),
                Setting(
                    "skills.max_selection_bytes",
                    "Skills per task, total size",
                    former_label="Maximum selected skill size (bytes)",
                    default=128 * 1024,
                    minimum=1,
                    maximum=128 * 1024,
                    unit="bytes",
                ),
                Setting(
                    "skills.max_library",
                    "Skills per user",
                    former_label="Maximum library skills",
                    default=100,
                    minimum=1,
                    maximum=100,
                ),
            ),
        ),
        SettingGroup(
            "VS Code",
            (
                Setting(
                    "vscode_enabled",
                    "VS Code in the browser",
                    default=False,
                    applies_to="New sandboxes",
                    description=(
                        "Lets owners open a chat's workspace in VS Code, with its files, an editor "
                        "that saves to them and its terminals."
                    ),
                    guide="operations.md#vs-code-in-the-browser",
                ),
            ),
        ),
        SettingGroup(
            "VS Code",
            (
                Setting(
                    "vscode_extensions",
                    "Extensions",
                    former_label="VS Code extensions",
                    default=DEFAULT_VSCODE_EXTENSIONS,
                    comma_separated=True,
                    check=lambda value: bool(_EXTENSIONS.fullmatch(value)),
                    hint="Use publisher.name, publisher or *, separated by commas.",
                    description=(
                        "What owners may install from Open VSX: publisher.name, publisher, or * "
                        "for any. Comma-separated; empty allows none."
                    ),
                    guide="operations.md#extensions",
                ),
            ),
            when=({"vscode_enabled": True},),
        ),
        SettingGroup(
            "Goals",
            (
                # Covers a decision in flight, yet a goal nothing is working on is noticed.
                Setting(
                    "goals.arm_after_seconds",
                    "Start after",
                    former_label="Goal activation delay (seconds)",
                    default=60.0,
                    minimum=1,
                    maximum=3600,
                    unit="seconds",
                ),
                # A backstop for a path that forgot to schedule; every ordinary stop pauses the goal
                # itself.
                Setting(
                    "goals.stalled_after_seconds",
                    "Stalled after",
                    former_label="Goal stall timeout (seconds)",
                    default=900.0,
                    minimum=60,
                    maximum=86_400,
                    unit="seconds",
                ),
                Setting(
                    "goals.max_wakeup_attempts",
                    "Wake-up tries",
                    former_label="Maximum goal wakeup attempts",
                    default=5,
                    minimum=1,
                    maximum=100,
                ),
                # The first step; each retry doubles it up to goals.wakeup_backoff_max_seconds.
                Setting(
                    "goals.wakeup_backoff_seconds",
                    "First retry after",
                    former_label="Goal wakeup retry delay (seconds)",
                    default=5.0,
                    minimum=0.1,
                    maximum=300,
                    unit="seconds",
                ),
                Setting(
                    "goals.wakeup_backoff_max_seconds",
                    "Longest wait between retries",
                    former_label="Maximum goal retry delay (seconds)",
                    default=300.0,
                    minimum=1,
                    maximum=3600,
                    unit="seconds",
                ),
            ),
            advanced=True,
        ),
        SettingGroup(
            "Recovery",
            (
                Setting(
                    "max_attempts",
                    "Tries per turn",
                    former_label="Maximum job attempts",
                    default=3,
                    minimum=1,
                    maximum=20,
                ),
                # How long an idle resident process keeps running after its host goes quiet.
                Setting(
                    "residency_ttl_s",
                    "Keep a sandbox reserved for",
                    former_label="Residency lease duration (seconds)",
                    default=1800.0,
                    minimum=120,
                    maximum=86_400,
                    unit="seconds",
                    env="AGENT_RESIDENCY_TTL_S",
                ),
                Setting(
                    "attachments.staged_retention_hours",
                    "Keep unsent uploads for",
                    former_label="Abandoned upload retention (hours)",
                    default=24,
                    minimum=1,
                    maximum=8760,
                    unit="hours",
                    description=(
                        "Remove uploads this old only when no job or pending message holds them. "
                        "Changes apply on the next maintenance pass."
                    ),
                ),
            ),
            advanced=True,
        ),
    ),
    ordered=(
        Ordered("goals.arm_after_seconds", "goals.stalled_after_seconds"),
        Ordered("attachments.max_file_bytes", "attachments.max_total_bytes"),
        Ordered("attachments.max_total_bytes", "attachments.max_user_bytes"),
        Ordered("skills.max_skill_bytes", "skills.max_selection_bytes"),
        Ordered("goals.wakeup_backoff_seconds", "goals.wakeup_backoff_max_seconds"),
    ),
)
