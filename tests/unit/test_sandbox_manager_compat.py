"""Existing configurations and native host addresses survive the service rename."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cloud_agent.schemas import HostRegisterRequest
from cloud_agent_host.container.chat_sandbox_markers import INITIAL_ARCHIVE_MARKER_ROOT


def test_host_enrollment_takes_the_address_as_sandbox_manager_url():
    request = HostRegisterRequest.model_validate(
        {
            "enroll_token": "test-token",
            "name": "node-a",
            "slots_total": 2,
            "sandbox_manager_url": "https://node.example:8092",
        }
    )
    assert request.sandbox_manager_url == "https://node.example:8092"


def test_host_enrollment_no_longer_takes_the_address_as_broker_url():
    """Every host sends ``sandbox_manager_url``; the old name alone is a missing address."""
    with pytest.raises(ValidationError, match="sandbox_manager_url"):
        HostRegisterRequest.model_validate(
            {
                "enroll_token": "test-token",
                "name": "node-a",
                "slots_total": 2,
                "broker_url": "https://node.example:8092",
            }
        )


def test_existing_containers_keep_their_durable_archive_fences():
    assert INITIAL_ARCHIVE_MARKER_ROOT == "/var/lib/freeinference-broker"
