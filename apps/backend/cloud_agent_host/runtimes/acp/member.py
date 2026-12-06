"""The launch steps of a member whose agent runs over ACP: Grok Build, Muse Code, Antigravity.

Each agent has a home of its own under the member's private home, one per
chat, as Claude Code keeps its config dir. Grok Build and Muse Code keep their
sessions and settings there, so a later process of the same chat resumes its
session from it (Grok Build's ``GROK_HOME``, Muse Code's ``XDG_DATA_HOME``);
Antigravity keeps only its cache there (``XDG_CACHE_HOME``), and its sessions
with its login. The login is never in that home: it is kept on the member's
tmpfs (:mod:`cloud_agent_host.subscription_sign_in`).
Each takes the platform's instructions through its live protocol
(:mod:`cloud_agent_host.runtimes.acp.session`), not in its argv. No plugins
and no MCP relay yet.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent_host.container.chat_sandbox import (
    MEMBER_UID_BASE,
    antigravity_member_home,
    grok_member_home,
    muse_member_home,
)
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.member_setup.member_preparation import MemberStep, run_member_steps
from cloud_agent_host.runtimes.member_launch import MemberLaunch

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.member_setup.member_preparation import MemberPreparation
    from cloud_agent_host.resident_transport import ResidentLaunch

# Run as the member with its chat's agent home. The member's own home is
# image-created and must be its UID's alone; the agent homes beneath it are
# created private, and one that is not the member's own (a link, another
# owner) is refused rather than used.
_PREPARE_HOME = (
    "import os, pathlib, stat, sys\n"
    "home = pathlib.Path(sys.argv[1])\n"
    "uid = os.getuid()\n"
    "member = home.parent.parent\n"
    "info = member.lstat()\n"
    "if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:\n"
    "    raise RuntimeError('member home is not private')\n"
    "member.chmod(0o700)\n"
    "os.umask(0o077)\n"
    "for path in (home.parent, home):\n"
    "    path.mkdir(exist_ok=True)\n"
    "    info = path.lstat()\n"
    "    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:\n"
    "        raise RuntimeError('agent home is not member-owned')\n"
    "    path.chmod(0o700)\n"
)


def prepare_agent_home(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    launch: ResidentLaunch,
    *,
    home: str,
    agent: str,
    batch: MemberPreparation | None = None,
) -> None:
    """Create this chat's private agent ``home`` as its member, queued on ``batch`` if given."""
    step = MemberStep(
        ("python3", "-I", "-c", _PREPARE_HOME, home),
        timeout_s=30,
        failure=lambda stderr: DriverError(
            f"{agent}'s member home could not be prepared: "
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


class AcpMember(MemberLaunch):
    """An ACP agent's steps: its private home, prepared by its own UID before it starts."""

    # The home is written by the member's UID, which an earlier process of
    # the slot must not race.
    reaps_before_preparation = True

    def __init__(self, agent: str, home: Callable[[int, str], str]) -> None:
        """The agent, as people name it, and where a member's chat keeps its home."""
        self._agent = agent
        self._home = home

    @override
    def prepare_member(
        self,
        manager: ChatSandboxManager,
        spec: ChatSandboxSpec,
        launch: ResidentLaunch,
        batch: MemberPreparation,
    ) -> None:
        prepare_agent_home(
            manager,
            spec,
            launch,
            home=self._home(launch.slot_id, launch.thread_id),
            agent=self._agent,
            batch=batch,
        )

    @override
    def config_dir(self, launch: ResidentLaunch) -> str | None:
        return self._home(launch.slot_id, launch.thread_id)


#: Grok Build's steps in a member's launch.
GROK_LAUNCH = AcpMember("Grok Build", grok_member_home)
#: Muse Code's steps in a member's launch.
MUSE_LAUNCH = AcpMember("Muse Code", muse_member_home)
#: Antigravity's steps in a member's launch.
ANTIGRAVITY_LAUNCH = AcpMember("Antigravity", antigravity_member_home)
