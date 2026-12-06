"""A Grok Build member's launch steps.

Grok Build keeps its sessions and settings in a home of its own (``GROK_HOME``)
under the member's private home, one per chat, as Claude Code keeps its config
dir: a later process of the same chat resumes its session from there. Its
login is never in that home: it is kept on the member's tmpfs
(:mod:`cloud_agent_host.subscription_sign_in`). Grok Build takes the platform's
instructions through its live protocol (``_meta.rules`` on ``session/new``,
see :mod:`cloud_agent_host.runtimes.acp.session`), not in its argv. No plugins
and no MCP relay yet.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent_host.container.chat_sandbox import MEMBER_UID_BASE, grok_member_home
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.member_setup.member_preparation import MemberStep, run_member_steps
from cloud_agent_host.runtimes.member_launch import MemberLaunch

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.member_setup.member_preparation import MemberPreparation
    from cloud_agent_host.resident_transport import ResidentLaunch

# Run as the member with its chat's Grok home. The member's own home is
# image-created and must be its UID's alone; the Grok homes beneath it are
# created private, and one that is not the member's own (a link, another
# owner) is refused rather than used.
_PREPARE_HOME = (
    "import os, pathlib, stat, sys\n"
    "home = pathlib.Path(sys.argv[1])\n"
    "uid = os.getuid()\n"
    "member = home.parent.parent\n"
    "info = member.lstat()\n"
    "if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:\n"
    "    raise RuntimeError('Grok member home is not private')\n"
    "member.chmod(0o700)\n"
    "os.umask(0o077)\n"
    "for path in (home.parent, home):\n"
    "    path.mkdir(exist_ok=True)\n"
    "    info = path.lstat()\n"
    "    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:\n"
    "        raise RuntimeError('Grok home is not member-owned')\n"
    "    path.chmod(0o700)\n"
)


def prepare_grok_home(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    launch: ResidentLaunch,
    batch: MemberPreparation | None = None,
) -> None:
    """Create this chat's private Grok home as its member, queued on ``batch`` if given."""
    step = MemberStep(
        (
            "python3",
            "-I",
            "-c",
            _PREPARE_HOME,
            grok_member_home(launch.slot_id, launch.thread_id),
        ),
        timeout_s=30,
        failure=lambda stderr: DriverError(
            "Grok Build's member home could not be prepared: "
            + stderr.decode("utf-8", "replace")[-300:]
        ),
    )
    run_member_steps(
        manager,
        spec,
        step,
        user_uid=MEMBER_UID_BASE + launch.slot_id,
        user_gid=manager.backend.gid,
        batch=batch,
    )


class GrokMember(MemberLaunch):
    """Grok Build's steps: its private home, prepared by its own UID before it starts."""

    # The home is written by the member's UID, which an earlier process of
    # the slot must not race.
    reaps_before_preparation = True

    @override
    def prepare_member(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        batch: MemberPreparation,
    ) -> None:
        prepare_grok_home(manager, spec, launch, batch)

    @override
    def config_dir(self, launch: ResidentLaunch) -> str | None:
        return grok_member_home(launch.slot_id, launch.thread_id)


#: Grok Build's steps in a member's launch.
LAUNCH = GrokMember()
