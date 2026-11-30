"""What every claim carries, for tests that write one by hand.

``WorkerClaimResponse`` serializes each of these fields on every claim, and
:meth:`cloud_agent_host.claimed_job.ClaimedJob.from_response` requires them. These
are the values a claim has when its turn selected none of them.
"""

from __future__ import annotations

from typing import Any

CLAIM_DEFAULTS: dict[str, Any] = {
    "reasoning_effort": None,
    "runtime_version": None,
    "plugins": [],
    "sandbox_mcp_servers": [],
    "thread_attachment_count": 0,
    "turn_attachment_count": 0,
}
