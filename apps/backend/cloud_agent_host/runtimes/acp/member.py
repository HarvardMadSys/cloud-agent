"""The launch steps of a member whose agent runs over ACP: Grok Build, Muse Code, Antigravity.

Each agent has a home of its own under the member's private home, one per chat. The login is
never in it: that is kept on the member's tmpfs (:mod:`cloud_agent_host.subscription_sign_in`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from cloud_agent_host.container.chat_sandbox_models import (
    antigravity_member_home,
    grok_member_home,
    muse_member_home,
)
from cloud_agent_host.member_setup.member_homes import prepare_member_cli_home
from cloud_agent_host.runtimes.member_launch import MemberLaunch

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.member_setup.member_preparation import MemberPreparation
    from cloud_agent_host.resident_transport import ResidentLaunch


class AcpMember(MemberLaunch):
    """An ACP agent's steps: its private home, prepared by its own UID before it starts."""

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
        prepare_member_cli_home(
            manager,
            spec,
            launch,
            home=self._home(launch.slot_id, launch.thread_id),
            what=f"{self._agent}'s member home",
            batch=batch,
        )

    @override
    def config_dir(self, launch: ResidentLaunch) -> str | None:
        return self._home(launch.slot_id, launch.thread_id)


GROK_LAUNCH = AcpMember("Grok Build", grok_member_home)
MUSE_LAUNCH = AcpMember("Muse Code", muse_member_home)
ANTIGRAVITY_LAUNCH = AcpMember("Antigravity", antigravity_member_home)
