"""Runtime settings an admin sets from the dashboard, for every server or for one.

Hosts pick values up from the next heartbeat answer, which always carries the
complete effective configuration. Precedence: a value set for one server, the
value set for all, the built-in default. A host's environment variable is only
its bootstrap value until the first answer; the first complete heartbeat imports
non-default ones once as that server's values.

``label`` and ``description`` are what the admin pages show, and ``guide`` the
section they link to, as ``page.md#section`` under ``docs/developer``. Where a
setting is shown says ``cloud_agent.settings_pages``, which every new one must
join. The control plane and the host both check values against the bounds here,
which are typo guards, not statements about what a machine can carry.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Literal

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: Which host process applies a setting. The runner tells the sandbox manager
#: its values.
SettingScope = Literal["runner", "sandbox_manager", "both"]
SettingUnit = Literal["seconds", "MiB", "KiB", "count", "millicores"]
#: What a changed value applies to, as the admin pages say it: "Applies to new turns".
AppliesTo = Literal[
    "New sign-ins",
    "New sign-ups",
    "New tasks",
    "New turns",
    "New sandboxes",
    "New uploads",
    "New servers",
    "New connections",
]


@dataclass(frozen=True)
class Consequence:
    """What follows from a change, said before it is saved. It has one trigger: ``to`` or ``when``."""

    text: str = ""
    #: The new value it follows from.
    to: str | int | float | bool | None = None
    #: ``changed`` is a value that was set becoming another one, ``set`` any new value but empty.
    when: Literal["lowered", "changed", "set"] | None = None
    #: What the admin pages count to write the text themselves. The last two are the saved
    #: credentials that go to the new address without being entered again.
    count: Literal["provider_links", "cloudlab_accounts", "github_tokens"] | None = None


@dataclass(frozen=True)
class HostSetting:
    """One runtime setting: where it lives on a host, and what an admin may set."""

    #: The settings that are stored, given a revision and saved together with this one.
    document: ClassVar[Literal["servers"]] = "servers"

    key: str
    env: str
    label: str
    description: str
    unit: SettingUnit
    default: int
    minimum: int
    maximum: int
    scope: SettingScope
    #: Earlier defaults, which a host of an earlier release reports as its own value.
    former_defaults: tuple[int, ...] = ()
    #: The guide section that explains the setting.
    guide: str = "operations.md#sandbox-settings"
    #: The name the admin pages showed before, which their search still finds.
    former_label: str = ""
    #: What 0 means where it is not an amount, such as "No limit".
    zero: str = ""
    #: What a change applies to, where it does not apply at once.
    applies_to: AppliesTo | None = None
    consequence: Consequence | None = None

    @property
    def full_name(self) -> str:
        """The name with the key, for messages read away from the page: labels repeat."""
        return f"{self.label} ({self.key})"

    def accepts(self, value: object) -> bool:
        """Whether ``value`` is a whole number an admin may set for this setting."""
        return (
            isinstance(value, int)
            and not isinstance(value, bool)
            and self.minimum <= value <= self.maximum
        )


#: The fewest and the most sessions one sandbox can hold. The most is also the
#: number of member UIDs a sandbox reserves.
MIN_RESIDENT_SLOTS = 2
MAX_RESIDENT_SLOTS = 128
#: The largest writable-layer quota a sandbox may have, in MiB (16 TiB).
MAX_SANDBOX_DISK_MIB = 16777216
#: What a sandbox record holds for a resource field its writer leaves out: the
#: settings' defaults for the slots and the disk quota, and the limits every
#: sandbox had before they were settings.
DEFAULT_RESIDENT_SLOTS = 8
DEFAULT_SANDBOX_DISK_MIB = 0
DEFAULT_SANDBOX_MEMORY_LIMIT = "4g"
DEFAULT_SANDBOX_CPU_LIMIT = "2"
DEFAULT_SANDBOX_STOP_TIMEOUT_S = 10

#: In the order the admin pages list them.
HOST_SETTINGS: tuple[HostSetting, ...] = (
    HostSetting(
        key="sandbox_cpu_millicores",
        env="AGENT_SANDBOX_CPU_MILLICORES",
        label="CPU",
        former_label="Container CPU",
        description=(
            "CPU limit shared by all sessions in one new sandbox. Existing sandboxes "
            "and their forks keep the limit they were created with."
        ),
        unit="millicores",
        default=2000,
        minimum=100,
        maximum=256000,
        applies_to="New sandboxes",
        scope="runner",
    ),
    HostSetting(
        key="sandbox_memory_mib",
        env="AGENT_SANDBOX_MEMORY_MIB",
        label="Memory",
        former_label="Container memory",
        description=(
            "Memory limit shared by all sessions in one new sandbox. Existing sandboxes "
            "and their forks keep the limit they were created with."
        ),
        unit="MiB",
        default=4096,
        minimum=128,
        maximum=1048576,
        applies_to="New sandboxes",
        consequence=Consequence("Turns that need more memory are stopped.", when="lowered"),
        scope="runner",
    ),
    HostSetting(
        key="sandbox_disk_mib",
        env="AGENT_SANDBOX_DISK_MIB",
        label="Disk",
        former_label="Container disk",
        description=(
            "Writable disk limit for one new sandbox; 0 means no quota. Needs XFS with project "
            "quotas. Existing sandboxes keep their limit."
        ),
        unit="MiB",
        default=DEFAULT_SANDBOX_DISK_MIB,
        minimum=0,
        maximum=MAX_SANDBOX_DISK_MIB,
        zero="No limit",
        applies_to="New sandboxes",
        scope="runner",
    ),
    HostSetting(
        key="agent_timeout_s",
        env="AGENT_TIMEOUT_S",
        label="Longest turn",
        former_label="Turn time limit",
        description=(
            "How long one agent turn may run before the host stops it. Applies to "
            "turns that start after the server picks the value up."
        ),
        guide="operations.md#safety-watchdogs",
        unit="seconds",
        default=7200,
        minimum=60,
        maximum=86400,
        applies_to="New turns",
        consequence=Consequence("Longer turns are stopped at the new limit.", when="lowered"),
        scope="runner",
    ),
    HostSetting(
        key="source_import_max_mib",
        env="AGENT_SOURCE_IMPORT_MAX_MIB",
        label="Largest repository",
        former_label="Repository size limit",
        description=(
            "Largest repository a session, environment test or prebuild may import, files and "
            "Git objects together. A larger one fails at the start."
        ),
        guide="configuration.md#sandbox-manager-runtime-and-reporting",
        unit="MiB",
        default=1024,
        minimum=1,
        maximum=65536,
        applies_to="New tasks",
        scope="runner",
    ),
    HostSetting(
        key="chat_idle_timeout_s",
        env="AGENT_CHAT_IDLE_TIMEOUT_S",
        label="Stop an idle sandbox after",
        former_label="Sandbox idle timeout",
        description=(
            "How long an unused sandbox keeps running before it is stopped; it restarts on the "
            "next turn. Applies from each sandbox's next idle period."
        ),
        guide="operations.md#the-idle-clock-and-safety-watchdogs",
        unit="seconds",
        default=1800,
        minimum=60,
        maximum=604800,
        consequence=Consequence("Idle sandboxes stop sooner.", when="lowered"),
        scope="both",
    ),
    HostSetting(
        key="storage_min_available_mib",
        env="AGENT_STORAGE_MIN_AVAILABLE_MIB",
        label="Free disk to keep",
        former_label="Storage reserve for new sandboxes",
        description=(
            "New sandboxes are declined below this much free sandbox storage. Existing sessions "
            "can resume. Raise it when you raise Largest repository."
        ),
        guide="configuration.md#sandbox-manager-runtime-and-reporting",
        unit="MiB",
        # A start holds the checkout and its archive or copy at once, up to twice
        # ``source_import_max_mib``. This covers two of the largest at a time. A host may run
        # more turns, but it reads the free space again before each one it takes.
        default=5120,
        former_defaults=(1024,),
        minimum=1,
        maximum=1048576,
        scope="runner",
    ),
    HostSetting(
        key="shared_resident_capacity",
        env="AGENT_SHARED_RESIDENT_CAPACITY",
        label="Tasks per sandbox",
        former_label="Sessions per sandbox",
        description=(
            "How many sessions, a conversation and its forks, one new sandbox can hold. Fork "
            "is refused once it is full. Existing sandboxes keep theirs."
        ),
        guide="configuration.md#sandbox-manager-runtime-and-reporting",
        unit="count",
        default=DEFAULT_RESIDENT_SLOTS,
        minimum=MIN_RESIDENT_SLOTS,
        maximum=MAX_RESIDENT_SLOTS,
        applies_to="New sandboxes",
        scope="runner",
    ),
    HostSetting(
        key="restore_points_per_sandbox",
        env="AGENT_RESTORE_POINTS_PER_SANDBOX",
        label="Restore points",
        former_label="Restore points per sandbox",
        description=(
            "How many earlier states of a sandbox's files are kept, so that owners can undo a "
            "run's file changes. 0 turns it off."
        ),
        guide="operations.md#restore-points",
        unit="count",
        default=0,
        minimum=0,
        maximum=100,
        zero="Off",
        scope="runner",
    ),
    HostSetting(
        key="lease_ttl_s",
        env="AGENT_LEASE_TTL",
        label="Move a turn after silence of",
        former_label="Turn lease",
        description=(
            "How long a claimed turn stays with its server between renewals before another "
            "server may take it. Applies to turns claimed later."
        ),
        guide="configuration.md#scheduling",
        unit="seconds",
        default=120,
        # Longer than one heartbeat interval plus one request timeout (30 + 10
        # seconds), or a lease expires before its first renewal lands.
        minimum=41,
        # The control plane caps a requested lease at 900 seconds.
        maximum=900,
        applies_to="New turns",
        scope="runner",
    ),
    HostSetting(
        key="terminal_idle_ttl_s",
        env="AGENT_TERMINAL_IDLE_TTL_SECONDS",
        label="Close an idle terminal after",
        former_label="Terminal idle timeout",
        description=(
            "How long an interactive terminal may sit with no input or output "
            "before it is closed. Applies to open terminals too."
        ),
        guide="operations.md#safety-watchdogs",
        unit="seconds",
        default=1800,
        minimum=60,
        maximum=86400,
        scope="sandbox_manager",
        consequence=Consequence(
            "Open terminals that have been idle for longer are closed.", when="lowered"
        ),
    ),
    HostSetting(
        key="terminal_hard_ttl_s",
        env="AGENT_TERMINAL_HARD_TTL_SECONDS",
        label="Close any terminal after",
        former_label="Terminal max lifetime",
        description=(
            "The longest one terminal may stay open, even in use. A shorter value also closes "
            "open terminals already past it."
        ),
        guide="operations.md#safety-watchdogs",
        unit="seconds",
        default=28800,
        minimum=60,
        # Bounds how long a terminal's credentials stay exposed.
        maximum=86400,
        scope="sandbox_manager",
        consequence=Consequence("Open terminals that are older are closed.", when="lowered"),
    ),
    HostSetting(
        key="terminal_max_sessions",
        env="AGENT_TERMINAL_MAX_SESSIONS",
        label="Terminals per server",
        description=(
            "How many interactive terminals one server may hold open at once, "
            "across all sessions. A lower value refuses new terminals and closes "
            "none."
        ),
        unit="count",
        default=64,
        minimum=1,
        maximum=4096,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="terminal_max_sessions_per_workspace",
        env="AGENT_TERMINAL_MAX_SESSIONS_PER_WORKSPACE",
        label="Terminals per sandbox",
        former_label="Terminals per workspace",
        description="Maximum open terminals in one shared workspace. A lower value refuses new terminals and closes none.",
        unit="count",
        default=4,
        minimum=1,
        maximum=4,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="workspace_command_timeout_s",
        env="AGENT_WORKSPACE_COMMAND_TIMEOUT_S",
        label="Command timeout",
        former_label="Workspace command timeout",
        description="Default time limit for commands and Git inspection in the workspace. Applies to new requests.",
        unit="seconds",
        default=60,
        minimum=1,
        maximum=120,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="workspace_file_write_max_mib",
        env="AGENT_WORKSPACE_FILE_WRITE_MAX_MIB",
        label="Largest file write",
        former_label="File write size limit",
        description="Largest UTF-8 file replacement accepted by the workspace editor. Applies to new requests.",
        unit="MiB",
        default=2,
        minimum=1,
        maximum=2,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="workspace_file_preview_max_kib",
        env="AGENT_WORKSPACE_FILE_PREVIEW_MAX_KIB",
        label="Largest file preview",
        former_label="File preview size limit",
        description="Largest file preview returned by the workspace browser. Applies to new requests.",
        unit="KiB",
        default=512,
        minimum=1,
        maximum=512,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="workspace_command_output_max_mib",
        env="AGENT_WORKSPACE_COMMAND_OUTPUT_MAX_MIB",
        label="Largest command output",
        former_label="Command output size limit",
        description="Maximum output from a workspace command or Git inspection. Larger command output stops the command.",
        unit="MiB",
        default=2,
        minimum=1,
        maximum=2,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="workspace_directory_max_entries",
        env="AGENT_WORKSPACE_DIRECTORY_MAX_ENTRIES",
        label="Entries per folder",
        former_label="Directory listing limit",
        description="Maximum entries returned for one directory in the workspace browser. Applies to new requests.",
        unit="count",
        default=5000,
        minimum=1,
        maximum=5000,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="workspace_download_max_mib",
        env="AGENT_WORKSPACE_DOWNLOAD_MAX_MIB",
        label="Largest download",
        former_label="Workspace download size limit",
        description=(
            "Largest workspace one download may hold, before compression. Its Git data counts "
            "too, though it is left out. Applies to new requests."
        ),
        unit="MiB",
        default=1024,
        minimum=1,
        maximum=16384,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="terminal_buffer_max_mib",
        env="AGENT_TERMINAL_BUFFER_MAX_MIB",
        label="History kept",
        former_label="Terminal output buffer size",
        description="Output history retained for reconnecting terminal viewers. Applies to open terminals too.",
        unit="MiB",
        default=2,
        minimum=1,
        maximum=2,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="terminal_buffer_max_events",
        env="AGENT_TERMINAL_BUFFER_MAX_EVENTS",
        label="History kept, events",
        former_label="Terminal output buffer events",
        description="Maximum events retained in a terminal's output history. Applies to open terminals too.",
        unit="count",
        default=4096,
        minimum=2,
        maximum=4096,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="terminal_output_max_mib",
        env="AGENT_TERMINAL_OUTPUT_MAX_MIB",
        label="Largest output",
        former_label="Terminal total output limit",
        description="Total output allowed during one terminal's lifetime. An open terminal exceeding a lower limit stops on its next output.",
        unit="MiB",
        default=32,
        minimum=1,
        maximum=32,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="terminal_input_max_kib",
        env="AGENT_TERMINAL_INPUT_MAX_KIB",
        label="Largest paste",
        former_label="Terminal input size limit",
        description="Maximum input accepted in one terminal request, including pasted text. Applies to new requests.",
        unit="KiB",
        default=64,
        minimum=1,
        maximum=64,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="terminal_max_streams_per_session",
        env="AGENT_TERMINAL_MAX_STREAMS_PER_SESSION",
        label="Viewers per terminal",
        description="Maximum concurrent streams viewing one terminal. A lower value refuses new viewers and disconnects none.",
        unit="count",
        default=4,
        minimum=1,
        maximum=4,
        scope="sandbox_manager",
    ),
    HostSetting(
        key="kata_guest_network_resync_s",
        env="AGENT_KATA_GUEST_NETWORK_RESYNC_S",
        label="Rewrite Kata network files every",
        former_label="Kata guest network rewrite interval",
        description=(
            "Keep 0 until qualified on a Kata host. Above 0, a Kata sandbox's network files are "
            "rewritten less often. Applies from the next activation."
        ),
        guide="operations.md#guest-networking",
        unit="seconds",
        default=0,
        minimum=0,
        maximum=600,
        zero="Off",
        scope="sandbox_manager",
    ),
)

HOST_SETTINGS_BY_KEY: dict[str, HostSetting] = {setting.key: setting for setting in HOST_SETTINGS}

#: ``chat_idle_timeout_s`` is in both: the runner reports it when a turn
#: settles, and the sandbox manager arms its idle sweep with it.
RUNNER_SETTING_KEYS = frozenset(
    setting.key for setting in HOST_SETTINGS if setting.scope in ("runner", "both")
)
SANDBOX_MANAGER_SETTING_KEYS = frozenset(
    setting.key for setting in HOST_SETTINGS if setting.scope in ("sandbox_manager", "both")
)

#: The most keys a stored or reported settings map may carry.
MAX_SETTINGS_KEYS = 32
_MAX_REPORTED_VALUE = 1e12


def validate_admin_change(values: Mapping[str, Any]) -> dict[str, int | None]:
    """Check an admin's change; ``None`` clears a value. ValueError names the first problem."""
    if len(values) > MAX_SETTINGS_KEYS:
        raise ValueError(f"at most {MAX_SETTINGS_KEYS} settings can be changed at once")
    checked: dict[str, int | None] = {}
    for key, value in values.items():
        setting = HOST_SETTINGS_BY_KEY.get(key)
        if setting is None:
            raise ValueError(f"unknown setting {key!r}")
        if value is not None and not setting.accepts(value):
            raise ValueError(
                f"{setting.full_name} must be a whole number from "
                f"{setting.minimum} through {setting.maximum} {setting.unit}"
            )
        checked[key] = value
    return checked


