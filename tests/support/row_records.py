"""What a storage call locks and writes, as text that two runs give alike.

:func:`recorder` watches one call on a real database. The record has two parts:

* **locks**: the rows the call locked, in order, each with the strength of its lock. The call is
  paused after each of its statements, and a second connection asks which rows it can no longer
  lock. So a foreign key's check and a trigger's write count too. Rows that one statement locked
  have no order among themselves. A row the call inserted is not listed, since no other
  transaction can see it to wait for it, and neither is what a statement outside a transaction
  locks, since it has let go by the time it returns.
* **rows**: every row of any table that differs afterwards, column by column, whoever wrote it.

Ids, times and tokens differ between runs. :class:`_Names` replaces an id by the row's place among
its kind and a time by where it lies: before the call, during it, or so many seconds after it.
"""

from __future__ import annotations

import contextlib
import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, override

import asyncpg
from tests.support.db import db_config

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterable

#: A row: its table, and its primary key as JSON text.
type _Row = tuple[str, str]
type _Snapshot = dict[_Row, dict[str, Any]]

#: The strengths of a row lock, weakest first. A lock keeps others from as many strengths as its
#: place here, counted from the strongest.
_STRENGTHS = ("key share", "share", "no key update", "update")

#: Columns that say how often or in which transaction a row was written. How far one moves depends
#: on how many statements write the row, so the record says only that it moved.
_COUNTERS = frozenset({"revision", "change_xid"})

_KEYS_SQL = """
SELECT c.relname AS name, array_agg(a.attname::text ORDER BY a.attname) AS key
FROM pg_class c
JOIN pg_index i ON i.indrelid = c.oid AND i.indisprimary
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = ANY(i.indkey)
WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace
  AND c.relname <> 'alembic_version'
GROUP BY c.relname ORDER BY c.relname
"""


class _PausingConnection(asyncpg.Connection):
    """A connection that reports each statement it has run, before the caller goes on."""

    after_statement: Callable[[_PausingConnection], Awaitable[None]] | None = None

    async def _reported[T](self, statement: Awaitable[T]) -> T:
        result = await statement
        if self.after_statement is not None:
            await self.after_statement(self)
        return result

    @override
    async def execute(self, *args: Any, **kwargs: Any) -> str:
        return await self._reported(super().execute(*args, **kwargs))

    @override
    async def executemany(self, *args: Any, **kwargs: Any) -> None:
        return await self._reported(super().executemany(*args, **kwargs))

    @override
    async def fetch(self, *args: Any, **kwargs: Any) -> list[Any]:
        return await self._reported(super().fetch(*args, **kwargs))

    @override
    async def fetchrow(self, *args: Any, **kwargs: Any) -> Any:
        return await self._reported(super().fetchrow(*args, **kwargs))

    @override
    async def fetchval(self, *args: Any, **kwargs: Any) -> Any:
        return await self._reported(super().fetchval(*args, **kwargs))


