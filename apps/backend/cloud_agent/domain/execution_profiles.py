"""Server-owned execution profiles: the minimum boundary a turn runs behind.

A platform policy, not job metadata: callers choose the work, the deployment chooses the profile.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from cloud_agent_shared.shared_protocol import (
    FORK_HELPER,
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
    SHARED_SANDBOX_RUNTIME_PINS,
    has_shared_deployment_capability,
)


class ExecutionProfile(StrEnum):
    """The execution boundaries the scheduler currently understands."""

    TRUSTED_V1 = "trusted-v1"
    UNTRUSTED_KATA_V1 = "untrusted-kata-v1"


ENV_DEFAULT_EXECUTION_PROFILE = "AGENT_DEFAULT_EXECUTION_PROFILE"
KATA_RUNTIME = "io.containerd.kata.v2"
RESERVED_EXECUTION_METADATA_KEYS = frozenset(
    {
        "execution_profile",
        "_agent_execution_profile",
        "sandbox_runtime",
        "sandbox_image_digest",
        "runtime_versions",
        "helper_versions",
        "runner_capabilities",
        "host_kernel",
        "guest_kernel",
    }
)


def _shared_sandbox_claim_attested(
    attestation: Mapping[str, object], *, creates_group: bool
) -> bool:
    """The image and runtime proof both claim gates share.

    Only a replica that may create a group must prove the fork helper, which runs inside the group's
    container.
    """
    digest = attestation.get("sandbox_image_digest")
    if not isinstance(digest, str) or not digest.strip():
        return False
    capabilities = attestation.get("runner_capabilities")
    if not isinstance(capabilities, list) or SHARED_SANDBOX_CAPABILITY not in capabilities:
        return False
    versions = attestation.get("runtime_versions")
    if not isinstance(versions, Mapping) or any(
        versions.get(runtime_id) != version
        for runtime_id, version in SHARED_SANDBOX_RUNTIME_PINS.items()
    ):
        return False
    helpers = attestation.get("helper_versions")
    return isinstance(helpers, Mapping) and all(
        helpers.get(helper_id) == version
        for helper_id, version in SHARED_SANDBOX_HELPER_PINS.items()
        if creates_group or helper_id != FORK_HELPER
    )


def shared_sandbox_claim_attested(
    attestation: Mapping[str, object],
    *,
    expected_deployment_sha: str | None = None,
) -> bool:
    """Whether this exact replica may create a group or claim new work.

    A host heartbeat is shared by every runner replica on the machine, so the claim carries this
    replica-local proof: during a deployment an old process must not borrow its sibling's
    capability. The capability names the exact deployed SHA.
    """
    capabilities = attestation.get("runner_capabilities")
    return (
        _shared_sandbox_claim_attested(attestation, creates_group=True)
        and isinstance(capabilities, list)
        and has_shared_deployment_capability(
            capabilities,
            expected_deployment_sha=expected_deployment_sha,
        )
    )


def compatible_shared_sandbox_followup_attested(attestation: Mapping[str, object]) -> bool:
    """Whether a replica may continue a retained group it already owns.

    During a deployment a host keeps serving its groups' follow-ups from the commit it runs, so this
    needs neither the target deployment nor the fork helper. Every Agent CLI and other helper must
    still match exactly.
    """
    return _shared_sandbox_claim_attested(attestation, creates_group=False)


def default_execution_profile(env: Mapping[str, str] | None = None) -> ExecutionProfile:
    """Return the deployment policy for newly created root threads.

    An invalid value refuses job creation instead of silently weakening to the trusted profile.
    """
    from cloud_agent.settings import settings_environment

    source = env if env is not None else settings_environment()
    raw = (source.get(ENV_DEFAULT_EXECUTION_PROFILE) or ExecutionProfile.TRUSTED_V1).strip()
    try:
        return ExecutionProfile(raw)
    except ValueError as exc:
        allowed = ", ".join(profile.value for profile in ExecutionProfile)
        raise ValueError(
            f"{ENV_DEFAULT_EXECUTION_PROFILE} must be one of: {allowed}; got {raw!r}"
        ) from exc
