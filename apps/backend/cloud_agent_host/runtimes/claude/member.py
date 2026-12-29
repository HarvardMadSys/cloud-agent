"""A Claude member's private config, its launch steps, and its native Fork."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR, MEMBER_UID_BASE
from cloud_agent_host.container.chat_sandbox_models import (
    CLAUDE_SHARED_PROJECTS_DIR,
    claude_member_config_dir,
)
from cloud_agent_host.container.sandbox import SANDBOX_PATH
from cloud_agent_host.driver_errors import ForkPointUnknown
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.guest_json import load_guest_json
from cloud_agent_host.member_setup.member_homes import prepare_member_cli_home
from cloud_agent_host.platform_instructions import platform_instructions
from cloud_agent_host.runtimes.claude.plugins import install_claude_plugins
from cloud_agent_host.runtimes.member_launch import MemberLaunch, append_system_prompt

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.drivers import DialectRuntime
    from cloud_agent_host.member_setup.member_preparation import MemberPreparation
    from cloud_agent_host.resident_transport import ResidentLaunch, ResidentTransport
    from cloud_agent_shared.fork_prompt import ForkPrompt

#: Continues the config's preparation: links the group's shared native history into it.
_LINK_PROJECTS = """\
shared = pathlib.Path(sys.argv[2])
for path in (shared.parent, shared):
    path.mkdir(mode=0o2770, exist_ok=True)
    if not stat.S_ISDIR(path.lstat().st_mode):
        raise RuntimeError('Claude history path is not a directory')
    if path.stat().st_uid == uid:
        path.chmod(0o2770)
projects = home / 'projects'
try:
    projects.symlink_to(shared, target_is_directory=True)
except FileExistsError:
    if not projects.is_symlink() or os.readlink(projects) != str(shared):
        raise RuntimeError('Claude member history link is invalid')
"""


class ClaudeMember(MemberLaunch):
    """Claude Code's steps: its private config, plugins, prompt, attribution and Fork."""

    reaps_before_preparation = True
    marks_tool_calls = True

    @override
    def prepare_member(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        batch: MemberPreparation,
    ) -> None:
        prepare_member_state(manager, spec, launch, batch)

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
        install_claude_plugins(
            manager,
            spec,
            launch.plugins,
            config_dir=claude_member_config_dir(launch.slot_id, launch.thread_id),
            env=env,
            slot_id=launch.slot_id,
        )
        return {}

    @override
    def platform_instructions(self, launch: ResidentLaunch) -> str:
        # Claude Code adds the trailer itself, from its ``attribution`` setting.
        return platform_instructions(launch, coauthor_trailer=False)

    @override
    def place_instructions(
        self, argv: list[str], env: dict[str, str], instructions: str
    ) -> tuple[list[str], dict[str, str]]:
        return append_system_prompt(argv, env, instructions)

    @override
    def tool_hook_settings(self, launch: ResidentLaunch) -> dict[str, dict[str, str]]:
        if not launch.git_coauthor:
            return {}
        return {"attribution": {"commit": f"Co-Authored-By: {launch.git_coauthor}", "pr": ""}}

    @override
    def config_dir(self, launch: ResidentLaunch) -> str | None:
        return claude_member_config_dir(launch.slot_id, launch.thread_id)

    @override
    def prepare_fork(self, manager: ChatSandboxManager, spec: ChatSandboxSpec) -> None:
        # A chat keeps its container, and its image's helper, through every release.
        manager.ensure_fork_helper(spec)

    @override
    def fork_child(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        source: ResidentTransport[DialectRuntime],
        *,
        operation_id: str,
        source_id: str,
        source_native_turn_no: int,
        latest_native_turn_no: int | None,
        prompt: ForkPrompt | None,
        baseline: set[str] | None,
    ) -> str:
        # Claude's result can precede the asynchronous transcript write: EOF and reap the
        # settled source before the helper reads its historical boundary.
        source.close()
        return fork_session(
            manager,
            spec,
            source_id,
            source.launch,
            source_native_turn_no,
            latest_native_turn_no,
            prompt,
        )


def prepare_member_state(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    launch: ResidentLaunch,
    batch: MemberPreparation | None = None,
) -> None:
    """Create the member's private config, sharing only the group's native history.

    That history holds no credential. The shared Claude root's settings, environment
    overrides and process registry are never imported.
    """
    prepare_member_cli_home(
        manager,
        spec,
        launch,
        home=claude_member_config_dir(launch.slot_id, launch.thread_id),
        what="Claude member state",
        batch=batch,
        script=_LINK_PROJECTS,
        args=(CLAUDE_SHARED_PROJECTS_DIR,),
    )


#: How the fork helper ends when the history does not tell where the turn is.
_FORK_POINT_UNKNOWN = 3


def fork_session(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    source_id: str,
    source_launch: ResidentLaunch,
    source_native_turn_no: int,
    latest_native_turn_no: int | None = None,
    prompt: ForkPrompt | None = None,
) -> str:
    """Write a child of ``source_id`` at its turn, as the source member; return its id."""
    uid = MEMBER_UID_BASE + source_launch.slot_id
    result = manager.exec_capture(
        spec,
        [
            "claude-session-fork",
            source_id,
            str(source_native_turn_no),
            *([] if latest_native_turn_no is None else [str(latest_native_turn_no)]),
            *([] if latest_native_turn_no is None or prompt is None else map(str, prompt)),
        ],
        env={
            "HOME": f"/home/agent-member-{source_launch.slot_id}",
            "CLAUDE_CONFIG_DIR": claude_member_config_dir(
                source_launch.slot_id, source_launch.thread_id
            ),
            "PATH": SANDBOX_PATH,
            # Its interpreter is the image's Claude SDK venv, into which nothing in the
            # member's home may load.
            "PYTHONNOUSERSITE": "1",
        },
        workdir=CHAT_WORKDIR,
        timeout_s=60,
        user_uid=uid,
        user_gid=manager.backend.gid,
    )
    if result.returncode == _FORK_POINT_UNKNOWN:
        raise ForkPointUnknown
    if result.returncode != 0:
        raise DriverError(
            "Claude native fork failed: " + result.stderr.decode("utf-8", "replace")[:500]
        )
    try:
        receipt = load_guest_json(result.stdout.decode("utf-8"))
    except ValueError as exc:
        raise DriverError("Claude native fork returned invalid JSON") from exc
    if not isinstance(receipt, dict) or receipt.get("source_session_id") != source_id:
        raise DriverError("Claude native fork returned the wrong source session")
    return str(receipt.get("session_id") or "")


LAUNCH = ClaudeMember()
