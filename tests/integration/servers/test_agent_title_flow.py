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
from tests.integration.servers.test_pending_message_queue import api as api

from cloud_agent.application.workspace.sandbox_incidents import BROWSER_NOTE
from cloud_agent_host.cli_events.stream_redaction import Row
from cloud_agent_host.runtimes.claude.adapter import ClaudeCodeRuntime
from cloud_agent_host.turn.turn_stream import _agents_news
from cloud_agent_host.turn_log import TurnLog

if TYPE_CHECKING:
    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: What the pinned CLI printed for a prompt of ``/rename Rattle language examples``.
_RENAME_TURN = (
    Path(__file__).resolve().parents[2] / "fixtures/agent_runtime_streams/claude_rename_turn.jsonl"
)
_RENAME = "/rename Rattle language examples"


async def _report_cli_lines(api: Api, turn: dict[str, Any], lines: list[str]) -> None:
    """Upload the CLI's lines as the host does: through the adapter, one upload for each event."""
    for event in filter(None, map(ClaudeCodeRuntime().parse_event, lines)):
        turn["uploads"] = turn.get("uploads", 0) + 1
        log = turn.setdefault("log", TurnLog("claude-code"))
        records = log.event(Row(event.event_type, event.payload, event.occurred_at))
        upload = await api.client.post(
            f"/v1/agent/worker/jobs/{turn['job_id']}/records",
            json={
                "number": turn["uploads"],
                "records": [json.loads(record) for record in records],
                "turn": _agents_news(event) or {},
            },
            headers={"Authorization": f"Bearer {turn['worker_token']}"},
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
    second = await api.start(sent.json()["job"], writes_records=True)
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
