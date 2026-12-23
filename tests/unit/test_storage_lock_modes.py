"""Which statements may lock a conversation, a turn or a Fork operation ``FOR UPDATE``.

A foreign-key check waits for that mode, and a membership or a group written twice in one
transaction has its keys checked again after it is locked, against the storage lock order. The
rule is in :mod:`cloud_agent.storage`. A statement that breaks it can deadlock with a heartbeat or
a Fork, which shows only when the two meet.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import cloud_agent.storage

_STORAGE = Path(cloud_agent.storage.__file__).parent

#: The tables a membership or a group names, and that are locked before either.
_NAMED = {"agent_threads", "agent_jobs", "agent_session_forks"}

#: Where ``FOR UPDATE`` is meant: the statement deletes the rows, or takes only queued turns.
_ALLOWED = {
    ("_sql/local_erasure.py", "agent_threads"),
    ("repositories/attempt_commands/claims.py", "agent_jobs"),
    ("repositories/sandbox/admin_deletion.py", "agent_jobs"),
}

_SOURCE = re.compile(r"\b(?:FROM|JOIN)\s+\(?\s*(agent_\w+)(?:\s+(?:AS\s+)?(\w+))?")
_LOCK = re.compile(r"\bFOR UPDATE\b(?:\s+OF\s+(\w+(?:\s*,\s*\w+)*))?")


def _statements(tree: ast.AST) -> list[str]:
    """The module's string literals, with the shared turn query written out."""
    texts = []
    parts = {
        id(value)
        for node in ast.walk(tree)
        if isinstance(node, ast.JoinedStr)
        for value in node.values
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            texts.append(
                "".join(
                    str(value.value)
                    if isinstance(value, ast.Constant)
                    else "SELECT * FROM agent_jobs j"
                    if ast.unparse(value).strip("f'\"{}") == "JOB_SELECT"
                    else "?"
                    for value in node.values
                )
            )
        elif (
            isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in parts
        ):
            texts.append(node.value)
    return texts


def _locked_for_update(statement: str) -> set[str]:
    """The tables whose rows the statement locks ``FOR UPDATE``."""
    locked: set[str] = set()
    for lock in _LOCK.finditer(statement):
        sources = _SOURCE.findall(statement[: lock.start()])
        if lock[1]:
            aliases = {alias or table: table for table, alias in sources}
            locked.update(aliases.get(name.strip(), "?") for name in lock[1].split(","))
        elif sources:
            locked.add(sources[-1][0])
    return locked


def test_the_scan_reads_the_table_a_lock_is_on() -> None:
    assert _locked_for_update(
        "SELECT 1 FROM agent_jobs j JOIN agent_threads t ON t.id = j.thread_id FOR UPDATE OF t"
    ) == {"agent_threads"}
    assert _locked_for_update("SELECT id FROM agent_jobs WHERE id = $1 FOR UPDATE") == {
        "agent_jobs"
    }
    assert not _locked_for_update("SELECT id FROM agent_threads WHERE id = $1 FOR NO KEY UPDATE")
    [shared] = _statements(ast.parse('f"{JOB_SELECT} WHERE j.id = $1 FOR UPDATE OF j"'))
    assert _locked_for_update(shared) == {"agent_jobs"}


def test_a_conversation_a_turn_and_a_fork_are_locked_without_their_key() -> None:
    found = {
        (path.relative_to(_STORAGE).as_posix(), table)
        for path in _STORAGE.rglob("*.py")
        for statement in _statements(ast.parse(path.read_text()))
        for table in _locked_for_update(statement) & _NAMED
    }
    assert found == _ALLOWED
