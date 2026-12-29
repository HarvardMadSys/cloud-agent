"""What a turn that was cut short leaves of its chat: one that goes on, or one as good as new."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent_host.control_plane_client import _log_control_failure
from cloud_agent_host.service.attempt_lease import _retry_control_receipt
from cloud_agent_shared.interrupted_runs import interrupted_detail
from cloud_agent_shared.runtime_catalog import runtime_resumes_interrupted

if TYPE_CHECKING:
    from cloud_agent_host.turn.shared_live_attempt import _SharedLiveAttempt


def can_go_on(attempt: _SharedLiveAttempt) -> bool:
    """Whether the agent can go on from the session it saved in this container.

    An earlier turn left it, or this first one had saved it when it was cut short.

    The control plane has the last word: it knows if the lease still holds.
    """
    if (
        not attempt.turn_admitted
        or attempt.context_invalid
        or attempt.heart.lease_lost
        or not (attempt.native_session_id if attempt.has_context else attempt.saved_session_id)
        or not runtime_resumes_interrupted(attempt.runtime.name)
    ):
        return False
    try:
        found = attempt.manager.inspect(attempt.spec.container_name, verify_mounts=False)
    except Exception as exc:
        # Docker did not answer. The next message finds out if the container is still there.
        _log_control_failure("interrupted_container_check", attempt.job.job_id, exc)
        return True
    return found is not None and found.container_id == str(attempt.lease["container_id"])


def discard_unused_sandbox(attempt: _SharedLiveAttempt) -> bool:
    """Remove what there is here of a new chat's sandbox that no turn has got.

    The chat then belongs to no server, and its next turn may start on another. ``False`` leaves
    it with this one: something here may still use the sandbox, or did not answer.
    """
    reservation = attempt.reservation
    if (
        attempt.supervisor is None  # nothing was asked for
        or attempt.lease_token is not None
        or attempt.has_context
        or attempt.restore is not None
        or attempt.heart.lease_lost
        or reservation.get("container_id")
        or attempt.spec.thread_id != attempt.job.thread_id
        or len(attempt.manifest) != 1
    ):
        return False
    if attempt.lease_not_begun and attempt.activation_generation == 1:
        return True  # no earlier turn asked for it either
    try:
        attempt.supervisor.discard_unused_sandbox(
            attempt.job.thread_id,
            sandbox_id=attempt.spec.sandbox_id,
            generation=attempt.spec.generation,
        )
    except Exception as exc:
        _log_control_failure("unused_sandbox_discard", attempt.job.job_id, exc)
        return False
    return True


def tell_control_plane(
    attempt: _SharedLiveAttempt, *, lost: bool, goes_on: bool, detail: str | None
) -> dict[str, Any]:
    """Report the release of the activation; the group as it is left, ``{}`` if unknown.

    ``goes_on`` is what :func:`can_go_on` said of a chat that would be lost.
    """
    # A Stop needs no reason: the page says that the owner stopped the run.
    stopped = str(detail).startswith("cancelled by owner")
    said = interrupted_detail(None if stopped else detail) if goes_on else detail

    left: dict[str, Any] = {"interrupted": True} if goes_on else {}
    if goes_on and not attempt.has_context:
        # The control plane has no session of a chat whose first turn never settled.
        left["native_session_id"] = attempt.saved_session_id
    if not lost and discard_unused_sandbox(attempt):
        left["sandbox_discarded"] = True

    def abandon() -> dict[str, Any]:
        return attempt.control.abandon_chat_sandbox(
            sandbox_generation=attempt.spec.generation,
            activation_generation=attempt.activation_generation,
            lost=lost,
            detail=said,
            **left,
            idle_timeout_seconds=attempt.idle_timeout_s,
            checkpoint_valid=attempt.checkpoint_valid,
        )

    try:
        if attempt.turn_admitted and not goes_on:
            group = abandon()
        else:
            # The chat goes on only if this, or the end of the turn, lands under the lease.
            group = _retry_control_receipt(
                "sandbox_abandon_retry", attempt.job.job_id, abandon, heart=attempt.heart
            )
    except Exception as exc:
        _log_control_failure("sandbox_abandon", attempt.job.job_id, exc)
        return {}
    if not isinstance(group, dict):
        return {}
    # An older control plane gives the chat up, and then nothing here says that it goes on.
    if goes_on and group.get("context_status") == "restored":
        attempt.failure_detail = said
    return group
