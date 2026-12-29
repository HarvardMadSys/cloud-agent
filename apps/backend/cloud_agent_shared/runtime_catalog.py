"""The agent CLIs: one entry for each, with every fact that the control plane or the host asks for.

Other code asks for a fact and never compares a runtime id. A new CLI is to need an entry here
and a package under ``cloud_agent_host/runtimes/``, and no other change. That is not so yet:
``TO_MOVE`` in ``tests/unit/test_agent_cli_names.py`` lists the files that a new CLI may still have
to be added to. The sandbox image installs it in any case, and the web app has facts of its own.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: The APIs a CLI can speak to a model connection.
ModelProtocol = Literal["chat_completions", "responses", "anthropic_messages"]
#: What can enter, leave or change a conversation's context, and how much of it a CLI records.
ContextEventKind = Literal["injection", "compaction", "prune", "model_switch", "mode"]
ContextEventSupport = Literal["reported", "partly_reported", "not_reported"]
#: How a command that ran in the background ended.
CommandEnd = Literal["completed", "failed", "stopped"]


@dataclass(frozen=True)
class ReleaseAsset:
    """One architecture's file of a vendor release: the executable, or a tarball holding it.

    A host keeps nothing that ``sha256`` or ``size`` refuses. ``member`` names
    the executable in a gzip tarball, the only member taken out of it.
    """

    url: str
    sha256: str
    size: int
    member: str = ""


@dataclass(frozen=True)
class RuntimeRelease:
    """One version of a vendor's own CLI release, pinned per architecture."""

    version: str
    amd64: ReleaseAsset
    arm64: ReleaseAsset

    def asset(self, architecture: str) -> ReleaseAsset | None:
        """The file for a Docker architecture name (``amd64``, ``arm64``), if pinned."""
        return {"amd64": self.amd64, "arm64": self.arm64}.get(architecture)


@dataclass(frozen=True)
class PluginSupport:
    """The plugins a CLI loads: from a marketplace the owner names, or npm packages."""

    name_pattern: str
    marketplace: bool = False


@dataclass(frozen=True)
class ExitCodeLine:
    """Where the text of a failed command's result states its exit code: at its start or its end.

    ``pattern`` holds the code in its first group and fits the text as it is stored.
    """

    pattern: str
    at_end: bool = False


@dataclass(frozen=True)
class BackgroundCommands:
    """How a CLI tells the end of a command that goes on after the result of its call.

    ``read_tools`` and ``stop_tools`` are the lower-cased names of the tools that read such a
    command and stop it; an error of theirs is not the command's. ``ends`` says what each
    status means that the CLI gives a command that is over.
    """

    read_tools: tuple[str, ...]
    stop_tools: tuple[str, ...]
    ends: Mapping[str, CommandEnd] = field(hash=False)

    def __post_init__(self) -> None:
        """Make the mapping read-only, since every request shares it."""
        object.__setattr__(self, "ends", MappingProxyType(dict(self.ends)))


