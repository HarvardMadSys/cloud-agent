"""Request bodies the Sandbox Manager validates, shared with the runner's client."""

from __future__ import annotations

from pydantic import Field

from cloud_agent_shared.contract.manager_start import SharedSandboxIdentityRequest


class SharedInitialArchiveRequest(SharedSandboxIdentityRequest):
    """Exact fresh activation whose prepared workspace becomes the baseline."""

    expected_container_id: str = Field(..., min_length=1, max_length=256)
    token: str = Field(..., min_length=1, max_length=512)
    preparation_id: str = Field(..., min_length=1, max_length=256)
    base_sha: str = Field(..., min_length=7, max_length=64)
    #: This activation created the container, so it holds no initial marker of its own.
    new_container: bool = False


class SharedInitialArchiveStatusRequest(SharedSandboxIdentityRequest):
    """Exact fresh activation checking for a crash-committed baseline."""

    expected_container_id: str = Field(..., min_length=1, max_length=256)
    token: str = Field(..., min_length=1, max_length=512)
    preparation_id: str = Field(..., min_length=1, max_length=256)
