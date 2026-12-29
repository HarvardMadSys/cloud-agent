"""What one CLI adds to a member's launch, beyond what every CLI shares.

Each CLI package's ``member`` module defines one :class:`MemberLaunch`. The transport
factory (:mod:`cloud_agent_host.resident_transport`) calls these hooks and never branches
on the runtime itself. The defaults are a CLI with nothing of its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from cloud_agent_host.drivers import DriverError
from cloud_agent_host.member_setup.mcp_helpers import install_mcp_helpers_once
from cloud_agent_host.member_setup.runtime_install import ensure_downloaded_runtime_once
from cloud_agent_host.platform_instructions import platform_instructions

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.drivers import DialectRuntime
    from cloud_agent_host.launch.facet import PrepareContext
    from cloud_agent_host.launch.runtime import RuntimeFacet
    from cloud_agent_host.member_setup.member_preparation import MemberPreparation
    from cloud_agent_host.resident_transport import ResidentLaunch, ResidentTransport
    from cloud_agent_shared.fork_prompt import ForkPrompt
    from cloud_agent_shared.interrupted_runs import NumberedTurns


class MemberLaunch:
    """One CLI's own steps in a member's launch."""

    #: Whether the slot is reaped before the member's state is prepared even when the
    #: launch installs no plugins: the member's own UID writes its config, which an
    #: earlier process must not race.
    reaps_before_preparation: ClassVar[bool] = False
    #: Whether the CLI needs its MCP helpers on every launch, MCP or not.
    always_uses_mcp_helpers: ClassVar[bool] = False
    #: Whether a native fork moves the live process itself onto the child, so the source is
    #: closed before the files the fork wrote are shared.
    fork_moves_process: ClassVar[bool] = False
    #: Whether the launch gives the CLI the hooks that mark each tool call's boundaries, so a
    #: turn outside Kata reads the marks back from the sandbox's file.
    marks_tool_calls: ClassVar[bool] = False

    def prepare_member(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        batch: MemberPreparation,
    ) -> None:
        """Queue the member's own config on ``batch``. Nothing by default."""
        return

    def member_state_argv(
        self, manager: ChatSandboxManager, launch: ResidentLaunch, state_dir: str
    ) -> tuple[str, ...]:
        """The member command that creates its private provider home."""
        raise DriverError(f"runtime {launch.runtime_id!r} has no private member home")

    def prepare_history(
        self,
        manager: ChatSandboxManager,
        launch: ResidentLaunch,
        state_dir: str,
        batch: MemberPreparation,
    ) -> None:
        """Queue what the history in ``state_dir`` needs before this launch reads it.

        It runs once the member's earlier processes have ended. Nothing by default.
        """
        return

    def install_helpers(self, context: PrepareContext, runtime: RuntimeFacet) -> None:
        """Install the selected runtime and its trusted adapters.

        The MCP helpers replace the ones a retained container's image shipped.
        """
        if runtime.runtime_version:
            ensure_downloaded_runtime_once(
                context.commands, context.spec, runtime.runtime_id, runtime.runtime_version
            )
        if runtime.mcp_server_ids or self.always_uses_mcp_helpers:
            install_mcp_helpers_once(context.commands, context.spec, runtime.runtime_id)

    def install_plugins(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        *,
        state_dir: str,
        env: dict[str, str],
    ) -> dict[str, str]:
        """Install the launch's plugins; return what the CLI's environment gains."""
        return {}

    def platform_instructions(self, launch: ResidentLaunch) -> str:
        """The platform's instructions for this member, asking for the co-author trailer."""
        return platform_instructions(launch, coauthor_trailer=True)

    def with_platform_instructions(
        self, argv: list[str], env: dict[str, str], instructions: str
    ) -> tuple[list[str], dict[str, str]]:
        """Hand ``instructions`` to the CLI the way it takes extra system instructions."""
        if not instructions:
            return argv, env
        return self.place_instructions(argv, env, instructions)

    def place_instructions(
        self, argv: list[str], env: dict[str, str], instructions: str
    ) -> tuple[list[str], dict[str, str]]:
        """Where this CLI takes ``instructions``. A CLI that takes none is left as it was."""
        return argv, env

    def tool_hook_settings(self, launch: ResidentLaunch) -> dict[str, dict[str, str]]:
        """Settings the CLI's tool-hook merge adds to the platform's hooks."""
        return {}

    def config_dir(self, launch: ResidentLaunch) -> str | None:
        """The member-private config directory the CLI is started with, if it has one."""
        return None

    def prepare_fork(self, manager: ChatSandboxManager, spec: ChatSandboxSpec) -> None:
        """Do what can fail before the fork is journaled. Nothing by default."""
        return

    def fork_baseline(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        *,
        source_id: str,
    ) -> set[str] | None:
        """The source's children before a fork, journaled so a lost one can be found.

        ``None`` for a CLI whose lost fork cannot be found.
        """
        return None

    def recover_preparing_fork(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        *,
        journal: dict[str, object],
        source_id: str,
    ) -> tuple[set[str], str]:
        """Pick up a fork a crash left preparing: its baseline and any child found."""
        # A child may have been persisted just before the crash, and retrying would make a
        # second hidden one: fail closed for the saga reconciler.
        raise DriverError("native fork has an ambiguous preparing journal")

    def fork_child(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        source: ResidentTransport[DialectRuntime],
        *,
        operation_id: str,
        source_id: str,
        source_native_turn_no: int,
        numbered: NumberedTurns | None,
        prompt: ForkPrompt | None,
        baseline: set[str] | None,
    ) -> str:
        """Ask the CLI for the fork's child session; return its id. By default, the live session.

        ``numbered`` is what the source's history is compared with to find the turn, or None if the
        control plane does not ask for it. ``prompt`` is the turn's, for an agent whose history is
        searched for it.
        """
        fork = getattr(source.session, "fork_native", None)
        if fork is None:
            raise DriverError(f"runtime {source.launch.runtime_id!r} has no live native fork")
        return str(
            fork(
                source_session_id=source_id,
                operation_id=operation_id,
                source_native_turn_no=source_native_turn_no,
                numbered=numbered,
            )
            or ""
        )

    def release_fork_source(
        self, manager: ChatSandboxManager, spec: ChatSandboxSpec, launch: ResidentLaunch
    ) -> None:
        """Clear what the closed fork source left in its private home. Nothing by default."""
        return


def append_system_prompt(
    argv: list[str], env: dict[str, str], instructions: str
) -> tuple[list[str], dict[str, str]]:
    """``--append-system-prompt``, appended last so a resident session's slots stay put."""
    return [*argv, "--append-system-prompt", instructions], env
