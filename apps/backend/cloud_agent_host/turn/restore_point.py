"""Ask for the state a turn's files are in, while its CLI starts."""

from __future__ import annotations

import logging
import threading
from typing import TYPE_CHECKING, Any, NamedTuple

from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.service.local_settings import host_setting

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent_host.turn.shared_live_attempt import _SharedLiveAttempt

logger = logging.getLogger(__name__)

#: How often a wait looks whether the turn was stopped.
_POLL_S = 0.1


class RestorePoint(NamedTuple):
    """The point that puts a turn's files back to before it, or why it has none."""

    point: str | None
    reason: str | None
    #: Restores of these files whose end the control plane may not know.
    restores: Sequence[dict[str, Any]] = ()
    #: The time that ``restores`` cover, if the host can tell.
    heard: dict[str, Any] | None = None


class RestorePointRequest:
    """One turn's request for its point, on a thread of its own.

    It fails the turn only where the sandbox manager is away, or restarted and no longer knows its
    activation: the prompt could not reach the agent either, but the turn would have been admitted
    by then.
    It is made once the turn's files are ready, and does nothing where an admin has points off.
    """

    def __init__(self, attempt: _SharedLiveAttempt) -> None:
        self._attempt = attempt
        self._answer: RestorePoint | None = None
        self._unserved: SandboxManagerError | None = None
        self._done = threading.Event()
        self._most_points = int(host_setting("restore_points_per_sandbox", attempt.settings))
        if not self._most_points:
            self._done.set()
            return
        try:
            threading.Thread(target=self._run, daemon=True, name="turn-restore-point").start()
        except RuntimeError:
            logger.warning("restore_point_missed: no thread to spare")
            self._answer = RestorePoint(None, "failed")
            self._done.set()

    def _run(self) -> None:
        attempt = self._attempt
        try:
            supervisor, token = attempt._acquired()
            answer = supervisor.restore_point(
                attempt.job.thread_id,
                token=token,
                # What the turn itself wrote. The host sees only what goes through its requests.
                changed=not attempt.reused_workspace or attempt.imported_base is not None,
                most_points=self._most_points,
                asked_until=int(attempt.reservation.get("restores_asked_until") or 0),
                unanswered=bool(attempt.reservation.get("restores_unanswered")),
            )
            self._answer = RestorePoint(
                answer.get("point"),
                answer.get("reason"),
                answer.get("restores", ()),
                answer.get("heard"),
            )
        except SandboxManagerError as exc:
            # What another lost lease or a missing sandbox means for the turn, its next request says.
            logger.warning("restore_point_missed: %s", exc)
            if exc.not_served or exc.activation_unknown:
                self._unserved = exc
            self._answer = RestorePoint(None, "failed")
        except Exception:
            logger.exception("restore_point_missed")
            self._answer = RestorePoint(None, "failed")
        finally:
            self._done.set()

    def wait(self) -> RestorePoint | None:
        """The answer; ``None`` where points are off, and for a turn that was stopped first.

        Raises the error of a sandbox manager that was away, or that does not know the activation.
        """
        while not self._done.wait(_POLL_S):
            if self._attempt._cancelled():
                return None
        if self._unserved is not None:
            raise self._unserved
        return self._answer
