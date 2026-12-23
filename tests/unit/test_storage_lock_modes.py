"""Which statements may lock a conversation, a turn or a Fork operation ``FOR UPDATE``.

A foreign-key check waits for that mode, and a membership or a group written twice in one
transaction has its keys checked again after it is locked, against the storage lock order. The
rule is in :mod:`cloud_agent.storage`. A statement that breaks it can deadlock with a heartbeat or
a Fork, which shows only when the two meet.

The scan reads every string of the storage package, with module constants and enum members filled
in and strings added to each other put together, and finds the tables each ``FOR UPDATE`` locks.
"""

from __future__ import annotations

import ast
import importlib
import itertools
import re
from collections import defaultdict
from enum import StrEnum
from pathlib import Path
from typing import Any

import pytest

import cloud_agent.storage

_STORAGE = Path(cloud_agent.storage.__file__).parent

#: The tables a membership or a group names, and that are locked before either.
_NAMED = {"agent_threads", "agent_jobs", "agent_session_forks"}

#: What stands for text known only when the code runs, and for a table the scan cannot tell.
_UNKNOWN = "?"

#: How many statements of a module lock such a table ``FOR UPDATE``, or a table the scan cannot
#: tell. An erasure deletes the conversations, and no membership names the queued turn that a
#: claim takes. The fences' one is the name of a mode, for a statement over attempts.
_ALLOWED = {
    ("_sql/local_erasure.py", "agent_threads"): 1,
    ("repositories/attempt_commands/claims.py", "agent_jobs"): 1,
    ("_sql/fences.py", _UNKNOWN): 1,
}

_LOCK = re.compile(r"\bFOR UPDATE\b(?: OF (\w+(?: ?, ?\w+)*))?", re.IGNORECASE)
_SOURCE = re.compile(
    r"(?:(?<!DISTINCT )\b(?:FROM|JOIN|LATERAL)\b[ (]*(?:ONLY )?(?!SELECT\b|WITH\b)([^ (),]+)"
    r"|, ?((?:public\.)?agent_\w+)(?![\w.]))"
    r"(?: (?:AS )?(?!(?:WHERE|ON|USING|JOIN|LEFT|RIGHT|FULL|INNER|CROSS|NATURAL|ORDER|GROUP"
    r"|HAVING|LIMIT|OFFSET|FOR)\b)(\w+))?",
    re.IGNORECASE,
)
#: A name with a part that is filled in when the code runs, by an f-string, ``%`` or ``format``.
_FILLED_IN = re.compile(r"[?%{]")
_SELECTS_FROM = re.compile(r"\b(?:FROM|JOIN|LATERAL) ?$", re.IGNORECASE)


def _sources(query: str) -> dict[str, str]:
    """The tables, by alias, of the query that ``query`` ends in.

    A joined group and a subquery it selects from belong to it: the lock reaches their tables.
    A subquery of a condition, of a select list or of a ``WITH`` does not.
    """
    levels: list[tuple[str, bool]] = [("", False)]
    for character in query:
        text, is_source = levels[-1]
        if character == "(":
            nested = is_source and not text.strip()
            levels.append(("", nested or bool(_SELECTS_FROM.search(text))))
        elif character == ")" and len(levels) > 1:
            levels.pop()
            outer, outer_is_source = levels[-1]
            levels[-1] = (f"{outer}({text})" if is_source else f"{outer}()", outer_is_source)
        else:
            levels[-1] = (text + character, is_source)
    found = {}
    for joined, listed, alias in _SOURCE.findall(levels[-1][0]):
        name = (joined or listed).lower().replace('"', "").removeprefix("public.")
        found[alias or name] = _UNKNOWN if _FILLED_IN.search(name) else name
    return found


def _locked_for_update(statement: str) -> set[str]:
    """The tables whose rows the statement locks ``FOR UPDATE``."""
    statement = " ".join(re.sub(r"--[^\n]*", "", statement).split())
    locked: set[str] = set()
    for lock in _LOCK.finditer(statement):
        sources = _sources(statement[: lock.start()])
        if lock[1]:
            locked.update(sources.get(name.strip(), _UNKNOWN) for name in lock[1].split(","))
        else:
            locked.update(sources.values() or {_UNKNOWN})
    return locked


def _value(node: ast.AST, names: dict[str, Any]) -> Any:
    """What a name of the module, or an attribute of one, stands for."""
    match node:
        case ast.Name(id=name):
            return names.get(name)
        case ast.Attribute(value=owner, attr=attribute):
            return getattr(_value(owner, names), attribute, None)
    return None


def _texts(node: ast.AST, names: dict[str, Any], unread: list[ast.AST]) -> list[str]:
    """Every text a string expression may have; what it cannot tell is added to ``unread``."""
    match node:
        case ast.Constant(value=str(text)):
            return [text]
        case ast.JoinedStr(values=values):
            parts = [_texts(value, names, unread) for value in values]
            return ["".join(chosen) for chosen in itertools.product(*parts)]
        case ast.FormattedValue(value=value):
            return _texts(value, names, unread)
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            ends = _texts(right, names, unread)
            return [start + end for start in _texts(left, names, unread) for end in ends]
        case ast.BinOp(left=left, op=ast.Mod(), right=right):
            unread.append(right)
            return _texts(left, names, unread)
        case ast.IfExp(body=body, orelse=orelse):
            return _texts(body, names, unread) + _texts(orelse, names, unread)
    if isinstance(value := _value(node, names), str):
        return [str(value)]
    unread.extend(ast.iter_child_nodes(node))
    return [_UNKNOWN]


