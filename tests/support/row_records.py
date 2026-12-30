"""What a storage call locks and writes, as text that two runs give alike.

:func:`recorder` watches one call on a real database. The record has two parts:

* **locks**: the rows the call locked, in order, each with the strength of its lock. The call is
  paused after each of its statements, and a second connection asks which rows it can no longer
  lock. So a foreign key's check and a trigger's write count too. Rows that one statement locked
  have no order among themselves. A row the call inserted is not listed, since no other
  transaction can see it to wait for it, and neither is what a statement outside a transaction
  locks, since it has let go by the time it returns. Advisory locks are listed without their keys,
  which are hashes. Locks on whole tables are not listed.
* **rows**: every row of any table that differs afterwards, column by column, whoever wrote it.

Ids, times and tokens differ between runs. :class:`_Names` replaces an id by the row's place among
its kind, any other random value by a number, and a time by where it lies: before the call, during
it, or so many seconds after it. An earlier time that the call wrote is named by the column that
held it.

What the recorder cannot tell, it refuses: a call that uses two connections or runs a statement
through a cursor, two rows with nothing to tell them apart, and a delay it does not know.
"""

from __future__ import annotations

import contextlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, NoReturn, override

import asyncpg
from tests.support.db import db_config

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Iterable

#: A row: its table, and its primary key as JSON text.
type _Row = tuple[str, str]
type _Snapshot = dict[_Row, dict[str, Any]]

#: The strengths of a row lock, weakest first. A lock keeps others from as many strengths as its
#: place here, counted from the strongest.
_STRENGTHS = ("key share", "share", "no key update", "update")

#: Columns that say how often or in which transaction a row was written. How far one moves depends
#: on how many statements write the row, so the record says only that it moved.
_COUNTERS = frozenset({"revision", "change_xid"})

#: The column of a table that puts its rows in order. It counts on from one test to the next, so the
#: record says the row's place instead.
_ORDERED_BY = {"agent_pending_messages": "position"}

#: Tables whose rows are named by what they say, in this column. A step before the call may add such
#: a row at any time, and that must not give the others another number.
_TOLD_BY = {"agent_admin_audit_log": "action"}

_KEYS_SQL = """
SELECT c.relname AS name, array_agg(a.attname::text ORDER BY a.attname) AS key
FROM pg_class c
JOIN pg_index i ON i.indrelid = c.oid AND i.indisprimary
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = ANY(i.indkey)
WHERE c.relkind = 'r' AND c.relnamespace = 'public'::regnamespace
  AND c.relname <> 'alembic_version'
GROUP BY c.relname ORDER BY c.relname
"""

