"""The lifecycle's violation log carries its facts in the message, for the text log format."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from tests.support.group_lifecycle import new_state, set_strict_checks

from cloud_agent_host.supervisor.group_lifecycle_state import (
    ExclusiveHolder,
    Hold,
)

if TYPE_CHECKING:
    import pytest

_LOGGER = "cloud_agent_host.supervisor.group_lifecycle"


def test_a_violation_names_itself_and_the_combination(caplog: pytest.LogCaptureFixture) -> None:
    life = new_state(initial_archive_preservation_pending=True)
    life.exclusive = Hold(ExclusiveHolder.ENVIRONMENT)
    set_strict_checks(False)
    try:
        with life.condition, caplog.at_level(logging.WARNING, logger=_LOGGER):
            life.accepted_stopped_locked()
    finally:
        set_strict_checks(True)

    (record,) = caplog.records
    message = record.getMessage()
    assert message.startswith("group_lifecycle_violation: ")
    assert record.__dict__["violation"] in message
    assert f"(combination {record.__dict__['combination']})" in message
