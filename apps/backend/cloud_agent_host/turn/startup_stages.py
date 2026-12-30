"""What a turn's startup did, stage by stage, told in every turn while it goes on.

The runner's stages follow one another, and each is told of as it begins and ends. So the one in
which a process died still shows. What the sandbox manager did inside one is told as a list, before
that one ends. The control plane reads both as spans of the kind ``stage``.

Nothing waits for these events, and a failure to record one changes nothing for the turn. The
profiler hears of the same boundaries, and drops them unless this turn is measured.
"""

from __future__ import annotations

import threading
from contextlib import contextmanager
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.normalized_event import NormalizedEvent
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.contract.manager_start import StagesHad
from cloud_agent_shared.trajectory.stages import CLONE, STAGE, STARTUP, StageLog

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.control_plane_client import ControlPlane

logger = get_logger("cloud_agent_host.runner")


def startup_path(container_action: str, resident_action: str) -> str:
    """Name the startup path from the actions the supervisor actually took.

    ``unknown`` when they do not identify one: a guess would poison the comparison.
    """
    if container_action == "create":
        return "new_group"
    if container_action == "start":
        return "resume_stopped"
    if container_action == "reuse":
        if resident_action == "reuse":
            return "reuse_live"
        if resident_action in {"new", "resume"}:
            return "resume_running"
    return "unknown"


def startup_facts(
    container_action: str,
    resident_action: str,
    *,
    kept_prepared: bool,
    has_context: bool,
    imported_base: bool,
) -> dict[str, str]:
    """What a startup did to the container, the agent's process and the workspace, and its path."""
    workspace_action = "base_import" if imported_base else "reuse"
    if not has_context:
        workspace_action = "prepare"
    if kept_prepared:
        workspace_action = "keep_prepared"
    return {
        "container_action": container_action,
        "resident_action": resident_action,
        "startup_path": startup_path(container_action, resident_action),
        "workspace_action": workspace_action,
    }


class StartupStages:
    """The startup of one turn: from its claim until the prompt has reached the agent.

    It begins before there is a control plane client to send with, and keeps what it has to tell
    until :meth:`send_with`.
    """

    def __init__(
        self,
        measurement: operation_profiling.Measurement | None = None,
        *,
        claimed: Any = None,
    ) -> None:
        """Begin with the claim, as :meth:`.StageLog.told` tells of it, or else now."""
        self.measurement = measurement
        #: Times the boundaries, and what this process does inside the present stage.
        self._log = StageLog(operation_profiling.time)
        self._stage: str | None = None
        self._facts: dict[str, str] = {}
        #: What has no client to go with yet.
        self._untold: list[NormalizedEvent] = []
        self._control: ControlPlane | None = None
        self._over = False
        # The clone tells of itself from its own thread.
        self._telling = threading.Lock()
        began = _moment(claimed.get("started_at")) if isinstance(claimed, dict) else None
        self._tell({"began": STARTUP}, at=began)
        if began is not None:
            self._tell({"within": STARTUP, "stages": [claimed]})

    def send_with(self, control: ControlPlane, job: ClaimedJob) -> None:
        """Tell of the startup through ``control``, if the control plane reads its stages."""
        with self._telling:
            self._over = self._over or not job.reads_stages
            self._control = control
            untold, self._untold = self._untold, []
            for event in untold if job.reads_stages else ():
                self._send(event)

    def mark(self, name: str) -> str:
        """The stage ``name`` begins, which ends the one before it. Return the name."""
        operation_profiling.mark(self.measurement, name)
        self._tell_steps()
        before = {"ended": self._stage} if self._stage is not None else {}
        self._tell({**before, "began": name})
        self._stage = name
        return name

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        """Time a step of this process inside the present stage."""
        observer = operation_profiling.stage_observer(self.measurement)
        with operation_profiling.substage(observer, name), self._log.stage(name):
            yield

    @contextmanager
    def clone(self) -> Iterator[None]:
        """Time the clone of the source, which goes on beside the other stages."""
        ended = {"ended": CLONE, "state": "failed"}
        self._tell({"began": CLONE})
        try:
            yield
            del ended["state"]
        finally:
            self._tell(ended)

    def call[**Call](
        self, manager_call: Callable[Call, dict[str, Any]], *args: Call.args, **kwargs: Call.kwargs
    ) -> dict[str, Any]:
        """Make a call to the sandbox manager, and tell which stages it had, also if it failed."""
        try:
            answer = manager_call(*args, **kwargs)
        except SandboxManagerError as exc:
            if isinstance(exc.call_facts, StagesHad):
                self.tell(exc.call_facts.startup_stages)
            raise
        self.tell(answer.pop("startup_stages", ()))
        return answer

    def tell(self, stages: Sequence[Mapping[str, Any]]) -> None:
        """What the sandbox manager did for a call of the present stage, by its answer."""
        if stages:
            self._tell({"within": self._stage or STARTUP, "stages": stages})

    def learn(self, **facts: str) -> None:
        """Keep facts of the startup, which its end tells of. ``unknown`` is none."""
        self._facts.update({name: fact for name, fact in facts.items() if fact != "unknown"})

    def fail(self, *, stopped: bool) -> None:
        """End a startup that will not reach the prompt, ``stopped`` by its owner or not."""
        self.end("stopped" if stopped else "failed")

    def end(self, state: Literal["done", "failed", "stopped"] = "done") -> None:
        """End the startup, and with it whatever stage is open. Only the first end counts."""
        self._tell_steps()
        how = {"state": state} if state != "done" else {}
        facts = {"facts": self._facts} if self._facts else {}
        self._tell({"ended": STARTUP, **how, **facts}, last=True)

    def leave(self) -> None:
        """Tell no more. The lease is lost, and the control plane reads an open stage as lost."""
        with self._telling:
            self._over = True

    def _tell_steps(self) -> None:
        self.tell(self._log.take())

    def _tell(
        self, payload: dict[str, Any], *, at: datetime | None = None, last: bool = False
    ) -> None:
        with self._telling:
            if not self._over:
                self._send(NormalizedEvent(STAGE, payload, at or self._log.now()))
            self._over = self._over or last

    def _send(self, event: NormalizedEvent) -> None:
        """Send one event in its turn; the caller holds ``_telling``."""
        if self._control is None:
            self._untold.append(event)
            return
        try:
            self._control.append_quietly(event)
        except Exception as exc:
            logger.warning(
                "startup stage not recorded",
                extra={"event": "startup_stage_not_recorded", "error_type": type(exc).__name__},
            )


def _moment(told: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(told) if isinstance(told, str) else None
    except ValueError:
        return None