_ADVISORY_LOCKS_SQL = """
SELECT concat_ws('/', classid, objid, objsubid) AS key,
       CASE mode WHEN 'ShareLock' THEN 'share' ELSE 'exclusive' END AS strength
FROM pg_locks WHERE locktype = 'advisory' AND granted AND pid = $1
ORDER BY strength, classid, objid, objsubid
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

    def _refused(self, *_args: Any, **_kwargs: Any) -> NoReturn:
        raise AssertionError("the recorder does not see what this statement locks")

    prepare = cursor = fetchmany = _refused
    copy_from_table = copy_from_query = copy_to_table = copy_records_to_table = _refused


@dataclass
class Recorder:
    """Watches the calls made through :attr:`pool` inside :meth:`watching`."""

    #: What the watched calls run on.
    pool: asyncpg.Pool
    _observer: asyncpg.Connection
    _keys: dict[str, list[str]]
    _delays_s: Collection[int]
    #: One list per transaction, of the rows that each of its statements locked, and the strengths
    #: of the advisory locks it took.
    _transactions: list[list[tuple[dict[_Row, int], list[str]]]] = field(default_factory=list)
    _held: dict[_Row, int] = field(default_factory=dict)
    _held_advisory: set[tuple[str, str]] = field(default_factory=set)
    _in_transaction: bool = False
    #: The one connection that a watched call may use.
    _connection: _PausingConnection | None = None
    _used_two: bool = False
    _locks_sql: str = ""
    _text: str | None = None

    @contextlib.asynccontextmanager
    async def watching(self) -> AsyncIterator[None]:
        """Record what the body does through :attr:`pool`."""
        self._transactions.clear()
        self._connection = None
        before = await self._snapshot()
        self._locks_sql = self._locks_statement({table for table, _ in before})
        started = await self._observer.fetchval("SELECT clock_timestamp()")
        yield
        # Again here, in case the call caught what ``look`` raised.
        self._refuse_two_connections()
        ended = await self._observer.fetchval("SELECT clock_timestamp()")
        after = await self._snapshot()
        names = _Names(before, after, started, ended, self._delays_s, self._keys)
        lines = [*self._locks(names), "", *_changes(before, after, names, self._keys)]
        self._text = _numbered("\n".join(lines)) + "\n"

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
        With the table's lock in hand, only the call can hold up the query, so a longer wait tells
        no more.
        """
        table, key = row
        async with self._observer.transaction():
            await self._observer.execute(f"LOCK TABLE {table} IN ROW SHARE MODE")
            await self._observer.execute("SET LOCAL lock_timeout = '20ms'")
            try:
                async with self._observer.transaction():
                    return not await self._observer.fetch(
                        f"SELECT 1 FROM {table} t WHERE {_key_sql(self._keys[table])} = $1 "
                        "FOR KEY SHARE SKIP LOCKED",
                        key,
                    )
            except asyncpg.LockNotAvailableError:
                return True

    def _refuse_two_connections(self) -> None:
        assert not self._used_two, "the call used two connections: whose locks are whose?"

    async def look(self, conn: _PausingConnection) -> None:
        """Note the rows that the statement ``conn`` just ran has locked."""
        self._connection = self._connection or conn
        self._used_two = self._used_two or conn is not self._connection
        self._refuse_two_connections()
        if not conn.is_in_transaction():
            self._in_transaction = False
            return
        if not self._in_transaction:
            self._in_transaction = True
            self._held, self._held_advisory = {}, set()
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
        advisory = [
            (row["key"], row["strength"])
            for row in await self._observer.fetch(_ADVISORY_LOCKS_SQL, conn.get_server_pid())
            if (row["key"], row["strength"]) not in self._held_advisory
        ]
        self._held_advisory.update(advisory)
        if new or advisory:
            self._transactions[-1].append((new, [strength for _, strength in advisory]))

    def _locks(self, names: _Names) -> list[str]:
        lines = []
        for transaction in self._transactions:
            if not transaction:
                continue
            lines.append("locks, in order" if not lines else "locks of the next transaction")
            for rows, advisory in transaction:
                locks = [
                    *(f"advisory lock: {strength}" for strength in advisory),
                    *sorted(
                        f"{table} {names.of(table, key)}: {_STRENGTHS[held - 1]}"
                        for (table, key), held in rows.items()
                    ),
                ]
                lines += [
                    f"{'  - ' if number == 0 else '    '}{lock}"
                    for number, lock in enumerate(locks)
                ]
        return lines or ["locks nothing"]


def _key_sql(key: Iterable[str]) -> str:
    return f"jsonb_build_array({', '.join(f't.{column}' for column in key)})::text"


