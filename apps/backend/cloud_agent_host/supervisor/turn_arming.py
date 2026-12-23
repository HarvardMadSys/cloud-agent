"""What a member's prompt is fenced by, armed just before the prompt is written.

Each of these is a ``docker exec`` paid by every turn: the member-process census,
the baseline the turn's end reaps against; under runc, for a CLI whose hooks mark its
tool calls, where the tool-mark file ends; and under Kata, the guest observer's fence
and the member window opened on it. The census and the tool-mark fence cannot see each
other, so they run side by side. Under Kata the census ends before the fence is taken:
it runs as the member's own UID, and would be counted in the turn's window.
"""

from __future__ import annotations

import contextlib
import threading
import uuid
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, TypeVar

from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import KATA_RUNTIME
from cloud_agent_host.observe.member_resources import MemberWindowSampler
from cloud_agent_host.observe.member_window_census import MemberWindow
from cloud_agent_host.runtimes.live import member_launch
from cloud_agent_shared.turn_resources import parse_cpu_capacity

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.observe.guest_observer import GuestObserverCursor
    from cloud_agent_host.observe.member_resources import MemberWindowHandle
    from cloud_agent_host.observe.tool_windows import ToolMarkReader

_Background = TypeVar("_Background")
_Foreground = TypeVar("_Foreground")


@dataclass
class TurnFences:
    """What one member turn armed before its prompt was written."""

    #: The member's processes alive before the prompt: what the turn's end keeps.
    activation_processes: tuple[tuple[int, int], ...] = ()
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


def run_beside(
    background: Callable[[], _Background],
    foreground: Callable[[], _Foreground],
    *,
    name: str,
) -> tuple[_Background, _Foreground]:
    """Run ``background`` on a worker thread while ``foreground`` runs on this one.

    The worker is joined however the foreground ends. When both fail, the
    worker's error is raised, chained to the foreground's. A host with no thread
    to spare runs both here, in turn.
    """
    outcome: list[tuple[bool, Any]] = []

    def work() -> None:
        try:
            outcome.append((True, background()))
        except BaseException as exc:
            outcome.append((False, exc))

    worker = threading.Thread(target=work, name=name, daemon=True)
    try:
        worker.start()
    except RuntimeError:
        return background(), foreground()
    try:
        value = foreground()
    finally:
        worker.join()
        succeeded, result = outcome[0]
        if not succeeded:
            raise result
    return result, value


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

    def census() -> tuple[tuple[int, int], ...]:
        return manager.capture_member_processes(
            spec, slot_id=slot_id, user_uid=uid, user_gid=manager.backend.gid
        )

    kata = manager.backend.runtime == KATA_RUNTIME
    if member_launch(runtime_id).marks_tool_calls and not kata:
        fences.activation_processes, fences.tool_mark_reader = run_beside(
            census, lambda: manager.tool_mark_reader(spec), name="turn-member-census"
        )
        return
    fences.activation_processes = census()
    if kata:
        _open_guest_window(manager, spec, fences, uid=uid, sample_interval_s=sample_interval_s)


def _open_guest_window(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    fences: TurnFences,
    *,
    uid: int,
    sample_interval_s: float,
) -> None:
    """Fence the guest observer's journal, then open the member window on that fence."""
    # The measurement identifier travels with the cursor, so the observation's
    # journal slice contains the opening census as well.
    measurement_id = uuid.uuid4().hex
    cursor = manager.begin_guest_observation(spec, user_uid=uid, measurement_id=measurement_id)
    fences.observer_cursor = cursor
    if not cursor.available:
        return
    sampler = MemberWindowSampler(
        run=lambda argv, timeout_s: manager.member_window_request(spec, argv, timeout_s=timeout_s),
        interval_s=sample_interval_s,
    )
    fences.window_sampler = sampler
    fences.window = sampler.open(uid=uid, measurement_id=measurement_id, cursor=cursor)
    fences.window = replace(fences.window, cpu_capacity_cores=parse_cpu_capacity(spec.cpu_limit))
