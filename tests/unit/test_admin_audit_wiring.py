"""The admin audit trail, checked through the assembly rather than a stand-in."""

from __future__ import annotations

from typing import Any, cast

from cloud_agent.api.deps import log_admin_action
from cloud_agent.storage.assembly import Storage


class _Savepoint:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *exc: object) -> bool:
        return False


class _RecordingConnection:
    def __init__(self, calls: list[tuple[str, tuple[Any, ...]]]) -> None:
        self._calls = calls

    def transaction(self) -> _Savepoint:
        return _Savepoint()

    async def fetch(self, sql: str, *args: Any) -> list[Any]:
        self._calls.append((sql, args))
        return []

    async def fetchval(self, sql: str, *args: Any) -> int:
        self._calls.append((sql, args))
        return len(self._calls)


class _RecordingAcquire:
    def __init__(self, calls: list[tuple[str, tuple[Any, ...]]]) -> None:
        self._calls = calls

    async def __aenter__(self) -> _RecordingConnection:
        return _RecordingConnection(self._calls)

    async def __aexit__(self, *exc: object) -> bool:
        return False


class _RecordingPool:
    """Enough of an asyncpg pool for the repository to reach its INSERT."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...]]] = []

    def acquire(self) -> _RecordingAcquire:
        return _RecordingAcquire(self.calls)


def _assembled_storage(pool: _RecordingPool) -> Storage:
    return Storage(cast("Any", pool))


async def test_an_admin_action_reaches_the_assembled_trail() -> None:
    """The write this file is named for: assembly in, INSERT out."""
    pool = _RecordingPool()
    storage = _assembled_storage(pool)

    await log_admin_action(
        storage,
        "203.0.113.9",
        "agent.runner_host.drain",
        {"host": "runner-a"},
        actor_id="admin-1",
    )

    assert len(pool.calls) == 1, (
        "an admin action reached no INSERT — the recorder was looked up on the "
        "assembly, which exposes it as ``store.audit.record_admin_action``"
    )
    sql, args = pool.calls[0]
    assert "INSERT INTO agent_admin_audit_log" in sql
    assert args == (
        "agent.runner_host.drain",
        "admin-1",
        "203.0.113.9",
        None,
        '{"host": "runner-a"}',
        True,
        None,  # actor_label: "admin-1" names no account
        "host",
        "runner-a",
        None,
        None,
        "applied",
        None,
        None,
    )