@dataclass(frozen=True)
class RuntimeDefinition:
    """The runtime facts needed before a job reaches a host.

    Efforts are ordered weakest to strongest; none means the CLI has no such
    control. An empty ``npm_package`` with no ``releases`` cannot be updated
    from the Settings page: Kilo's build carries an isolation patch, and Grok
    Build is a binary the image pins. ``releases`` are vendor builds no image
    may carry, newest first. ``fork`` is false for the runtimes on ACP, which
    has none. ``reset_commands`` are the messages on which the CLI drops the
    session and starts another, which no chat survives. ``resumes_interrupted`` says that the CLI
    goes on from its session file after it, its container or the sandbox manager was killed in the
    middle of a turn. It is true only where that was tested with the real CLI.
    """

    name: str
    #: What people are shown for it.
    display_name: str = ""
    mcp: bool = False
    reasoning_efforts: tuple[str, ...] = ()
    npm_package: str = ""
    #: Its program, on the sandbox image's ``PATH`` or in the build that a host downloads.
    binary: str = ""
    fork: bool = True
    releases: tuple[RuntimeRelease, ...] = ()
    publisher: str = ""
    reset_commands: tuple[str, ...] = ()
    resumes_interrupted: bool = False
    #: The version the sandbox image carries; empty for a CLI that it does not carry. The build
    #: argument ``<NAME>_VERSION`` of ``deploy/sandbox/Dockerfile.agent-sandbox``, such as
    #: ``CLAUDE_CODE_VERSION``, holds the same version, and ``deploy/host/sandbox_host.sh`` lists
    #: the argument's name.
    image_version: str = ""
    #: The API the CLI speaks to a model connection. ``None`` runs on none, only on its owner's
    #: own sign-in.
    protocol: ModelProtocol | None = None
    plugins: PluginSupport | None = None
    #: Whether its final message is attributable enough to read a goal's report from, verified
    #: for each pinned version. On any other CLI a goal pauses.
    reports_goals: bool = False
    #: Whether it keeps notes of its own in the sandbox by default, imported as memory. Its
    #: ``AgentCli`` on the host must then say where (``notes_dir``), or none is imported.
    keeps_notes: bool = False
    #: The lower-cased names under which it records a command. With none, the platform
    #: recognizes no command of it.
    command_tools: tuple[str, ...] = ()
    #: Where it states a failed command's exit code, if only the text of the result does.
    exit_code_line: ExitCodeLine | None = None
    #: How it tells the end of a command in the background, if it records that.
    background_commands: BackgroundCommands | None = None
    #: How much of each kind of context event its records show, and why no more. A kind that is
    #: left out gives no row on the Context page, so name all of them; with none at all, every
    #: kind is shown as unknown. The web app words the reasons (``contextEventsPresent.ts``) and
    #: shows one it does not know as unknown.
    context_events: Mapping[ContextEventKind, tuple[ContextEventSupport, str | None]] = field(
        default_factory=dict, hash=False
    )
    #: What its record of a compaction is, which the web app words (``contextEventsPresent.ts``).
    compaction_source: str = "cli_compact_boundary"
    #: Whether its context can be read without adding to the conversation. Its session on the
    #: host must then send the report (``cloud_agent_host.runtimes.context_snapshot``).
    context_snapshot: bool = False
    #: ``disjoint``: it counts uncached input, cache reads and cache writes apart. ``inclusive``:
    #: its input already holds the other two. ``None`` is unknown.
    input_counts: Literal["disjoint", "inclusive"] | None = None
    #: Whether the host counts the prompts of its own history before every Fork, and not only
    #: after a turn that was cut short.
    fork_counts_history: bool = False
    #: What the variables that configure it start with, which an owner may not set.
    env_prefix: str = ""
    #: The vendor's API keys, each of which would replace its owner's own sign-in.
    vendor_keys: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Make the one mapping read-only, since every request shares it."""
        object.__setattr__(self, "context_events", MappingProxyType(dict(self.context_events)))

    def resets_session(self, message: str) -> bool:
        """Whether the CLI would run ``message`` as one of its ``reset_commands``.

        It does when the command opens the message, alone or before white space.
        """
        command = re.match(r"/([a-z]+)(?=[\s\ufeff]|\Z)", message)
        return command is not None and command[1] in self.reset_commands


_NPM_PLUGINS = PluginSupport(
    r"(?:@[a-z0-9][a-z0-9._-]*/)?[a-z0-9][a-z0-9._-]*"
    r"(?:@(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)?"
)

CLAUDE_CODE = RuntimeDefinition(
    name="claude-code",
    display_name="Claude Code",
    mcp=True,
    reasoning_efforts=("low", "medium", "high", "xhigh", "max"),
    npm_package="@anthropic-ai/claude-code",
    binary="claude",
    reset_commands=("clear", "new", "reset"),
    resumes_interrupted=True,
    image_version="2.1.337",
    protocol="anthropic_messages",
    plugins=PluginSupport(
        r"[A-Za-z0-9][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9._-]*", marketplace=True
    ),
    reports_goals=True,
    keeps_notes=True,
    command_tools=("bash",),
    exit_code_line=ExitCodeLine(r"Exit code (\d{1,9})(?:\n|$)"),
    background_commands=BackgroundCommands(
        read_tools=("bashoutput", "taskoutput"),
        stop_tools=("taskstop", "killshell", "killbash"),
        ends={
            "completed": "completed",
            "failed": "failed",
            "stopped": "stopped",
            "killed": "stopped",
        },
    ),
    context_events={
        "injection": ("partly_reported", "since_this_release"),
        "compaction": ("reported", None),
        "prune": ("not_reported", "claude_microcompact_unrecorded"),
        "model_switch": ("reported", "turn_settings"),
        # A mode the owner toggles inside the CLI is not stored.
        "mode": ("partly_reported", "claude_plan_tools"),
    },
    context_snapshot=True,
    input_counts="disjoint",
    env_prefix="CLAUDE_",
)
CODEX = RuntimeDefinition(
    name="codex",
    display_name="Codex",
    mcp=True,
    reasoning_efforts=("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    npm_package="@openai/codex",
    binary="codex",
    resumes_interrupted=True,
    image_version="0.174.0",
    protocol="responses",
    plugins=PluginSupport(r"[A-Za-z0-9][A-Za-z0-9_-]*@[A-Za-z0-9][A-Za-z0-9_-]*", marketplace=True),
    reports_goals=True,
    command_tools=("commandexecution", "exec_command", "shell", "local_shell"),
    context_events={
        "injection": ("partly_reported", "platform_only"),
        "compaction": ("reported", None),
        "prune": ("not_reported", "no_native_record"),
        "model_switch": ("reported", "turn_settings"),
        "mode": ("not_reported", "platform_fixed_mode"),
    },
    compaction_source="codex_context_compaction",
    input_counts="inclusive",
    env_prefix="CODEX_",
)
#: The image's 0.73.1 is the last release under the old name,
#: ``@mariozechner/pi-coding-agent``; updates come from this package.
PI = RuntimeDefinition(
    name="pi",
    display_name="pi",
    mcp=True,
    reasoning_efforts=("minimal", "low", "medium", "high"),
    npm_package="@earendil-works/pi-coding-agent",
    binary="pi",
    resumes_interrupted=True,
    image_version="0.73.1",
    protocol="chat_completions",
    plugins=_NPM_PLUGINS,
    reports_goals=True,
    command_tools=("bash",),
    # The text is stored in a JSON list. Only a short result still has its last line there, so the
    # host records the code of a long one.
    exit_code_line=ExitCodeLine(
        r'Command exited with code (\d{1,9})(?:"\}\])?$',
        at_end=True,
    ),
    context_events={
        "injection": ("partly_reported", "since_this_release"),
        "compaction": ("reported", None),
        "prune": ("not_reported", "no_native_record"),
        "model_switch": ("reported", "per_request"),
        "mode": ("not_reported", "platform_fixed_mode"),
    },
    input_counts="disjoint",
    env_prefix="PI_",
)
OPENCODE = RuntimeDefinition(
    name="opencode",
    display_name="OpenCode",
    mcp=True,
    reasoning_efforts=("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    npm_package="opencode-ai",
    binary="opencode",
    resumes_interrupted=True,
    image_version="1.18.9",
    protocol="chat_completions",
    plugins=_NPM_PLUGINS,
    reports_goals=True,
    command_tools=("bash",),
    context_events={
        "injection": ("partly_reported", "since_this_release"),
        "compaction": ("reported", None),
        "prune": ("not_reported", "opencode_prune_off"),
        "model_switch": ("reported", "turn_settings"),
        "mode": ("not_reported", "platform_fixed_mode"),
    },
    compaction_source="opencode_session_compacted",
    context_snapshot=True,
    input_counts="disjoint",
    fork_counts_history=True,
    env_prefix="OPENCODE_",
)
KILO = RuntimeDefinition(
    name="kilo",
    display_name="Kilo Code",
    binary="kilo",
    mcp=True,
    reasoning_efforts=("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    resumes_interrupted=True,
    image_version="7.4.17",
    protocol="chat_completions",
    plugins=_NPM_PLUGINS,
    reports_goals=True,
    command_tools=("bash",),
    context_events={
        **OPENCODE.context_events,
        # 7.4.17 prunes before a request whose payload is too large; its end-of-turn prune is off.
        "prune": ("partly_reported", "kilo_payload_limit_only"),
    },
    compaction_source="opencode_session_compacted",
    context_snapshot=True,
    input_counts="disjoint",
    fork_counts_history=True,
    env_prefix="KILO_",
)

#: xAI's coding agent over ACP, on its owner's own Grok sign-in only.
GROK = RuntimeDefinition(
    name="grok",
    display_name="Grok Build",
    binary="grok",
    fork=False,
    image_version="1.0.92",
    input_counts="inclusive",
    vendor_keys=("XAI_API_KEY",),
)


def _muse_asset(file: str, sha256: str, size: int) -> ReleaseAsset:
    return ReleaseAsset(
        url=(
            "https://lookaside.facebook.com/lookaside/muse/download/"
            f"?channel=muse&version=1.4.25-R9361.1&file={file}"
        ),
        sha256=sha256,
        size=size,
    )


#: Meta's coding agent over ACP, on its owner's own Meta sign-in only. Meta's
#: terms do not let an image carry it, so hosts download it at the digests Meta
#: lists.
MUSE = RuntimeDefinition(
    name="muse",
    display_name="Muse Code",
    binary="muse",
    fork=False,
    publisher="Meta",
    vendor_keys=("META_API_KEY",),
    releases=(
        RuntimeRelease(
            version="1.4.25-R9361.1",
            amd64=_muse_asset(
                "muse-x86-linux",
                "c1b728fb9732503c5e1869e3ad2f2c9bdb5b2638fb4cf398d6e2c46aa6d8f94a",
                468724056,
            ),
            arm64=_muse_asset(
                "muse-aarch64-linux",
                "8fe089115ef137879fca46986d55edf18d5d3ab9cfdb6441c67e9d1807b4108a",
                415897832,
            ),
        ),
    ),
)


def _antigravity_asset(file: str, sha256: str, size: int) -> ReleaseAsset:
    return ReleaseAsset(
        url=(
            f"https://github.com/google-antigravity/antigravity-cli/releases/download/1.5.25/{file}"
        ),
        sha256=sha256,
        size=size,
        member="antigravity",
    )


#: Google's coding agent over ACP, on its owner's own Google sign-in only. It
#: may not be redistributed, so hosts download it at the digests GitHub lists.
#: Its thinking level is a session option apart from the model.
ANTIGRAVITY = RuntimeDefinition(
    name="antigravity",
    display_name="Antigravity",
    reasoning_efforts=("low", "medium", "high", "xhigh"),
    binary="agy",
    fork=False,
    publisher="Google",
    input_counts="disjoint",
    vendor_keys=("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    releases=(
        RuntimeRelease(
            version="1.5.25",
            amd64=_antigravity_asset(
                "agy_cli_linux_x64.tar.gz",
                "1b46028b579c9e14ddff352caa5d921a4e9c6bd81cdfa936ab4c48ec5c217210",
                108905425,
            ),
            arm64=_antigravity_asset(
                "agy_cli_linux_arm64.tar.gz",
                "b0b2245872d8d1663d62567ecb8c58138c92597aca8ebaabcdfa30b03bfb9115",
                99467579,
            ),
        ),
    ),
)

RUNTIME_CATALOG = (CLAUDE_CODE, CODEX, PI, OPENCODE, KILO, GROK, MUSE, ANTIGRAVITY)


def runtime_definition(runtime: str | None) -> RuntimeDefinition | None:
    """The entry of ``runtime``, or ``None`` for an id the catalog does not hold."""
    return next((entry for entry in RUNTIME_CATALOG if entry.name == runtime), None)


def runtimes_with(fact: Callable[[RuntimeDefinition], object]) -> frozenset[str]:
    """The ids of the runtimes whose entry has ``fact``."""
    return frozenset(entry.name for entry in RUNTIME_CATALOG if fact(entry))


def registered_runtimes() -> list[str]:
    """Return the runtime IDs this deployment supports."""
    return sorted(definition.name for definition in RUNTIME_CATALOG)


def runtimes_supporting_mcp() -> list[str]:
    """Return runtime IDs with an isolated platform-mediated MCP path."""
    return sorted(definition.name for definition in RUNTIME_CATALOG if definition.mcp)


def runtime_forks(runtime: str) -> bool:
    """Whether a chat on ``runtime`` can be forked; an unknown runtime cannot."""
    return any(definition.name == runtime and definition.fork for definition in RUNTIME_CATALOG)


def runtime_resumes_interrupted(runtime: str) -> bool:
    """Whether a chat on ``runtime`` goes on after a turn that was cut short."""
    return any(
        definition.name == runtime and definition.resumes_interrupted
        for definition in RUNTIME_CATALOG
    )


def downloadable_runtimes() -> dict[str, RuntimeDefinition]:
    """Runtimes an admin can update from the Settings page, keyed by runtime ID."""
    return {
        definition.name: definition
        for definition in RUNTIME_CATALOG
        if definition.npm_package or definition.releases
    }


def release_runtimes() -> dict[str, RuntimeDefinition]:
    """Runtimes only the vendor's own pinned releases provide: no image carries them."""
    return {definition.name: definition for definition in RUNTIME_CATALOG if definition.releases}


def runtime_release(runtime: str, version: str) -> RuntimeRelease | None:
    """The pinned release of ``runtime`` at ``version``, if the catalog lists one."""
    definition = release_runtimes().get(runtime)
    if definition is None:
        return None
    return next((release for release in definition.releases if release.version == version), None)


def runtime_reasoning_efforts() -> dict[str, list[str]]:
    """Return verified effort levels in each runtime's ordered vocabulary."""
    return {
        definition.name: list(definition.reasoning_efforts)
        for definition in RUNTIME_CATALOG
        if definition.reasoning_efforts
    }
