"""What became of one request to use the platform-owned Web Search tool."""

from __future__ import annotations

from typing import Literal, NamedTuple

WebSearchAdmissionReason = Literal[
    "admitted",
    "stale_fence",
    "concurrency_limited",
    "global_rate_limited",
    "user_rate_limited",
]


class WebSearchAdmission(NamedTuple):
    """The admitted call's id, or why no call was admitted."""

    call_id: str | None
    reason: WebSearchAdmissionReason
