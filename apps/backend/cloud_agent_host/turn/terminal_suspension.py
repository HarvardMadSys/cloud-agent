"""The owner's terminals, which stand still while a turn prepares the workspace.

The turn asks both the control plane and its host's sandbox manager to suspend and to resume them:

- The control plane suspends them itself, through the sandbox manager. It also writes the events
  ``workspace_preparing`` and ``workspace_ready``, by which it refuses an owner's writes meanwhile.
  If a turn does not resume them, it marks the job as it ends and its replay resumes them later.
- The sandbox manager notes the turn that asked. It resumes the terminals when the turn asks for it,
  or when it settles or abandons its lease, also if the supervisor had already ended that lease. If
  a setup script or another step still holds the workspace then, it resumes them when the workspace
  is released.

A turn whose process was killed asks for none of this. The control plane gives up a chat whose turn
dies during the preparation, so mostly no later turn follows, and only the replay resumes the
terminals: after what is left of the turn's lease, and up to 30 s each for the reaper and the
replay. Commands of the dead turn may still write in that time, and nothing on the host can tell
when they have stopped. A copy through Docker shows no process in the container at all.

So the control plane's own suspension, its mark and its replay can go only once these hold:

- What a turn runs in the container ends with the turn's process, or the host can tell when the last
  of it has ended. Then something on the host has to resume the terminals of a turn that died, also
  if its runner died with it.
- A request to the sandbox manager that fails here ends or repeats the preparation. Today it is only
  logged, because the control plane's own request has succeeded or will be repeated.
- No older host is left that asks only the control plane.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.control_plane_client import _log_control_failure
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_members import (
    RESUME_UNDER_LEASE,
    SUSPEND_UNDER_LEASE,
    SharedSuspensionRequest,
)

if TYPE_CHECKING:
    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.sandbox_manager_client import SandboxManagerClient
    from cloud_agent_host.turn.shared_live_attempt import _SharedLiveAttempt
    from cloud_agent_shared.contract.call import Call, Done


def suspend_terminals(
    attempt: _SharedLiveAttempt, supervisor: SandboxManagerClient, token: str
) -> None:
    """Freeze the terminals of the attempt's sandbox before anything writes to the workspace."""
    attempt.begin_stage("terminal_suspend")
    attempt.terminals_suspended = True  # also when the answer that says so is lost
    attempt.ask_after_events(
        "terminal_suspend_retry",
        lambda: attempt.control.suspend_terminals("workspace_preparing"),
    )
    _tell_sandbox_manager(SUSPEND_UNDER_LEASE, attempt.job, supervisor, token)


def resume_terminals(
    attempt: _SharedLiveAttempt, supervisor: SandboxManagerClient, token: str
) -> None:
    """Let the terminals go on in the prepared workspace, before the agent's CLI starts.

    The sandbox manager is asked first: it needs no control plane, which may be away.
    """
    attempt.begin_stage("terminal_resume")
    _tell_sandbox_manager(RESUME_UNDER_LEASE, attempt.job, supervisor, token)
    attempt.ask_after_events("terminal_resume_retry", attempt.control.resume_terminals)
    attempt.terminals_suspended = False


def _tell_sandbox_manager(
    call: Call[SharedSuspensionRequest, Done],
    job: ClaimedJob,
    supervisor: SandboxManagerClient,
    token: str,
) -> None:
    asked = SharedSuspensionRequest.model_construct(token=token, job_id=job.job_id)
    try:
        supervisor.send_step(call, job.thread_id, asked)
    except SandboxManagerError as exc:
        _log_control_failure(call.path.rpartition("/")[2].replace("-", "_"), job.job_id, exc)