def _changes(
    before: _Snapshot, after: _Snapshot, names: _Names, keys: dict[str, list[str]]
) -> list[str]:
    entries: dict[str, list[str]] = {}
    for table, key in before.keys() | after.keys():
        old, new = before.get((table, key)), after.get((table, key))
        if old == new:
            continue
        row = f"{table} {names.of(table, key)}"
        if new is None:
            entry = [f"{row}: deleted"]
        elif old is None:
            unsaid = keys[table] if names.by_place(table, key) else []
            entry = [f"{row}: inserted", *_values((table, key), new, names, unsaid)]
        else:
            lines, again = _moves((table, key), old, new, names)
            renewed = f"renewed {', '.join(again)}"
            entry = (
                [f"{row}: updated", *lines, *([f"  {renewed}"] if again else [])]
                if lines
                else [f"{row}: {renewed}"]
            )
        place = _UNNUMBERED.sub("random", row)
        assert place not in entries, f"two rows are called {place}"
        entries[place] = entry
    if not entries:
        return ["writes nothing"]
    return ["rows", *(line for _, entry in sorted(entries.items()) for line in entry)]


def _values(row: _Row, values: dict[str, Any], names: _Names, unsaid: list[str]) -> list[str]:
    """The columns of a new row that hold something, those that hold the time in one line."""
    shown = {
        column: names.show(row, column, value)
        for column, value in values.items()
        if value is not None and column not in unsaid
    }
    now = [column for column, value in shown.items() if value == "now"]
    return [
        *(f"  {column}: {value}" for column, value in shown.items() if value != "now"),
        *([f"  now: {', '.join(now)}"] if now else []),
    ]


def _moves(
    row: _Row, old: dict[str, Any], new: dict[str, Any], names: _Names
) -> tuple[list[str], list[str]]:
    """The columns of a row that changed, and those that only say that it was written again."""
    lines, again = [], []
    for column, value in new.items():
        if old[column] == value:
            continue
        was, now = names.show(row, column, old[column], new=False), names.show(row, column, value)
        if (was, now) == ("earlier", "now") or column in _COUNTERS:
            again.append(column)
        else:
            lines.append(f"  {column}: {was} -> {now}")
    return lines, again


_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?([+-]\d\d:\d\d|Z)")
#: A time inside a JSON value, as seconds since 1970, with its name there.
_EPOCH = re.compile(r'(?<=")(\w+)": (\d{10}(?:\.\d+)?)\b')
#: A UUID with or without its dashes, a shorter random part of an id, or a short digest.
_RANDOM = re.compile(
    r"(?<![0-9a-f])([0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}|[0-9a-f]{32}|[0-9a-f]{24}"
    r"|[0-9a-f]{16})(?![0-9a-f])"
)
#: A random value on its way to :func:`_numbered`.
_UNNUMBERED = re.compile("\x00([^\x00]*)\x00")


def _numbered(text: str) -> str:
    """``text`` with each random value called by a number, the same wherever the value stands."""
    numbers: dict[str, int] = {}
    return _UNNUMBERED.sub(
        lambda found: f"random-{numbers.setdefault(found[1], len(numbers) + 1)}", text
    )


