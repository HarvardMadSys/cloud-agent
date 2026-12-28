"""Regression coverage for bounded-round-trip session Fork history copies."""

from __future__ import annotations

import json
from typing import Any, cast
from unittest.mock import AsyncMock, patch

from cloud_agent.storage.repositories import session_fork as session_fork_module
from cloud_agent.storage.repositories.session_fork import PostgresSessionForkRepository

#: The time the fake's first copy statement says it made its copies.
_MADE_AT = "made-at"

#: The last copy's plain fields, checked as one; its JSON fields are checked decoded.
_COPIED_FIELDS = (
    "parent_job_id",
    "turn_no",
    "native_turn_no",
    "base_sha",
    "task_prompt",
    "runtime",
    "model",
    "reasoning_effort",
    "state",
    "published_pr_url",
    "detail",
)


class _Transaction:
    async def __aenter__(self) -> _Transaction:
        return self

    async def __aexit__(self, *exc: object) -> bool:
        return False


class _Connection:
    def __init__(
        self,
        *,
        operation: dict[str, Any],
        turns: list[dict[str, Any]],
        messages: list[dict[str, Any]],
    ) -> None:
        self.operation = operation
        self.turns = turns
        self.messages = messages
        self.fetchrow_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.fetch_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.execute_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.fetchval_calls: list[tuple[str, tuple[Any, ...]]] = []
        self.executemany_calls: list[tuple[str, list[tuple[Any, ...]]]] = []

    def transaction(self) -> _Transaction:
        return _Transaction()

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        self.fetchrow_calls.append((sql, args))
        if "SELECT * FROM agent_session_forks" in sql:
            return self.operation
        if "FROM agent_threads" in sql:
            return {
                "repo": "example/repo",
                "title": "Source",
                "execution_profile": "trusted-v1",
            }
        if "FROM agent_jobs j" in sql:
            return self.turns[-1]
        if "FROM agent_thread_sandbox_memberships" in sql:
            return {
                "fork_operation_id": self.operation["id"],
                "native_session_id": self.operation["source_native_session_id"],
            }
        raise AssertionError(f"unexpected fetchrow: {sql}")

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        self.fetch_calls.append((sql, args))
        if "FROM agent_thread_messages" in sql:
            return self.messages
        if "FROM agent_jobs j" in sql:
            return self.turns
        raise AssertionError(f"unexpected fetch: {sql}")

    async def execute(self, sql: str, *args: Any) -> str:
        self.execute_calls.append((sql, args))
        return "OK"

    async def fetchval(self, sql: str, *args: Any) -> Any:
        if "SELECT sandbox_id" in sql:
            return self.operation["sandbox_id"]
        self.fetchval_calls.append((sql, args))
        return _MADE_AT

    async def executemany(self, sql: str, args: Any) -> None:
        self.executemany_calls.append((sql, list(args)))


class _Acquire:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection

    async def __aenter__(self) -> _Connection:
        return self.connection

    async def __aexit__(self, *exc: object) -> bool:
        return False


class _Pool:
    def __init__(self, connection: _Connection) -> None:
        self.connection = connection

    def acquire(self) -> _Acquire:
        return _Acquire(self.connection)


def _history() -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """A Fork of a 1,000-turn conversation: its operation, turns and messages."""
    operation = {
        "id": "fork-1",
        "updated_at": "recorded-at",
        "state": "materialized",
        "target_anchor_job_id": None,
        "source_thread_id": "source-thread",
        "source_job_id": "source-job-1000",
        "target_thread_id": "target-thread",
        "user_id": "user-1",
        "source_native_session_id": "native-source",
        "target_native_session_id": "native-target",
        "sandbox_id": "sandbox-1",
        "target_process_generation": 1,
        "target_residency_generation": 2,
        "target_resident_slot_id": 3,
        "source_process_generation": 4,
        "source_residency_generation": 5,
    }
    turns = [
        {
            "id": f"source-job-{turn_no}",
            "turn_no": turn_no,
            "native_turn_no": turn_no,
            "base_sha": f"base-{turn_no}",
            "task_prompt": f"prompt {turn_no}",
            "runtime": "codex",
            "model": "gpt-test",
            "model_connection_id": "mconn_" + "a" * 32 if turn_no % 3 == 0 else None,
            "reasoning_effort": "high",
            "state": "succeeded" if turn_no % 2 else "running",
            "published_pr_url": f"https://example.test/pr/{turn_no}",
            "detail": f"detail {turn_no}",
            "metadata": {"turn": turn_no},
            "skills": [{"name": f"skill-{turn_no}"}],
        }
        for turn_no in range(1, 1001)
    ]
    messages = [
        {
            "job_id": turn["id"],
            "role": "user",
            "content": turn["task_prompt"],
            "created_at": f"created-{turn['turn_no']}",
            "mid_turn": False,
        }
        for turn in turns
    ]
    return operation, turns, messages