def admin_values(raw: Any, keys: Iterable[str] | None = None) -> dict[str, int]:
    """Read a stored or received map of admin values, dropping any a setting no longer allows."""
    if not isinstance(raw, dict):
        return {}
    wanted = None if keys is None else frozenset(keys)
    kept: dict[str, int] = {}
    for key, value in raw.items():
        setting = HOST_SETTINGS_BY_KEY.get(key) if isinstance(key, str) else None
        if setting is None or (wanted is not None and key not in wanted):
            continue
        if setting.accepts(value):
            kept[key] = value
    return kept


def default_values(keys: Iterable[str] | None = None) -> dict[str, int]:
    """Built-in values, optionally restricted to one process's settings."""
    wanted = None if keys is None else frozenset(keys)
    return {
        setting.key: setting.default
        for setting in HOST_SETTINGS
        if wanted is None or setting.key in wanted
    }


def merge_admin_values(global_values: Any, server_values: Any) -> dict[str, int]:
    """Complete values one server applies: overrides over globals over defaults."""
    return {**default_values(), **admin_values(global_values), **admin_values(server_values)}


def resolve(admin: Mapping[str, int], local: Mapping[str, float]) -> dict[str, float]:
    """Each local setting's effective value: an admin value when one is set, else ``local``'s."""
    return {key: admin.get(key, value) for key, value in local.items()}


def reported_values(raw: Any) -> dict[str, int | float] | None:
    """A host's report of its values, reduced to known, finite numbers; ``None`` without one."""
    if not isinstance(raw, dict):
        return None
    kept: dict[str, int | float] = {}
    for key, value in raw.items():
        if key not in HOST_SETTINGS_BY_KEY:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        # The range first: ``isfinite`` cannot read an integer wider than a float.
        if not 0 <= value <= _MAX_REPORTED_VALUE or not math.isfinite(value):
            continue
        kept[key] = int(value) if float(value).is_integer() else float(value)
    return kept
