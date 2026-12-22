"""A missing shared container is lost to every member, whichever read finds it.

The container is shared, so a member's status read that finds it gone records
what a listing records: the whole group lost it, and a same-name replacement
is never admitted.
"""

from __future__ import annotations

import pytest
from tests.unit.test_shared_session_supervisor import _Manager, _members, _spec

from cloud_agent_host.container.chat_sandbox import RetainedChatLost
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor


@pytest.mark.parametrize("read", ["status", "list_for_thread"])
def test_a_missing_container_is_lost_to_the_whole_group(read: str) -> None:
    manager = _Manager()
    supervisor = SharedChatSessionSupervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    manager.items.pop(_spec().container_name)

    with pytest.raises(RetainedChatLost, match="container is missing"):
        getattr(supervisor, read)("athr_peer")

    group = supervisor.state.members["athr_source"]
    assert group.life.container_lost is True
    assert {member.context_status for member in group.members.values()} == {"lost"}
    assert {member.resident_state for member in group.members.values()} == {"lost"}
    assert manager.stop_count == 0