@dataclass
class Recorder:
    """Watches the calls made through :attr:`pool` inside :meth:`watching`."""

    #: What the watched calls run on.
    pool: asyncpg.Pool
    _observer: asyncpg.Connection
    _keys: dict[str, list[str]]
    #: One list per transaction, of the rows that each of its statements locked.
    _transactions: list[list[dict[_Row, int]]] = field(default_factory=list)
    _held: dict[_Row, int] = field(default_factory=dict)
    _in_transaction: bool = False
    _locks_sql: str = ""
    _text: str | None = None

    @contextlib.asynccontextmanager
    async def watching(self) -> AsyncIterator[None]:
        """Record what the body does through :attr:`pool`."""
        self._transactions.clear()
        before = await self._snapshot()
        self._locks_sql = self._locks_statement({table for table, _ in before})
        started = await self._observer.fetchval("SELECT clock_timestamp()")
        yield
        ended = await self._observer.fetchval("SELECT clock_timestamp()")
        after = await self._snapshot()
        names = _Names(before, after, started, ended)
        self._text = (
            "\n".join([*self._locks(names), "", *_changes(before, after, names, self._keys)]) + "\n"
        )

    @property
    def text(self) -> str:
        """The record."""
        assert self._text is not None, "nothing was watched"
        return self._text

    async def _snapshot(self) -> _Snapshot:
        rows = await self._observer.fetch(
            " UNION ALL ".join(
                f"SELECT '{table}' AS name, {_key_sql(key)} AS key, row_to_json(t) AS row "
                f"FROM {table} t"
                for table, key in self._keys.items()
            )
        )
        return {(row["name"], row["key"]): json.loads(row["row"]) for row in rows}

    def _locks_statement(self, tables: set[str]) -> str:
        """The rows that are locked, with how many of the three stronger locks others cannot have."""
        parts = [
            (f"free_{number}_{asked}", table, strength.upper())
            for number, table in enumerate(sorted(tables))
            for asked, strength in enumerate(_STRENGTHS[1:])
        ]
        asked = ", ".join(
            f"{name} AS MATERIALIZED (SELECT {_key_sql(self._keys[table])} AS key "
            f"FROM {table} t FOR {strength} SKIP LOCKED)"
            for name, table, strength in parts
        )
        free = " UNION ALL ".join(
            f"SELECT '{table}' AS name, key FROM {name}" for name, table, _ in parts
        )
        every = " UNION ALL ".join(
            f"SELECT '{table}' AS name, {_key_sql(self._keys[table])} AS key FROM {table} t"
            for table in sorted(tables)
        )
        return (
            f"WITH {asked}, free AS ({free}) "
            "SELECT every_row.name, every_row.key, 3 - count(free.key) AS refused "
            f"FROM ({every}) every_row LEFT JOIN free USING (name, key) "
            "GROUP BY 1, 2 HAVING count(free.key) < 3"
        )

    async def _refuses_key_share(self, row: _Row) -> bool:
        """Whether nobody can have even the weakest lock on a row that the call has changed.

        ``SKIP LOCKED`` alone would hang here: the database takes this lock on the row as it was,
        then waits for the call to end if it has since locked its own new version more strongly.
        """
        table, key = row
        try:
            return not await self._observer.fetch(
                f"SELECT 1 FROM {table} t WHERE {_key_sql(self._keys[table])} = $1 "
                "FOR KEY SHARE SKIP LOCKED",
                key,
            )
        except asyncpg.LockNotAvailableError:
            return True

    async def look(self, conn: _PausingConnection) -> None:
        """Note the rows that the statement ``conn`` just ran has locked."""
        if not conn.is_in_transaction():
            self._in_transaction = False
            return
        if not self._in_transaction:
            self._in_transaction = True
            self._held = {}
            self._transactions.append([])
        locked = {
            (row["name"], row["key"]): row["refused"]
            for row in await self._observer.fetch(self._locks_sql)
        }
        for row, held in locked.items():
            if held == 3 and (self._held.get(row) == 4 or await self._refuses_key_share(row)):
                locked[row] = 4
        new = {row: held for row, held in locked.items() if held > self._held.get(row, 0)}
        self._held |= new
        if new:
            self._transactions[-1].append(new)

    def _locks(self, names: _Names) -> list[str]:
        lines = []
        for transaction in self._transactions:
            if not transaction:
                continue
            lines.append("locks, in order" if not lines else "locks of the next transaction")
            for statement in transaction:
                rows = sorted(
                    (table, names.of(table, key), _STRENGTHS[held - 1])
                    for (table, key), held in statement.items()
                )
                lines += [
                    f"{'  - ' if number == 0 else '    '}{table} {name}: {strength}"
                    for number, (table, name, strength) in enumerate(rows)
                ]
        return lines or ["locks nothing"]


def _key_sql(key: Iterable[str]) -> str:
    return f"jsonb_build_array({', '.join(f't.{column}' for column in key)})::text"


