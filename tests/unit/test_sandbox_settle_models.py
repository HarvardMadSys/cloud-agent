"""Validation of retained-sandbox settlement boundaries."""

import pytest

from cloud_agent.schemas.workers import WorkerSandboxSettleRequest


@pytest.mark.parametrize(
    ("locator", "expected"),
    [
        ("", None),
        ("   ", None),
        ("\t\r\n", None),
        ("  native-session-one\t", "native-session-one"),
    ],
)
def test_settle_request_trims_native_locator_and_normalizes_blank_to_none(
    locator: str, expected: str | None
) -> None:
    request = WorkerSandboxSettleRequest(
        sandbox_generation=1,
        activation_generation=1,
        residency_generation=1,
        context_status="live",
        native_session_id=locator,
    )

    assert request.native_session_id == expected
