"""Runtime discovery vocabulary shared by admission and host adapters.

This catalog declares runtime IDs, mediated MCP support, and reasoning-effort
levels in each CLI's vocabulary. It contains no command builders, output
parsers, or host imports. The host adapters consume these declarations, and
contract tests check the catalog against the adapters actually registered.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ReleaseAsset:
    """One architecture's file of a vendor release: the executable, or a tarball holding it.

    ``size`` bounds the download, and ``sha256`` is the digest the vendor
    published for it; a host keeps nothing that does not match. ``member`` is
    empty when the file is the executable itself, and otherwise names the
    executable inside the file, a gzip-compressed tarball: the only member a
    host takes out of it, once the tarball's digest matches.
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

    Efforts are ordered weakest to strongest. An empty tuple means the CLI
    cannot express an effort, so callers omit that control entirely.

    ``npm_package`` and ``binary`` name what a host downloads when an admin
    updates this agent from the Settings page, and the executable that package
    puts in ``bin/``. An empty package means the runtime cannot be updated that
    way: Kilo runs a build carrying a reviewed isolation patch, which the
    package on npm does not have, and Grok Build is a release binary the
    image pins by digest rather than a package.

    ``releases`` are the vendor's own builds of a CLI that no image may carry,
    newest first, each pinned by digest: a host downloads one only when an
    admin installs or updates the agent from the Settings page, and offers no
    version of it before then. ``publisher`` names who publishes them.

    ``fork`` is whether a chat on this runtime can be forked at a turn. Every
    runtime could until Grok Build, Muse Code and Antigravity, whose live
    protocol (ACP) has no fork: their chats offer no Fork, and the control
    plane refuses one.
    """

    name: str
    mcp: bool = False
    reasoning_efforts: tuple[str, ...] = ()
    npm_package: str = ""
    binary: str = ""
    fork: bool = True
    releases: tuple[RuntimeRelease, ...] = ()
    publisher: str = ""


CLAUDE_CODE = RuntimeDefinition(
    name="claude-code",
    mcp=True,
    reasoning_efforts=("low", "medium", "high", "xhigh", "max"),
    npm_package="@anthropic-ai/claude-code",
    binary="claude",
)
CODEX = RuntimeDefinition(
    name="codex",
    mcp=True,
    reasoning_efforts=("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    npm_package="@openai/codex",
    binary="codex",
)
#: pi moved to ``@earendil-works/pi-coding-agent`` in May 2026 and deprecated
#: every ``@mariozechner/pi-coding-agent`` release; 0.73.1 was the last there.
#: Updates come from the new package. The image's default is still 0.73.1 from
#: the old name until its pin moves, so it stays available to roll back to.
PI = RuntimeDefinition(
    name="pi",
    mcp=True,
    reasoning_efforts=("minimal", "low", "medium", "high"),
    npm_package="@earendil-works/pi-coding-agent",
    binary="pi",
)
OPENCODE = RuntimeDefinition(
    name="opencode",
    mcp=True,
    reasoning_efforts=("none", "minimal", "low", "medium", "high", "xhigh", "max"),
    npm_package="opencode-ai",
    binary="opencode",
)
KILO = RuntimeDefinition(
    name="kilo",
    mcp=True,
    reasoning_efforts=("none", "minimal", "low", "medium", "high", "xhigh", "max"),
)

#: Grok Build, xAI's coding agent, over its Agent Client Protocol mode. It runs
#: on its owner's own Grok sign-in only (``cloud_agent_shared.subscriptions``):
#: no model connection, no MCP relay and no reasoning control yet.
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


#: Muse Code, Meta's coding agent, over its Agent Client Protocol mode. It runs
#: on its owner's own Meta sign-in only, as Grok Build does on Grok's. Meta's
#: terms do not let an image carry it, so a host downloads Meta's own release,
#: at the digests Meta's release manifest lists, once an admin installs it.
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


#: Antigravity, Google's coding agent (``agy``), over its Agent Client Protocol
#: mode. It runs on its owner's own Google sign-in only, as Muse Code does on
#: Meta's. Its repository grants no license to redistribute it, so no image
#: carries it either: a host downloads Google's own release, a tarball holding
#: the one executable, at the digests GitHub lists for its assets. Its ACP
#: session takes a thinking level apart from the model, in an option of its own:
#: Low, Medium, High and Extra (``xhigh``, as its CLI names it) for the Gemini
#: models it offers (Google's model docs and ACP guide, 2026-12-06).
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


def downloadable_runtimes() -> dict[str, RuntimeDefinition]:
    """Runtimes an admin can update from the Settings page, keyed by runtime ID.

    From npm, or from the vendor's own pinned releases.
    """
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