def _changes(
    before: _Snapshot, after: _Snapshot, names: _Names, keys: dict[str, list[str]]
) -> list[str]:
    entries = []
    for table, key in before.keys() | after.keys():
        old, new = before.get((table, key)), after.get((table, key))
        if old == new:
            continue
        row = f"{table} {names.of(table, key)}"
        if new is None:
            entries.append([f"{row}: deleted"])
        elif old is None:
            unsaid = keys[table] if names.by_place(table, key) else []
            entries.append([f"{row}: inserted", *_values(new, names, unsaid)])
        else:
            lines, again = _moves(old, new, names)
            renewed = f"renewed {', '.join(again)}"
            if lines:
                entries.append([f"{row}: updated", *lines, *([f"  {renewed}"] if again else [])])
            else:
                entries.append([f"{row}: {renewed}"])
    if not entries:
        return ["writes nothing"]
    return ["rows", *(line for entry in sorted(entries) for line in entry)]


def _values(row: dict[str, Any], names: _Names, unsaid: list[str]) -> list[str]:
    """The columns of a new row that hold something, those that hold the time in one line."""
    shown = {
        column: names.show(column, value)
        for column, value in row.items()
        if value is not None and column not in unsaid
    }
    now = [column for column, value in shown.items() if value == "now"]
    return [
        *(f"  {column}: {value}" for column, value in shown.items() if value != "now"),
        *([f"  now: {', '.join(now)}"] if now else []),
    ]


def _moves(old: dict[str, Any], new: dict[str, Any], names: _Names) -> tuple[list[str], list[str]]:
    """The columns of a row that changed, and those that only say that it was written again."""
    lines, again = [], []
    for column, value in new.items():
        if old[column] == value:
            continue
        was, now = names.show(column, old[column], new=False), names.show(column, value)
        if (was, now) == ("earlier", "now") or column in _COUNTERS:
            again.append(column)
        else:
            lines.append(f"  {column}: {was} -> {now}")
    return lines, again


_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?([+-]\d\d:\d\d|Z)")
#: A time inside a JSON value, as seconds since 1970.
_EPOCH = re.compile(r"\b\d{10}(\.\d+)?\b")
#: A UUID with or without its dashes, a shorter random part of an id, or a short digest.
_RANDOM = re.compile(
    r"(?<![0-9a-f])([0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32}|[0-9a-f]{24}"
    r"|[0-9a-f]{16})(?![0-9a-f])"
)


