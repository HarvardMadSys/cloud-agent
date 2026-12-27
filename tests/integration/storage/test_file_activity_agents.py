"""File Activity reads the arguments each agent sends, from ``fixtures/file_tool_calls.json``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tests.integration.storage.test_file_activity_queries import _view, events, result
from tests.support.file_activity import conversation
from tests.unit.test_acp_session import _MODEL, _AcpProcess, _answer, _opened, _session, _update

from cloud_agent_host.drivers import TurnInput

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_AGENTS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).resolve().parents[2] / "fixtures/file_tool_calls.json").read_text("utf-8")
)["agents"]

#: Reads, writes, lines added and removed; ``None`` for a side whose lines are not known.
Counts = tuple[int, int, int | None, int | None]

_WITH_AN_EDIT_TOOL: dict[str, Counts] = {
    "/workspace/old.py": (1, 1, 2, 1),
    # Every match was replaced, and how many there were is not recorded.
    "/workspace/many.py": (1, 1, None, None),
    "/workspace/new.py": (0, 1, 2, None),
}
_WITH_A_PATCH_TOOL: dict[str, Counts] = {
    "new.py": (0, 1, 2, 0),
    "old.py": (0, 1, 2, 1),
    "gone.py": (0, 1, 0, None),
    "moved.py": (0, 1, 1, 1),
}
_FILES: dict[str, dict[str, Counts]] = {
    "claude-code": _WITH_AN_EDIT_TOOL,
    "codex": {
        # Lines of a new or deleted file count whatever character they begin with.
        "/workspace/list.md": (0, 1, 3, 0),
        "/workspace/moved.py": (0, 1, 1, 1),
        "/workspace/new.py": (0, 1, 3, 0),
        "/workspace/old.py": (0, 1, 0, 2),
    },
    "pi": {"old.py": (1, 1, 3, 2), "new.py": (0, 1, 2, None)},
    "opencode": _WITH_AN_EDIT_TOOL,
    "opencode, GPT model": _WITH_A_PATCH_TOOL,
    "kilo": _WITH_AN_EDIT_TOOL,
    "kilo, GPT model": _WITH_A_PATCH_TOOL,
    "acp": {
        "/workspace/app.py": (1, 1, None, None),
        "/workspace/gone.py": (0, 1, None, None),
        "/workspace/moved.py": (0, 1, None, None),
    },
}


def _told(tmp_path: Path, *lines: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The rows of an ACP agent's calls, from the updates it sent in a turn."""
    process = _AcpProcess(*_opened(), *lines, _answer("prompt-3", {"stopReason": "end_turn"}))
    session, _ = _session(process, tmp_path)
    turn = session.start_turn(TurnInput(prompt="go", model=_MODEL))
    told = [(event.event_type, event.payload) for event in turn.iter_events()]
    return [row for row in told if row[0] in {"tool_use", "tool_result"}]


def _stored(agent: dict[str, Any], tmp_path: Path) -> list[tuple[str, dict[str, Any]]]:
    """The agent's calls, each followed by its result."""
    rows: list[tuple[str, dict[str, Any]]] = []
    for kind, payload in agent.get("events", ()):
        rows.append((kind, payload))
        if kind == "tool_use":
            rows.append(result(payload["id"]))
    updates = agent.get("updates", ())
    return rows + _told(tmp_path, *(_update("tool_call", **update) for update in updates))


@pytest.mark.parametrize("agent", list(_AGENTS))
async def test_the_files_an_agents_own_calls_name_are_listed(
    ledger_db, ledger_store, agent, tmp_path
):
    [job] = await conversation(ledger_db, ledger_store, "fa_agent")
    await events(ledger_db, job, _stored(_AGENTS[agent], tmp_path))

    view = await _view(ledger_store, job)

    assert view is not None
    assert {
        row.path: (
            row.reads,
            row.writes,
            None if row.added_unknown_ops else row.added,
            None if row.removed_unknown_ops else row.removed,
        )
        for row in view.files
    } == _FILES[agent]
    assert view.totals.unknown_path_operations == 0


async def test_a_file_an_acp_agent_names_only_with_the_result_is_listed(
    ledger_db, ledger_store, tmp_path
):
    """A call may be announced before the agent knows which file it works on."""
    [job] = await conversation(ledger_db, ledger_store, "fa_acp_late")
    announced = {"toolCallId": "t1", "title": "Edit", "kind": "edit", "status": "pending"}
    finished = {
        "toolCallId": "t1",
        "status": "completed",
        "content": [{"type": "diff", "path": "/workspace/app.py", "newText": "b\n"}],
    }
    lines = [_update("tool_call", **announced), _update("tool_call_update", **finished)]
    await events(ledger_db, job, _told(tmp_path, *lines))

    view = await _view(ledger_store, job)

    assert view is not None
    assert [(row.path, row.writes) for row in view.files] == [("/workspace/app.py", 1)]


async def test_a_pairs_replace_all_leaves_an_edits_lines_unknown(ledger_db, ledger_store):
    [job] = await conversation(ledger_db, ledger_store, "fa_pairs")
    pair = {"oldString": "v", "newString": "w", "replace_all": False, "replaceAll": True}
    edit = {"name": "edit", "id": "c1", "input": {"path": "/workspace/a.py", "edits": [pair]}}
    await events(ledger_db, job, [("tool_use", edit), result("c1")])

    view = await _view(ledger_store, job)

    assert view is not None
    [row] = view.files
    assert (row.added_unknown_ops, row.removed_unknown_ops) == (1, 1)
