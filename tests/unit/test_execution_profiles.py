"""Replica-local shared-sandbox claim compatibility."""

import pytest

from cloud_agent.domain.execution_profiles import (
    compatible_shared_sandbox_followup_attested,
    shared_sandbox_claim_attested,
)
from cloud_agent.schemas import WorkerClaimAttestation
from cloud_agent_shared.shared_protocol import (
    FORK_HELPER,
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
    SHARED_SANDBOX_RUNTIME_PINS,
    shared_deployment_capability,
)

TARGET = "target-sha"


def _as_the_api_reads_it(claim: dict[str, object]) -> dict[str, object]:
    """What the claim route hands to ``claim_job``."""
    return WorkerClaimAttestation.model_validate(claim).model_dump()


def _current(**overrides: object) -> dict[str, object]:
    claim: dict[str, object] = {
        "sandbox_image_digest": "sha256:image",
        "runner_capabilities": [SHARED_SANDBOX_CAPABILITY, shared_deployment_capability(TARGET)],
        "runtime_versions": dict(SHARED_SANDBOX_RUNTIME_PINS),
        "helper_versions": dict(SHARED_SANDBOX_HELPER_PINS),
    }
    claim.update(overrides)
    return claim


def _helpers_without(helper_id: str) -> dict[str, str]:
    return {key: value for key, value in SHARED_SANDBOX_HELPER_PINS.items() if key != helper_id}


def test_the_current_image_may_continue_its_groups_and_create_new_ones() -> None:
    current = _as_the_api_reads_it(_current())

    assert compatible_shared_sandbox_followup_attested(current)
    assert shared_sandbox_claim_attested(current, expected_deployment_sha=TARGET)


@pytest.mark.parametrize("helper_id", sorted(set(SHARED_SANDBOX_HELPER_PINS) - {FORK_HELPER}))
@pytest.mark.parametrize("version", [None, "0"])
def test_every_other_helper_is_required_for_a_follow_up_too(
    helper_id: str, version: str | None
) -> None:
    """Missing or at another version: a turn-time helper must be exactly the pin."""
    helpers = _helpers_without(helper_id)
    if version is not None:
        helpers[helper_id] = version
    other = _current(helper_versions=helpers)

    assert not compatible_shared_sandbox_followup_attested(other)
    assert not shared_sandbox_claim_attested(other, expected_deployment_sha=TARGET)


@pytest.mark.parametrize("fork_helper", [None, "1"])
def test_only_creating_a_group_needs_the_pinned_fork_helper(fork_helper: str | None) -> None:
    """A Fork of a new group runs that group's own helper; a follow-up runs none.

    A helper that ignores the anchor would fork the latest message instead of
    the one the owner chose, so creating a group needs it at the exact pin.
    """
    helpers = _helpers_without(FORK_HELPER)
    if fork_helper is not None:
        helpers[FORK_HELPER] = fork_helper
    other_fork_helper = _current(helper_versions=helpers)

    assert compatible_shared_sandbox_followup_attested(other_fork_helper)
    assert not shared_sandbox_claim_attested(other_fork_helper, expected_deployment_sha=TARGET)


def test_the_previous_deployment_may_only_continue_the_groups_it_owns() -> None:
    """The same image contract, not yet the target deployment."""
    previous = _current(
        runner_capabilities=[
            SHARED_SANDBOX_CAPABILITY,
            shared_deployment_capability("previous-sha"),
        ]
    )

    assert compatible_shared_sandbox_followup_attested(previous)
    assert not shared_sandbox_claim_attested(previous, expected_deployment_sha=TARGET)
