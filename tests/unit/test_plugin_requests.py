"""Plugin request limits, and what a plugin selection adds to an idempotency key."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from cloud_agent.domain.requests import request_fingerprint
from cloud_agent.schemas.jobs import AgentJobCreate


def test_omitted_plugins_leave_the_request_fingerprint_as_it_is():
    original = {"repo": "owner/repo", "task_prompt": "Fix it", "mcp_bindings": None}
    unset = request_fingerprint("create", original)

    assert request_fingerprint("create", {**original, "plugins": None}) == unset
    assert request_fingerprint("create", {**original, "plugins": []}) != unset
    assert (
        request_fingerprint(
            "create",
            {
                **original,
                "plugins": [{"plugin": "reviewer@team-tools", "marketplace": "owner/plugins"}],
            },
        )
        != unset
    )


def test_create_plugins_are_bounded_and_optional():
    body = {"repo": "owner/repo", "task_prompt": "Fix it", "model": "model"}
    assert AgentJobCreate(**body).plugins is None
    selected = {"plugin": "reviewer@team-tools", "marketplace": "owner/plugins"}
    assert len(AgentJobCreate(**body, plugins=[selected] * 8).plugins or []) == 8
    with pytest.raises(ValidationError, match="at most 8"):
        AgentJobCreate(**body, plugins=[selected] * 9)
