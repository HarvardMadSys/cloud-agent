"""The models a CLI on its owner's sign-in listed before it refused to start, reported."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.runtimes import LIFECYCLE, NormalizedEvent
from cloud_agent_shared.subscription_models import MODELS_LISTED

if TYPE_CHECKING:
    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.control_plane_client import ControlPlane
    from cloud_agent_host.sandbox_manager_client import SandboxManagerError


def report_refused_start_models(
    control: ControlPlane, job: ClaimedJob, error: SandboxManagerError
) -> None:
    """Report the models a failed resident start carried, ahead of the failure ending the turn.

    A CLI that listed its owner's models and then refused the turn's (one
    their plan lacks) never started a turn to report them in, so the owner
    would be offered the same refused defaults again. Only on a subscription.
    """
    subscription = job.model_connection is not None and job.model_connection.subscription
    if subscription and error.listed_models:
        control.append_event(
            NormalizedEvent(
                LIFECYCLE,
                {
                    "phase": MODELS_LISTED,
                    "runtime": job.runtime,
                    "models": list(error.listed_models),
                },
            )
        )


__all__ = ["report_refused_start_models"]