class _Names:
    """The stable name of each id and time in two snapshots."""

    def __init__(
        self, before: _Snapshot, after: _Snapshot, started: datetime, ended: datetime
    ) -> None:
        self._started, self._ended = started, ended
        #: What an id is called wherever a text holds it.
        self._texts: dict[str, str] = {}
        #: Attempts are named by a number, which means an attempt only in some columns.
        self._attempts: dict[int, str] = {}
        #: Rows without a telling key: those that were there by age, the new ones as such.
        self._places: dict[_Row, str] = {}
        rows: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
        for (table, key), row in (before | after).items():
            rows[table][key] = row
        self._name_turns(rows)
        for table, keys in sorted(rows.items()):
            unnamed = sorted(
                (key for key in keys if self._is_untold(table, key)),
                key=lambda key: _age(keys[key]),
            )
            there = [key for key in unnamed if (table, key) in before]
            made = [key for key in unnamed if (table, key) not in before]
            places = {key: f"#{number}" for number, key in enumerate(there, 1)}
            places |= {
                key: "new" if len(made) == 1 else f"new-{number}"
                for number, key in enumerate(made, 1)
            }
            for key, place in places.items():
                self._places[(table, key)] = place
                [value] = json.loads(key)
                if isinstance(value, str):
                    self._texts[value] = f"{table.removeprefix('agent_')} {place}"

    def _name_turns(self, rows: dict[str, dict[str, dict[str, Any]]]) -> None:
        """Chats and goals by age, and turns and attempts by their numbers."""
        chats = sorted(rows["agent_threads"].values(), key=lambda row: row["created_at"])
        for number, chat in enumerate(chats, 1):
            self._texts[chat["id"]] = f"chat-{number}"
        turns = sorted(rows["agent_jobs"].values(), key=lambda row: row["created_at"])
        for turn in turns:
            chat = self._texts[turn["thread_id"]]
            prefix = "" if chat == "chat-1" else f"{chat}-"
            self._texts[turn["id"]] = f"{prefix}turn-{turn['turn_no']}"
        goals = dict.fromkeys(row["goal_id"] for row in [*turns, *chats] if row["goal_id"])
        self._texts |= {goal: f"goal-{number}" for number, goal in enumerate(goals, 1)}
        for attempt in rows["agent_attempts"].values():
            turn_name = self._texts[attempt["job_id"]]
            self._attempts[attempt["id"]] = f"{turn_name}-attempt-{attempt['attempt_no']}"

    def _is_untold(self, table: str, key: str) -> bool:
        """Whether the row's key is a count or random, so that it tells a reader nothing."""
        values = json.loads(key)
        if table == "agent_attempts" or len(values) != 1 or str(values[0]) in self._texts:
            return False
        return isinstance(values[0], int) or bool(_RANDOM.search(str(values[0])))

    def by_place(self, table: str, key: str) -> bool:
        """Whether the row is named by its place among the others of its table."""
        return (table, key) in self._places

    def of(self, table: str, key: str) -> str:
        """The name of a row."""
        if self.by_place(table, key):
            return self._places[(table, key)]
        values = json.loads(key)
        if table == "agent_attempts":
            return self._attempts[values[0]]
        return " ".join(self._words(str(value)) for value in values)

    def show(self, column: str, value: Any, *, new: bool = True) -> str:
        """A column's value as JSON, with stable names in it; ``new`` if the call wrote it."""
        if column.endswith("attempt_id") and value in self._attempts:
            return self._attempts[value]
        if isinstance(value, str) and _TIME.fullmatch(value):
            return self._time(datetime.fromisoformat(value), new=new)
        text = self._words(json.dumps(value, ensure_ascii=False))
        if isinstance(value, dict):
            text = _EPOCH.sub(
                lambda found: self._time(datetime.fromtimestamp(float(found[0]), UTC), new=new),
                text,
            )
        return text

    def _words(self, text: str) -> str:
        for value in sorted(self._texts, key=len, reverse=True):
            text = text.replace(value, self._texts[value])
        return _RANDOM.sub("random", text)

    def _time(self, moment: datetime, *, new: bool) -> str:
        if moment < self._started:
            return "earlier"
        if moment <= self._ended:
            return "now"
        # A deadline is counted from some moment of the call, and the call may take longer than a
        # second under load: of the whole seconds it can be, the roundest.
        least = math.ceil((moment - self._ended).total_seconds())
        most = math.floor((moment - self._started).total_seconds())
        if not new or least > most:
            return "later"
        return f"in {max(range(least, most + 1), key=lambda seconds: math.gcd(seconds, 3600))} s"


def _age(row: dict[str, Any]) -> tuple[str, int, int, str]:
    key = row.get("id")
    counted = key if isinstance(key, int) else 0
    return str(row.get("created_at")), row.get("position") or 0, counted, str(key)


@contextlib.asynccontextmanager
async def recorder(observing: asyncpg.Pool) -> AsyncIterator[Recorder]:
    """A recorder over this worker's test database, which ``observing`` is a pool of."""
    async with observing.acquire() as observer:
        # Only a lock of the paused call can hold up the observer, so a longer wait tells no more.
        await observer.execute("SET lock_timeout = '20ms'")
        keys = {row["name"]: row["key"] for row in await observer.fetch(_KEYS_SQL)}
        made: list[Recorder] = []

        async def prepare(conn: _PausingConnection) -> None:
            conn.after_statement = lambda watched: made[0].look(watched)

        async with asyncpg.create_pool(
            **db_config(),
            min_size=1,
            max_size=2,
            connection_class=_PausingConnection,
            init=prepare,
        ) as pool:
            made.append(Recorder(pool, observer, keys))
            yield made[0]
