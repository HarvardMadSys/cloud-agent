"""The models a CLI on its owner's sign-in listed before it refused to start, reported."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.normalized_event import LIFECYCLE, NormalizedEvent
from cloud_agent_shared.contract.manager_start import ModelsListed
from cloud_agent_shared.subscription_models import MODELS_LISTED

if TYPE_CHECKING:
    from cloud_agent_host.claimed_job import ClaimedJob
    from cloud_agent_host.control_plane_client import ControlPlane
    from cloud_agent_host.sandbox_manager_client import SandboxManagerError


def report_refused_start_models(
    control: ControlPlane, job: ClaimedJob, error: SandboxManagerError
) -> None:
    """Report the models a CLI listed before it refused this turn's.

    Such a CLI never starts a turn to report them in, so its owner would be
    offered the same refused defaults again.
    """
    subscription = job.model_connection is not None and job.model_connection.subscription
    listed = error.facts.listed_models if isinstance(error.facts, ModelsListed) else ()
    if subscription and listed:
        control.append_event(
            NormalizedEvent(
                LIFECYCLE,
                {
                    "phase": MODELS_LISTED,
                    "runtime": job.runtime,
                    "models": list(listed),
                },
            )
        )
