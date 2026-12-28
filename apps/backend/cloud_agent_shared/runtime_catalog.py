"""Runtime ids, MCP support and reasoning-effort levels, as declarations hosts' adapters consume."""

from __future__ import annotations

import re
from dataclasses import dataclass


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
    mcp: bool = False
    reasoning_efforts: tuple[str, ...] = ()
    npm_package: str = ""
    binary: str = ""
    fork: bool = True
    releases: tuple[RuntimeRelease, ...] = ()
    publisher: str = ""
    reset_commands: tuple[str, ...] = ()
    resumes_interrupted: bool = False

    def resets_session(self, message: str) -> bool:
        """Whether the CLI would run ``message`` as one of its ``reset_commands``.

        It does when the command opens the message, alone or before white space.
        """
        command = re.match(r"/([a-z]+)(?=[\s\ufeff]|\Z)", message)
        return command is not None and command[1] in self.reset_commands


CLAUDE_CODE = RuntimeDefinition(
    name="claude-code",
    mcp=True,
    reasoning_efforts=("low", "medium", "high", "xhigh", "max"),
    npm_package="@anthropic-ai/claude-code",
    binary="claude",
    reset_commands=("clear", "new", "reset"),
    resumes_interrupted=True,
)
CODEX = RuntimeDefinition(
    name="codex",
    mcp=True,
    reasoning_efforts=("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    npm_package="@openai/codex",
    binary="codex",
    resumes_interrupted=True,
)
#: The image's 0.73.1 is the last release under the old name,
#: ``@mariozechner/pi-coding-agent``; updates come from this package.
PI = RuntimeDefinition(
    name="pi",
    mcp=True,
    reasoning_efforts=("minimal", "low", "medium", "high"),
    npm_package="@earendil-works/pi-coding-agent",
    binary="pi",
    resumes_interrupted=True,
)
OPENCODE = RuntimeDefinition(
    name="opencode",
    mcp=True,
    reasoning_efforts=("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    npm_package="opencode-ai",
    binary="opencode",
    resumes_interrupted=True,
)
KILO = RuntimeDefinition(
    name="kilo",
    mcp=True,
    reasoning_efforts=("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    resumes_interrupted=True,
)

#: xAI's coding agent over ACP, on its owner's own Grok sign-in only.
GROK = RuntimeDefinition(name="grok", binary="grok", fork=False)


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
    binary="muse",
    fork=False,
    publisher="Meta",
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
    reasoning_efforts=("low", "medium", "high", "xhigh"),
    binary="agy",
    fork=False,
    publisher="Google",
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