class _Names:
    """The stable name of each id and time in two snapshots."""

    def __init__(
        self,
        before: _Snapshot,
        after: _Snapshot,
        started: datetime,
        ended: datetime,
        delays_s: Collection[int],
        keys: dict[str, list[str]],
    ) -> None:
        self._before, self._after, self._keys = before, after, keys
        self._started, self._ended, self._delays_s = started, ended, delays_s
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
            unnamed = _by_age(
                table, {key: row for key, row in keys.items() if self._is_untold(table, key)}
            )
            there = [key for key in unnamed if (table, key) in before]
            made = [key for key in unnamed if (table, key) not in before]
            places = {key: f"#{number}" for number, key in enumerate(there, 1)}
            if column := _TOLD_BY.get(table):
                said = {key: str(keys[key][column]) for key in there}
                often = Counter(said.values())
                places = {
                    key: text if often[text] == 1 else f"{text} {places[key]}"
                    for key, text in said.items()
                }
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
        chats = [rows["agent_threads"][key] for key in _by_age("chats", rows["agent_threads"])]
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
        if table == "agent_attempts" or "attempt_id" in self._keys[table]:
            return False
        if len(values) != 1 or str(values[0]) in self._texts:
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
        return " ".join(
            self._attempts[value] if column == "attempt_id" else self._words(str(value))
            for column, value in zip(self._keys[table], values, strict=True)
        )

    def show(self, row: _Row, column: str, value: Any, *, new: bool = True) -> str:
        """A row's value as JSON, with stable names in it; ``new`` if the call wrote it."""
        if column.endswith("attempt_id") and value in self._attempts:
            return self._attempts[value]
        if _ORDERED_BY.get(row[0]) == column:
            rows = self._after if new else self._before
            order = sorted(held[column] for (table, _), held in rows.items() if table == row[0])
            return f"{order.index(value) + 1} of {len(order)}"
        if isinstance(value, str) and _TIME.fullmatch(value):
            source = self._source(row, value) if new else ""
            return self._time(datetime.fromisoformat(value), new=new, source=source)
        text = self._words(json.dumps(value, ensure_ascii=False))
        if not isinstance(value, dict):
            return text
        # The times that the column held before, by their names there.
        was = json.dumps(self._before.get(row, {}).get(column)) if new else ""
        held = {second: name for name, second in _EPOCH.findall(was)}
        return _EPOCH.sub(
            lambda found: (
                f'{found[1]}": '
                + self._time(
                    datetime.fromtimestamp(float(found[2]), UTC),
                    new=new,
                    source=held.get(found[2], ""),
                )
            ),
            text,
        )

    def _source(self, row: _Row, value: str) -> str:
        """The columns that held this very time before the call: the row's own, or another's."""
        own = [column for column, held in self._before.get(row, {}).items() if held == value]
        return ", ".join(own) or ", ".join(
            sorted(
                f"{table} {self.of(table, key)} {column}"
                for (table, key), values in self._before.items()
                for column, held in values.items()
                if held == value
            )
        )

    def _words(self, text: str) -> str:
        for value in sorted(self._texts, key=len, reverse=True):
            text = text.replace(value, self._texts[value])
        return _RANDOM.sub(lambda found: f"\x00{found[0]}\x00", text)

    def _time(self, moment: datetime, *, new: bool, source: str = "") -> str:
        if moment < self._started:
            return f"= {source}" if source else "earlier"
        if moment <= self._ended:
            return "now"
        if not new:
            return "later"
        # A deadline is counted from some moment of the call, and a call can take seconds under load.
        delays = [
            delay
            for delay in sorted(self._delays_s)
            if self._started <= moment - timedelta(seconds=delay) <= self._ended
        ]
        after = (moment - self._ended).total_seconds()
        assert len(delays) == 1, (
            f"a time {after:.3f} s after the call is {delays or 'none'} of the known delays "
            f"{sorted(self._delays_s)} s"
        )
        return f"in {delays[0]} s"


def _by_age(kind: str, rows: dict[str, dict[str, Any]]) -> list[str]:
    """The keys of ``rows``, oldest first."""

    def age(key: str) -> tuple[str, int, int]:
        row = rows[key]
        counted = row.get("id")
        return (
            str(row.get("created_at")),
            row.get("position") or 0,
            counted if isinstance(counted, int) else 0,
        )

    ages = {key: age(key) for key in rows}
    assert len(set(ages.values())) == len(ages), f"nothing tells which of two {kind} is older"
    return sorted(ages, key=ages.__getitem__)


@contextlib.asynccontextmanager
async def recorder(
    observing: asyncpg.Pool, *, delays_s: Collection[int]
) -> AsyncIterator[Recorder]:
    """A recorder over this worker's test database, which ``observing`` is a pool of.

    ``delays_s`` are the seconds by which the watched calls set a time in the future.
    """
    async with observing.acquire() as observer:
        # Autovacuum holds a table for a moment, and a call that locks one would do so for good.
        await observer.execute("SET lock_timeout = '10s'")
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
            made.append(Recorder(pool, observer, keys, delays_s))
            yield made[0]
