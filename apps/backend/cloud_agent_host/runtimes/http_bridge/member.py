"""An OpenCode/Kilo member's private XDG home, its launch steps, and its server locks."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.member_setup.member_homes import (
    PRIVATE_MEMBER_HOME_PROLOGUE,
    member_state_dir,
)
from cloud_agent_host.member_setup.other_plugins import install_other_runtime_plugins
from cloud_agent_host.runtimes.http_bridge.kilo_mcp import (
    KILO_MCP_VERSION,
    ensure_kilo_runtime_once,
)
from cloud_agent_host.runtimes.member_launch import MemberLaunch

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands
    from cloud_agent_host.resident_transport import ResidentLaunch


class HttpBridgeMember(MemberLaunch):
    """OpenCode's steps, which Kilo shares: the live bridge, npm plugins, wrapper instructions."""

    always_uses_mcp_helpers = True

    def __init__(self, runtime_id: str) -> None:
        self.runtime_id = runtime_id

    @override
    def member_state_argv(
        self, manager: ChatSandboxManager, launch: ResidentLaunch, state_dir: str
    ) -> tuple[str, ...]:
        script = (
            'set -eu; target="$1"; runtime="$2"; trusted="$3"; '
            'marker="$target/.freeinference-member-state-v1"; '
            + PRIVATE_MEMBER_HOME_PROLOGUE
            + 'if test ! -e "$marker"; then '
            '  rm -rf -- "$target/$runtime/state/$runtime/locks"; '
            '  : > "$marker"; '
            "fi"
        )
        trusted = str(manager.backend.uid)
        return ("/bin/sh", "-c", script, "sh", state_dir, self.runtime_id, trusted)

    @override
    def install_plugins(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        *,
        state_dir: str,
        env: dict[str, str],
    ) -> dict[str, str]:
        return install_other_runtime_plugins(
            manager,
            spec,
            runtime_id=launch.runtime_id,
            plugins=launch.plugins,
            env=env,
            slot_id=launch.slot_id,
        )

    @override
    def place_instructions(
        self, argv: list[str], env: dict[str, str], instructions: str
    ) -> tuple[list[str], dict[str, str]]:
        """The config's ``instructions`` file list, which the image's wrapper writes."""
        return argv, {**env, f"{self.runtime_id.upper()}_FREEINFERENCE_INSTRUCTIONS": instructions}

    @override
    def release_fork_source(
        self, manager: ChatSandboxManager, spec: ChatSandboxSpec, launch: ResidentLaunch
    ) -> None:
        clear_member_locks(manager, spec, launch)


class KiloMember(HttpBridgeMember):
    """Kilo's steps: OpenCode's, and the deployment's isolated Kilo MCP runtime."""

    def __init__(self) -> None:
        super().__init__("kilo")

    @override
    def install_helpers(
        self,
        commands: SandboxCommands,
        spec: ChatSandboxSpec,
        *,
        runtime_id: str,
        runtime_version: str | None,
        mcp_server_ids: tuple[str, ...],
        mcp_base_url: str,
    ) -> None:
        super().install_helpers(
            commands,
            spec,
            runtime_id=runtime_id,
            runtime_version=runtime_version,
            mcp_server_ids=mcp_server_ids,
            mcp_base_url=mcp_base_url,
        )
        ensure_kilo_runtime_once(commands, spec, runtime_version or KILO_MCP_VERSION)


def clear_member_locks(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    launch: ResidentLaunch,
) -> None:
    """Remove the server lock a closed OpenCode/Kilo process leaves in its XDG state.

    A lock naming the dead PID must not meet the process that replaces it after a Fork.
    """
    runtime_id = launch.runtime_id
    result = manager.exec_capture(
        spec,
        [
            "/bin/sh",
            "-c",
            'set -eu; state="$1"; runtime="$2"; rm -rf -- "$state/$runtime/state/$runtime/locks"',
            "sh",
            member_state_dir(launch),
            runtime_id,
        ],
        workdir="/",
        timeout_s=120,
        user_uid=MEMBER_UID_BASE + launch.slot_id,
        user_gid=manager.backend.gid,
    )
    if result.returncode != 0:
        raise DriverError(
            f"{runtime_id} stale member locks could not be cleared: "
            + result.stderr.decode("utf-8", "replace")[-300:]
        )


OPENCODE_LAUNCH = HttpBridgeMember("opencode")
KILO_LAUNCH = KiloMember()