async def test_finalize_session_fork_batches_a_thousand_turns_and_preserves_lineage() -> None:
    operation, turns, messages = _history()
    connection = _Connection(operation=operation, turns=turns, messages=messages)
    repository = PostgresSessionForkRepository(cast("Any", _Pool(connection)))
    copied_anchor = {"id": "copied-anchor"}
    read_job = AsyncMock(return_value=copied_anchor)

    with patch("cloud_agent.storage.repositories.session_fork.read_job", read_job):
        assert await repository.finalize_session_fork(operation_id=operation["id"]) == copied_anchor

    # Four locked reads, two history reads, two locks (the target
    # conversation, then both members in thread order), one statement for
    # every copied turn, five fixed finalization statements and one driver
    # batch of messages: the connection-await count does not grow with the
    # 1,000-turn history.
    assert len(connection.fetchrow_calls) == 4
    assert len(connection.fetch_calls) == 2
    assert len(connection.execute_calls) == 7
    assert len(connection.fetchval_calls) == 1
    assert len(connection.executemany_calls) == 1
    assert (
        len(connection.fetchrow_calls)
        + len(connection.fetch_calls)
        + len(connection.execute_calls)
        + len(connection.fetchval_calls)
        + len(connection.executemany_calls)
        == 15
    )
    assert [args for _sql, args in connection.execute_calls[:2]] == [
        ("target-thread",),
        (["source-thread", "target-thread"],),
    ]

    # Every copy in one statement, so the new conversation's activity is
    # written once, not once a copy; the statement stamps them from its own time.
    turn_sql, turn_args = connection.fetchval_calls[0]
    assert "INSERT INTO agent_jobs" in turn_sql
    assert turn_args[1:] == (operation["target_thread_id"], operation["user_id"], None)
    copied_turns = json.loads(turn_args[0])
    assert len(copied_turns) == 1000
    assert [row["ordinal"] for row in copied_turns] == list(range(1, 1001))
    assert len({row["id"] for row in copied_turns}) == 1000
    assert copied_turns[0]["parent_job_id"] is None
    assert [row["parent_job_id"] for row in copied_turns[1:]] == [
        row["id"] for row in copied_turns[:-1]
    ]
    assert [row["fork_source_job_id"] for row in copied_turns] == [turn["id"] for turn in turns]
    # Every copied turn keeps the source it ran on, Gateway (null) included.
    assert [row["model_connection_id"] for row in copied_turns] == [
        turn["model_connection_id"] for turn in turns
    ]
    assert [row["state"] for row in copied_turns[0:2]] == ["succeeded", "cancelled"]
    last = copied_turns[-1]
    assert {key: last[key] for key in _COPIED_FIELDS} == {
        "parent_job_id": copied_turns[-2]["id"],
        "turn_no": 1000,
        "native_turn_no": 1000,
        "base_sha": "base-1000",
        "task_prompt": "prompt 1000",
        "runtime": "codex",
        "model": "gpt-test",
        "reasoning_effort": "high",
        "state": "cancelled",
        "published_pr_url": "https://example.test/pr/1000",
        "detail": "detail 1000",
    }
    assert json.loads(last["metadata"]) == {"turn": 1000}
    assert last["fork_source_job_id"] == "source-job-1000"
    assert json.loads(last["skills"]) == [{"name": "skill-1000"}]

    message_sql, copied_messages = connection.executemany_calls[0]
    assert "INSERT INTO agent_thread_messages" in message_sql
    source_to_copy = {row["fork_source_job_id"]: row["id"] for row in copied_turns}
    assert [row[1] for row in copied_messages] == [
        source_to_copy[message["job_id"]] for message in messages
    ]
    assert copied_messages[-1] == (
        operation["target_thread_id"],
        source_to_copy["source-job-1000"],
        "user",
        "prompt 1000",
        "created-1000",
        False,
    )
    read_job.assert_awaited_once_with(connection, copied_turns[-1]["id"])


async def test_finalize_session_fork_copies_a_longer_history_in_batches_from_one_time() -> None:
    """Copies longer than one statement carries go in several, in order, from one time."""
    operation, turns, messages = _history()
    connection = _Connection(operation=operation, turns=turns, messages=messages)
    repository = PostgresSessionForkRepository(cast("Any", _Pool(connection)))
    read_job = AsyncMock(return_value={"id": "copied-anchor"})

    with (
        patch.object(session_fork_module, "_COPY_BATCH_CHARS", 20_000),
        patch.object(session_fork_module, "read_job", read_job),
    ):
        await repository.finalize_session_fork(operation_id=operation["id"])

    batches = [args for _sql, args in connection.fetchval_calls]
    assert len(batches) > 1
    assert all(len(args[0]) <= 20_000 for args in batches)
    # The first batch is stamped from the time it is made, and the rest from
    # the time it returned, so every copy is stamped after the one before.
    assert [args[3] for args in batches] == [None] + [_MADE_AT] * (len(batches) - 1)
    copied_turns = [row for args in batches for row in json.loads(args[0])]
    assert [row["ordinal"] for row in copied_turns] == list(range(1, 1001))
    assert copied_turns[0]["parent_job_id"] is None
    assert [row["parent_job_id"] for row in copied_turns[1:]] == [
        row["id"] for row in copied_turns[:-1]
    ]
    assert [row["fork_source_job_id"] for row in copied_turns] == [turn["id"] for turn in turns]
    read_job.assert_awaited_once_with(connection, copied_turns[-1]["id"])


def test_a_batch_of_copies_is_at_most_the_limit_unless_one_copy_is_longer() -> None:
    """Batches keep the copies' order; a copy longer than the limit goes alone."""
    copies: list[dict[str, Any]] = [
        {"ordinal": ordinal, "task_prompt": "p" * 20} for ordinal in range(1, 6)
    ]
    copies[2]["task_prompt"] = "p" * 500
    # The opening bracket, two copies, the comma between them and the closing one.
    limit = 2 * len(json.dumps(copies[0])) + 3

    batches = list(session_fork_module._copy_batches(copies, limit))

    assert [[row["ordinal"] for row in json.loads(batch)] for batch in batches] == [
        [1, 2],
        [3],
        [4, 5],
    ]
    assert [len(batch) <= limit for batch in batches] == [True, False, True]
