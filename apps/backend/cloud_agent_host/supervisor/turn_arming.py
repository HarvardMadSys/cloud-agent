"""What a member's prompt is fenced by, armed just before the prompt is written.

Every turn takes the member-process census, the baseline its end reaps against. Under
runc, a CLI whose hooks mark its tool calls also needs where the tool-mark file ends:
two ``docker exec`` that cannot see each other, so they run side by side. Under Kata one
exec as guest root takes the census, then the guest observer's fence, then opens the
member window on it. No process of the member's own UID runs for them, so the turn's
window counts none.
"""

from __future__ import annotations

import contextlib
import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.run_beside import run_beside
from cloud_agent_host.container.sandbox import KATA_RUNTIME
from cloud_agent_host.observe.member_resources import MemberWindowHandle, MemberWindowSampler
from cloud_agent_host.observe.member_window_census import MemberWindow
from cloud_agent_host.runtimes.live import member_launch
from cloud_agent_shared.turn_resources import parse_cpu_capacity

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.observe.guest_observer import GuestObserverCursor
    from cloud_agent_host.observe.tool_windows import ToolMarkReader


@dataclass
class TurnFences:
    """What one member turn armed before its prompt was written."""

    #: The member's processes alive before the prompt: what the turn's end keeps.
    activation_processes: tuple[tuple[int, int], ...] = ()
    #: The census from before the CLI's first prompt: this turn's, or an earlier one's.
    resident_processes: tuple[tuple[int, int], ...] | None = None
    tool_mark_reader: ToolMarkReader | None = None
    observer_cursor: GuestObserverCursor | None = None
    window: MemberWindowHandle | None = None
    window_sampler: MemberWindowSampler | None = None

    def member_window(self, *, checkpoint_interval_s: float) -> MemberWindow | None:
        """The member window an admitted turn keeps, if this turn opened one."""
        if self.window is None or self.window_sampler is None:
            return None
        return MemberWindow.opened(
            self.window, self.window_sampler, checkpoint_interval_s=checkpoint_interval_s
        )

    def close_unadmitted(self, manager: ChatSandboxManager, spec: ChatSandboxSpec) -> None:
        """Close what a refused turn opened: its window, then the cursor it is registered on."""
        if self.window is not None and self.window_sampler is not None:
            with contextlib.suppress(Exception):
                self.window_sampler.close(self.window)
        if self.observer_cursor is not None:
            with contextlib.suppress(Exception):
                manager.finish_guest_observation(spec, self.observer_cursor)


def arm_turn(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    *,
    slot_id: int,
    runtime_id: str,
    sample_interval_s: float,
) -> TurnFences:
    """Take the census and every fence one member's prompt needs, or close what was opened."""
    fences = TurnFences()
    try:
        _arm(
            manager,
            spec,
            fences,
            slot_id=slot_id,
            runtime_id=runtime_id,
            sample_interval_s=sample_interval_s,
        )
    except BaseException:
        fences.close_unadmitted(manager, spec)
        raise
    return fences


def _arm(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    fences: TurnFences,
    *,
    slot_id: int,
    runtime_id: str,
    sample_interval_s: float,
) -> None:
    """Fill ``fences`` in place, so a failure part way leaves what was opened."""
    uid = MEMBER_UID_BASE + slot_id
    if manager.backend.runtime == KATA_RUNTIME:
        _arm_guest(
            manager, spec, fences, slot_id=slot_id, uid=uid, sample_interval_s=sample_interval_s
        )
        return

    def census() -> tuple[tuple[int, int], ...]:
        return manager.capture_member_processes(
            spec, slot_id=slot_id, user_uid=uid, user_gid=manager.backend.gid
        )

    if member_launch(runtime_id).marks_tool_calls:
        fences.activation_processes, fences.tool_mark_reader = run_beside(
            census, lambda: manager.tool_mark_reader(spec), name="turn-member-census"
        )
        return
    fences.activation_processes = census()


def _arm_guest(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    fences: TurnFences,
    *,
    slot_id: int,
    uid: int,
    sample_interval_s: float,
) -> None:
    """Take the census, the guest observer's fence and the member window on it, in that order."""
    # The measurement identifier travels with the cursor, so the observation's
    # journal slice contains the opening census as well.
    measurement_id = uuid.uuid4().hex
    fences.activation_processes, start = manager.begin_guest_turn(
        spec, slot_id=slot_id, user_uid=uid, measurement_id=measurement_id
    )
    opened_host_mono = time.monotonic() - start.window_open_ms / 1000
    fences.observer_cursor = start.cursor
    if not start.cursor.available:
        return
    fences.window_sampler = MemberWindowSampler(
        run=lambda argv, timeout_s: manager.member_window_request(spec, argv, timeout_s=timeout_s),
        interval_s=sample_interval_s,
    )
    # Also for a window whose opening was not acknowledged: closing it has the observer drop
    # whatever it kept.
    fences.window = MemberWindowHandle(
        measurement_id=measurement_id,
        uid=uid,
        cursor=start.cursor,
        opened_host_mono=opened_host_mono,
        open_scan_ms=start.window_open_ms if start.window_opened else 0,
        baseline_taken=start.window_opened,
        cpu_capacity_cores=parse_cpu_capacity(spec.cpu_limit),
    )
