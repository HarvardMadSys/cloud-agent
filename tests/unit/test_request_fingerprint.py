"""An Idempotency-Key fingerprint covers what a request sets, and nothing else."""

from __future__ import annotations

from typing import Any

from cloud_agent.domain.requests import request_fingerprint
from cloud_agent.schemas.jobs import AgentJobCreate
from cloud_agent.schemas.messages import AgentThreadMessageCreate

_CREATE = {"repo": "owner/repo", "task_prompt": "Fix it", "model": "m"}


def _message(**fields: Any) -> dict[str, Any]:
    return {"thread_id": "t-1", **AgentThreadMessageCreate(**fields).model_dump(mode="json")}


def test_a_create_hashes_what_it_sets_whatever_else_its_model_declares() -> None:
    """``model_dump`` names every declared field, so an unset one arrives as null."""

    class WiderCreate(AgentJobCreate):
        other_option: str | None = None

    before = request_fingerprint("create", AgentJobCreate(**_CREATE).model_dump(mode="json"))
    after = WiderCreate(**_CREATE)
    assert request_fingerprint("create", after.model_dump(mode="json")) == before
    # Set, it is part of what was asked for, so the same key cannot replay it.
    chosen = WiderCreate(**_CREATE, other_option="x").model_dump(mode="json")
    assert request_fingerprint("create", chosen) != before


def test_a_thread_message_hashes_what_it_sets_whatever_else_its_model_declares() -> None:
    class WiderMessage(AgentThreadMessageCreate):
        other_option: int | None = None

    before = request_fingerprint("thread_message", _message(prompt="and then"))
    after = {"thread_id": "t-1", **WiderMessage(prompt="and then").model_dump(mode="json")}
    assert request_fingerprint("thread_message", after) == before


def test_a_null_field_hashes_as_a_field_left_out() -> None:
    with_null = {**_CREATE, "metadata": None}
    assert request_fingerprint("create", with_null) == request_fingerprint("create", _CREATE)
    assert request_fingerprint("create", {**_CREATE, "metadata": {}}) != request_fingerprint(
        "create", _CREATE
    )
