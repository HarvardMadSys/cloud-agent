"""The guest observer of each retained Kata container: one per guest, never shared.

Its helper is a singleton inside each guest, so starting or rotating it waits
for that guest's open cursors -- rotation only ever happens with no turn
observed -- while another container's guest never waits on it.
"""

from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest
from tests.unit.test_chat_sandbox import _plain_group_network, _spec  # noqa: F401 - autouse fixture

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import KATA_RUNTIME, ContainerBackend
from cloud_agent_host.observe.guest_observer import (
    GUEST_OBSERVER_ROTATE_BYTES,
    GuestObservation,
    GuestObserverCursor,
)


def test_retained_guest_journal_rotates_only_without_active_turns(monkeypatch):
    manager = ChatSandboxManager(ContainerBackend(image="registry/agent:1", runtime=KATA_RUNTIME))

    class Controller:
        def __init__(self):
            self.pid = 91
            self.size = 0
            self.starts = 0
            self.idle_begins: list[bool] = []

        def start(self):
            self.starts += 1
            self.pid += 1
            self.size = 0

        def begin(
            self,
            *,
            user_uid,
            idle=True,
            measurement_id=None,
        ):
            self.idle_begins.append(idle)
            # As the real controller decides on its opening read.
            if idle and self.size >= GUEST_OBSERVER_ROTATE_BYTES:
                self.start()
            return GuestObserverCursor(
                uid=user_uid,
                observer_pid=self.pid,
                offset=self.size,
                available=True,
                measurement_id=measurement_id,
            )

        def finish(self, _cursor):
            return GuestObservation(
                source="kata-guest-ebpf-v1",
                complete=True,
                lost_events=0,
                truncated=False,
            )

    controller = Controller()
    monkeypatch.setattr(manager, "_guest_observer_controller", lambda _spec: controller)

    first = manager.begin_guest_observation(_spec(), user_uid=MEMBER_UID_BASE)
    controller.size = GUEST_OBSERVER_ROTATE_BYTES
    second = manager.begin_guest_observation(_spec(), user_uid=MEMBER_UID_BASE + 1)
    assert controller.starts == 0

    manager.finish_guest_observation(_spec(), first)
    manager.finish_guest_observation(_spec(), second)
    third = manager.begin_guest_observation(_spec(), user_uid=MEMBER_UID_BASE)

    assert controller.starts == 1
    assert controller.idle_begins == [True, False, True]
    assert third.observer_pid == 92


def test_a_drained_cursor_is_released_only_after_its_caller_read_the_rest(monkeypatch):
    """Until then a sibling's begin must not rotate the journal, and a failed read releases too."""
    manager = ChatSandboxManager(ContainerBackend(image="registry/agent:1", runtime=KATA_RUNTIME))
    drained = GuestObservation.unavailable("observer stopped")
    idle_begins: list[bool] = []

    class Controller:
        def begin(self, *, user_uid, idle=True, measurement_id=None):
            idle_begins.append(idle)
            return GuestObserverCursor(uid=user_uid, observer_pid=91, available=idle)

        def finish(self, _cursor):
            return drained

    monkeypatch.setattr(manager, "_guest_observer_controller", lambda _spec: Controller())
    seen: list[GuestObservation] = []

    def read_rest(observation):
        seen.append(observation)
        manager.begin_guest_observation(_spec(), user_uid=MEMBER_UID_BASE + 1)
        raise RuntimeError("no answer")

    cursor = manager.begin_guest_observation(_spec(), user_uid=MEMBER_UID_BASE)
    with pytest.raises(RuntimeError, match="no answer"):
        manager.finish_guest_observation(_spec(), cursor, before_release=read_rest)
    manager.begin_guest_observation(_spec(), user_uid=MEMBER_UID_BASE)

    assert seen == [drained]
    assert idle_begins == [True, False, True]


def test_one_containers_observer_begin_never_waits_for_anothers(monkeypatch):
    """Each guest's observer lifecycle is serialized, and only that guest's."""
    manager = ChatSandboxManager(ContainerBackend(image="registry/agent:1", runtime=KATA_RUNTIME))
    held = replace(_spec(), thread_id="athr_held", sandbox_id="asbx_held")
    other = replace(_spec(), thread_id="athr_other", sandbox_id="asbx_other")
    held_inside = threading.Event()
    sibling_calling = threading.Event()
    other_done = threading.Event()
    release = threading.Event()
    guard = threading.Lock()
    inside: dict[str, int] = {}
    most: dict[str, int] = {}

    class Controller:
        def __init__(self, spec):
            self.name = spec.container_name

        def begin(
            self,
            *,
            user_uid,
            idle=True,
            measurement_id=None,
        ):
            with guard:
                inside[self.name] = inside.get(self.name, 0) + 1
                most[self.name] = max(most.get(self.name, 0), inside[self.name])
            try:
                if self.name == held.container_name:
                    held_inside.set()
                    release.wait(timeout=60)
                return GuestObserverCursor(uid=user_uid, observer_pid=91, available=True)
            finally:
                with guard:
                    inside[self.name] -= 1

        def finish(self, _cursor):
            return GuestObservation(
                source="kata-guest-ebpf-v1",
                complete=True,
                lost_events=0,
                truncated=False,
            )

    monkeypatch.setattr(manager, "_guest_observer_controller", lambda spec: Controller(spec))

    def other_turn():
        cursor = manager.begin_guest_observation(other, user_uid=MEMBER_UID_BASE)
        manager.finish_guest_observation(other, cursor)
        other_done.set()

    def sibling_turn():
        sibling_calling.set()
        manager.begin_guest_observation(held, user_uid=MEMBER_UID_BASE + 1)

    threads = [
        threading.Thread(
            target=manager.begin_guest_observation,
            args=(held,),
            kwargs={"user_uid": MEMBER_UID_BASE},
        ),
        threading.Thread(target=other_turn),
        threading.Thread(target=sibling_turn),
    ]
    try:
        threads[0].start()
        assert held_inside.wait(timeout=30)
        threads[1].start()
        # Another guest's turn opens and closes while this begin holds its own.
        assert other_done.wait(timeout=5), "another container's begin waited for this one"
        threads[2].start()
        assert sibling_calling.wait(timeout=30)
        time.sleep(0.1)
    finally:
        release.set()
        for thread in threads:
            if thread.ident is not None:
                thread.join(timeout=30)

    # A fork sibling on the held guest waited for it: one lifecycle per guest.
    assert most == {held.container_name: 1, other.container_name: 1}