def _statements(source: str, names: dict[str, Any]) -> set[str]:
    """The strings of a module, without its docstrings."""
    found: set[str] = set()
    waiting: list[ast.AST] = [ast.parse(source)]
    while waiting:
        node = waiting.pop()
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue
        if isinstance(node, ast.Constant | ast.JoinedStr | ast.BinOp):
            found.update(_texts(node, names, waiting))
        else:
            waiting.extend(ast.iter_child_nodes(node))
    return found


@pytest.mark.parametrize(
    ("source", "locked"),
    [
        ('"SELECT 1 FROM agent_jobs j JOIN agent_threads t ON TRUE FOR UPDATE OF t"', "threads"),
        ('"SELECT 1 FROM agent_jobs j JOIN agent_threads t ON TRUE FOR UPDATE"', "jobs threads"),
        ('"SELECT 1 FROM agent_jobs, agent_threads t WHERE TRUE FOR UPDATE"', "jobs threads"),
        ('"""SELECT 1 FROM agent_jobs\n  for\n  update"""', "jobs"),
        (
            '"SELECT 1 FROM agent_jobs WHERE id = $1 " + ("FOR UPDATE" if x else "FOR SHARE")',
            "jobs",
        ),
        ('f"{TURNS} WHERE j.id = $1 FOR UPDATE OF j"', "jobs"),
        ('TURNS + " FOR UPDATE"', "jobs"),
        ('"SELECT 1 FROM (SELECT id FROM agent_jobs) x FOR UPDATE"', "jobs"),
        ('"SELECT 1 FROM (agent_hosts h JOIN agent_jobs j ON TRUE) FOR UPDATE OF j"', "jobs"),
        ('"WITH a AS (SELECT 1 FROM agent_jobs FOR UPDATE) SELECT 1 FROM agent_hosts"', "jobs"),
        ('f"SELECT 1 FROM agent_jobs {Mode.UPDATE}"', "jobs"),
        ('f"SELECT 1 FROM agent_jobs {Mode.UPDATE.value}"', "jobs"),
        ('"SELECT 1 FROM agent_jobs WHERE id = %s FOR UPDATE" % job_id', "jobs"),
        ('"SELECT 1 FROM agent_hosts h JOIN %s j ON TRUE FOR UPDATE" % table', "hosts ?"),
        ('"SELECT 1 FROM agent_hosts %s" % "FOR UPDATE"', "?"),
        ('"SELECT 1 FROM agent_hosts " + locked("FOR UPDATE")', "?"),
        (
            '"SELECT 1 FROM agent_hosts h JOIN public.agent_jobs j ON TRUE FOR UPDATE"',
            "hosts jobs",
        ),
        ('"SELECT 1 FROM agent_hosts, public.agent_jobs FOR UPDATE"', "hosts jobs"),
        ('" FOR UPDATE"', "?"),
        ('f"SELECT 1 FROM {table} FOR UPDATE"', "?"),
        ('"SELECT 1 FROM agent_hosts h FOR UPDATE OF j"', "?"),
        (
            '"SELECT 1 FROM agent_hosts h WHERE EXISTS (SELECT 1 FROM agent_jobs j) FOR UPDATE"',
            "hosts",
        ),
        ('"WITH a AS (SELECT 1 FROM agent_jobs) SELECT 1 FROM agent_hosts FOR UPDATE"', "hosts"),
        ('"SELECT 1 FROM agent_jobs FOR NO KEY UPDATE"', ""),
    ],
)
def test_the_scan_reads_the_tables_a_lock_is_on(source: str, locked: str) -> None:
    names = {
        "TURNS": "SELECT j.id FROM agent_jobs j",
        "Mode": StrEnum("Mode", {"UPDATE": "FOR UPDATE"}),
    }
    found = {
        table.removeprefix("agent_")
        for statement in _statements(f"query = {source}", names)
        for table in _locked_for_update(statement)
    }
    assert found == set(locked.split())


def test_a_conversation_a_turn_and_a_fork_are_locked_without_their_key() -> None:
    found: defaultdict[tuple[str, str], list[str]] = defaultdict(list)
    for path in sorted(_STORAGE.rglob("*.py")):
        module = path.relative_to(_STORAGE)
        dotted = ".".join(module.with_suffix("").parts).removesuffix("__init__").rstrip(".")
        names = vars(importlib.import_module(f"cloud_agent.storage.{dotted}".rstrip(".")))
        for statement in sorted(_statements(path.read_text(), names)):
            for table in _locked_for_update(statement) & (_NAMED | {_UNKNOWN}):
                found[module.as_posix(), table].append(" ".join(statement.split())[-160:])
    wrong = [
        f"{module}, {table}: {len(found[module, table])} found, "
        f"{_ALLOWED.get((module, table), 0)} allowed\n"
        + "".join(f"    ...{end}\n" for end in found[module, table])
        for module, table in sorted(found.keys() | _ALLOWED.keys())
        if len(found[module, table]) != _ALLOWED.get((module, table), 0)
    ]
    assert not wrong, (
        "Lock a conversation, a turn or a Fork operation FOR NO KEY UPDATE. A foreign-key check "
        "waits for FOR UPDATE, which can deadlock (see the lock order in "
        "cloud_agent/storage/__init__.py).\n"
        "'?' is a table the scan cannot tell: write its name, or the lock, in the statement or in "
        "a module constant.\n"
        "_ALLOWED is for a statement that deletes the row, or that locks one no membership or "
        "group can name yet. Lower its number when such a statement goes.\n" + "".join(wrong)
    )
