"""Turns that left work in the background are read again once they are over."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.tool_calls import Calls, conversation, log

from cloud_agent_shared.trajectory.records import Note, Open

if TYPE_CHECKING:
    from cloud_agent_shared.trajectory.records import Record

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0203_record_notes_index"


def _call() -> list[Record]:
    calls = Calls()
    calls.add("Bash", {"command": "make"})
    return calls.records


async def test_only_ended_turns_with_work_in_the_background_are_read_again(
    ledger_db: Any, ledger_store: Any
) -> None:
    returned = [*_call(), Note(no=1, facts={"returned_ms": 5})]
    told = Open(no=1, kind="event", name="background_task_ended", state="done")
    logs = {"left": returned, "told later": [told], "none": _call(), "running": returned}
    turns = await conversation(ledger_db, ledger_store, turns=len(logs))
    names = {}
    for (name, records), turn in zip(logs.items(), turns, strict=True):
        await log(ledger_db, turn, records)
        names[turn.attempt_id] = name
    await ledger_db.execute(
        "UPDATE agent_attempts SET status = 'running', finished_at = NULL WHERE id = $1",
        turns[-1].attempt_id,
    )

    downgrade_to(db_config(), _BEFORE)
    apply_migrations(db_config())

    dated_back = await ledger_db.fetch(
        """SELECT attempt_id, seq, seq = MAX(seq) OVER (PARTITION BY attempt_id) AS newest,
                  stored_at = 'epoch' AS old
           FROM agent_records"""
    )
    old = {(names[row["attempt_id"]], row["newest"]) for row in dated_back if row["old"]}
    assert old == {("left", True), ("told later", True)}
