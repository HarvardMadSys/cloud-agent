"""A turn whose owner has not signed in to the agent yet waits for the sign-in.

The CLI of a turn on its owner's own subscription refuses to start without a login. The attempt
then keeps its lease and its sandbox, asks the sandbox manager until the owner's sign-in terminal
has ended well, and starts the CLI again. Nothing has reached the CLI by then, so the turn goes on
with the same prompt, files and goal. The agent's own time limit starts with its prompt, so the
wait is not part of it.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent_host.control_plane_client import pause_unless
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.owner_errors import owner_text
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.turn.run_failure import with_reason
from cloud_agent_host.turn.startup_requests import HandBack
from cloud_agent_shared.contract.manager_start import SignInNeeded
from cloud_agent_shared.subscriptions import SIGN_IN_WAITING, SIGNED_IN

if TYPE_CHECKING:
    from cloud_agent_host.launch.facets import ResidentLaunch
    from cloud_agent_host.turn.shared_live_attempt import _SharedLiveAttempt

logger = get_logger("cloud_agent_host.runner")

#: How long a turn waits for its owner to sign in, about as long as a vendor's one-time code lasts.
SIGN_IN_WAIT_S = 15 * 60.0
#: How often it asks the sandbox manager.
_ASK_INTERVAL_S = 1.0
#: Answers of a sandbox manager that is restarting or busy, which a later one may change.
_ASK_AGAIN_STATUSES = frozenset({408, 500, 502, 503, 504})

_Opened = tuple["ResidentLaunch", dict[str, Any]]


def open_resident_signed_in(attempt: _SharedLiveAttempt, launch: ResidentLaunch) -> _Opened | None:
    """Start the member's CLI, waiting for its owner to sign in; ``None`` once a Stop ended it.

    A wait that outlasts :data:`SIGN_IN_WAIT_S` raises the first refusal, which fails the turn. A
    sign-in after which the CLI still holds no login is waited for again, within the same time.
    The refusal is raised at once when the control plane does not show its owner the wait.
    """
    try:
        return attempt._open_resident(launch)
    except SandboxManagerError as exc:
        if not isinstance(exc.facts, SignInNeeded) or not attempt.job.waits_for_sign_in:
            raise
        first, finished = exc, exc.facts.sign_ins
    ends_at = time.monotonic() + SIGN_IN_WAIT_S
    expires_at = (datetime.now(UTC) + timedelta(seconds=SIGN_IN_WAIT_S)).isoformat()
    runtime = attempt.job.runtime
    while True:
        attempt._lifecycle(
            SIGN_IN_WAITING,
            news={"waiting_for_sign_in": True},
            runtime=runtime,
            expires_at=expires_at,
        )
        attempt.begin_stage("sign_in_wait")
        outcome = _wait(attempt, first, finished=finished, ends_at=ends_at)
        logger.info(
            "sign-in wait ended",
            extra={
                "event": "sign_in_wait_ended",
                "job_id": attempt.job.job_id,
                "outcome": outcome,
                "waited_s": round(time.monotonic() - ends_at + SIGN_IN_WAIT_S, 1),
            },
        )
        if outcome == "stopped":
            return None
        attempt.begin_stage("resident_start")
        if outcome == "timed_out":
            raise first
        attempt._lifecycle(SIGNED_IN, news={"waiting_for_sign_in": False}, runtime=runtime)
        try:
            # The kept sign-in the claim brought is older than the one just made, which it
            # would replace or remove.
            return attempt._open_resident(launch, signed_in_here=True)
        except SandboxManagerError as exc:
            if not isinstance(exc.facts, SignInNeeded):
                raise
            finished = exc.facts.sign_ins


def _wait(
    attempt: _SharedLiveAttempt, first: SandboxManagerError, *, finished: int, ends_at: float
) -> Literal["signed_in", "stopped", "timed_out"]:
    """Ask until more than ``finished`` sign-ins ended well, a Stop came, or time is up."""
    while True:
        # Raises when the lease is lost.
        if attempt._stopped_before_admission(attempt.base_sha):
            return "stopped"
        answer = _ask(attempt, first)
        if int(answer.get("sign_ins") or 0) > finished:
            return "signed_in"
        # The control plane tells the sandbox manager of a Stop at once, the runner only with
        # its next heartbeat.
        if answer.get("stopped") is True and attempt._refused_for_a_stop():
            return "stopped"
        remaining = ends_at - time.monotonic()
        if remaining <= 0:
            return "timed_out"
        pause_unless(min(_ASK_INTERVAL_S, remaining), attempt._cancelled)


def _ask(attempt: _SharedLiveAttempt, first: SandboxManagerError) -> dict[str, Any]:
    """The sandbox manager's answer; ``{}`` when it gave none, and is asked again."""
    supervisor, token = attempt._acquired()
    try:
        return supervisor.sign_in_wait(attempt.job.thread_id, token=token)
    except SandboxManagerError as exc:
        if exc.status_code in _ASK_AGAIN_STATUSES:
            return {}
        if exc.status_code == 409:
            # It restarted, and holds this lease no longer: the next attempt takes a new one.
            raise HandBack("sandbox_busy", with_reason("sandbox busy", owner_text(exc))) from exc
        raise first from exc
