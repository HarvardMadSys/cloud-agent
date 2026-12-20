"""Claude Code's ``/rename`` names a conversation, through the real claim and routes.

The claim puts the platform's notes before a conversation's first prompt, so a
``/rename`` there reaches the CLI as text for its model, and the CLI renames
nothing. A later turn's prompt reaches the CLI as typed: the CLI renames its
session, the host reports the name, and the conversation takes it over the
title from the prompt. An owner's own rename is kept from then on.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import api as api, pool as pool

from cloud_agent.application.sandbox_incidents import BROWSER_NOTE
from cloud_agent_host import control_plane_client
from cloud_agent_host.runtimes.claude.adapter import ClaudeCodeRuntime

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: What the pinned CLI printed for a prompt of ``/rename Rattle language examples``.
_RENAME_TURN = (
    Path(__file__).resolve().parents[2] / "fixtures/agent_runtime_streams/claude_rename_turn.jsonl"
)
_RENAME = "/rename Rattle language examples"


async def _report_cli_lines(api: Api, turn: dict[str, Any], lines: list[str]) -> None:
    """Upload the CLI's lines as the host does: through the adapter, then the batch route."""
    runtime = ClaudeCodeRuntime()
    events = [event for event in map(runtime.parse_event, lines) if event is not None]
    first_seq = turn.get("event_seq", 0) + 1
    body = b",".join(
        control_plane_client._event_json(event.event_type, event.payload, seq)
        for seq, event in enumerate(events, start=first_seq)
    )
    turn["event_seq"] = first_seq + len(events) - 1
    upload = await api.client.post(
        f"/v1/agent/worker/jobs/{turn['job_id']}/events:batch",
        content=b'{"events":[' + body + b"]}",
        headers={
            "Authorization": f"Bearer {turn['worker_token']}",
            "Content-Type": "application/json",
        },
    )
    assert upload.status_code == 201, upload.text


async def _title(api: Api, job_id: str) -> tuple[str, str]:
    job = await api.client.get(f"/v1/agent/jobs/{job_id}")
    assert job.status_code == 200, job.text
    return job.json()["title"], job.json()["title_source"]


async def test_a_rename_in_a_later_turn_names_the_conversation_until_its_owner_does(api: Api):
    job = await api.create(_RENAME)
    first = await api.start(job)
    # The first prompt starts with the browser note, so it is no command.
    assert first["task_prompt"] == BROWSER_NOTE + _RENAME
    await api.finish(first)
    assert await _title(api, job["id"]) == (_RENAME, "fallback")

    sent = await api.send(job["thread_id"], _RENAME)
    assert sent.status_code == 201, sent.text
    second = await api.start(sent.json()["job"])
    assert second["task_prompt"] == _RENAME
    rename_turn = _RENAME_TURN.read_text().splitlines()
    await _report_cli_lines(api, second, rename_turn)
    assert await _title(api, job["id"]) == ("Rattle language examples", "generated")

    renamed = await api.client.patch(
        f"/v1/agent/jobs/{job['id']}/title", json={"title": "My rattle notes"}
    )
    assert renamed.status_code == 200, renamed.text
    named_again = {**json.loads(rename_turn[0]), "title": "Rattle examples in French"}
    await _report_cli_lines(api, second, [json.dumps(named_again)])
    assert await _title(api, job["id"]) == ("My rattle notes", "manual")
    await api.finish(second)
