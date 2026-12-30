"""Migration-chain hygiene: one head, unique numbers, no orphaned tables, no undocumented ones.

Both failure modes are quiet, which is why they are pinned:

* **A duplicate revision number** is legal to Alembic -- revisions are keyed by
  the full id, not the number -- so two branches that pick the same number
  both apply. The cost is human: "which file is 0143?" becomes ambiguous in
  review and in the release manifest's ``database_revision``, and merging the
  branches needs a merge revision. Nothing else notices, so this does.

* **An orphaned table** is a table the chain creates and nothing ever reads.
  It is harmless in production and it is a lie in the schema: a reader of the
  baseline sees a feature that no longer exists.

The distinction this file cares about is *live* versus *created*. A table the
baseline creates and a later revision drops is history, correct and finished:
``0142`` drops the two identity namespace tables the baseline still creates.
Only a table that is still standing after the last revision can be an orphan,
so the set is computed by replaying the chain rather than by scanning for
``CREATE TABLE``.
"""

from __future__ import annotations

import ast
import collections
import contextlib
import re
import runpy
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

REPO = Path(__file__).resolve().parents[2]
VERSIONS = REPO / "apps/backend/migrations/versions"
BASELINE_PARTS = VERSIONS / "baseline"
BACKEND = REPO / "apps" / "backend"
MIGRATIONS = BACKEND / "migrations"

#: Revision-number collisions resolved by hand, each the number and the
#: revisions that share it. Listed so a *new* collision fails while a known one
#: stays documented. The squash into the baseline left none.
KNOWN_NUMBER_COLLISIONS: dict[str, tuple[str, ...]] = {}

#: Tables the chain leaves standing that no Python code reads. Each needs a
#: reason, because "nobody got to it" is how the next one gets added.
KNOWN_ORPHANS: dict[str, str] = {
    "agent_attempt_context_profiles": "read and written only by the release before context totals",
    "agent_attempt_thread_stats": "read and written only by the release before agent_attempt_totals",
}


def _revision_pair(path: Path) -> tuple[str, tuple[str, ...]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    values: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            target = getattr(node.targets[0], "id", None)
            if target in ("revision", "down_revision"):
                values[target] = ast.literal_eval(node.value)
    parents = values.get("down_revision")
    if parents is None:
        parent_tuple: tuple[str, ...] = ()
    elif isinstance(parents, str):
        parent_tuple = (parents,)
    else:
        parent_tuple = tuple(parents)  # type: ignore[arg-type]
    return str(values["revision"]), parent_tuple


def _chain() -> dict[str, tuple[Path, tuple[str, ...]]]:
    chain: dict[str, tuple[Path, tuple[str, ...]]] = {}
    for path in sorted(VERSIONS.glob("*.py")):
        revision, parents = _revision_pair(path)
        chain[revision] = (path, parents)
    return chain


def _upgrade_text(path: Path) -> str:
    """The string literals an ``upgrade()`` runs, in order, and nothing from ``downgrade()``.

    See ``test_lifecycle_vocabulary`` for why the split matters: a migration
    re-creates in ``downgrade()`` what ``upgrade()`` removed (``0142`` does), so a
    whole-file scan reads the reverse migration as the forward one. What
    ``upgrade()`` calls runs with it: a module-level helper is read where it is
    called, and so is a module-level string it names.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    strings = {
        node.targets[0].id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }
    literals: list[str] = []

    def read(node: ast.AST, calling: frozenset[str]) -> None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            literals.append(node.value)
            return
        if isinstance(node, ast.Name) and node.id in strings:
            literals.append(strings[node.id])
            return
        for child in ast.iter_child_nodes(node):
            read(child, calling)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            helper = functions.get(node.func.id)
            if helper is not None and helper.name not in calling:
                for statement in helper.body:
                    read(statement, calling | {helper.name})

    upgrade = functions.get("upgrade")
    if upgrade is None:
        return ""
    for statement in upgrade.body:
        read(statement, frozenset({"upgrade"}))
    return "\n".join(literals)


def _baseline_text() -> str:
    """What the baseline creates: its statements live in ``baseline/``, one module per domain."""
    return "\n".join(
        part.read_text(encoding="utf-8") for part in sorted(BASELINE_PARTS.glob("*.py"))
    )


def _live_tables() -> set[str]:
    """Tables standing after the last revision, computed by replaying the chain."""
    return set(_replay())


def _replay() -> dict[str, str]:
    """Each table standing after the last revision, and the file under ``versions/`` creating it.

    That file is the baseline part for a table the baseline creates, and the
    revision's own file for a table a later revision creates.
    """
    chain = _chain()
    ordered: list[str] = []
    done: set[str] = set()
    while len(ordered) < len(chain):
        progressed = False
        for revision, (_, parents) in chain.items():
            if revision in done or not all(parent in done for parent in parents):
                continue
            ordered.append(revision)
            done.add(revision)
            progressed = True
        assert progressed, "the migration chain has a cycle or a missing parent"

    live: dict[str, str] = {}
    for revision in ordered:
        path = chain[revision][0]
        sources = (
            [(path.name, _upgrade_text(path))]
            if chain[revision][1]
            else [
                (f"{BASELINE_PARTS.name}/{part.name}", part.read_text(encoding="utf-8"))
                for part in sorted(BASELINE_PARTS.glob("*.py"))
            ]
        )
        for source, body in sources:
            for match in re.finditer(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+)", body):
                live[match.group(1)] = source
            # One DROP may name several tables, as tables that reference each other must.
            for match in re.finditer(r"DROP TABLE (?:IF EXISTS )?(\w+(?:\s*,\s*\w+)*)", body):
                for table in re.split(r"\s*,\s*", match.group(1)):
                    live.pop(table, None)
    return live


def _backend_source() -> str:
    """The service code, without the revisions: a table they create is not read."""
    return "\n".join(
        path.read_text(encoding="utf-8")
        for path in BACKEND.rglob("*.py")
        if "__pycache__" not in str(path) and not path.is_relative_to(MIGRATIONS)
    )


# ── the chain's shape ─────────────────────────────────────────────────────


def test_the_chain_runs_from_the_baseline_to_exactly_one_head() -> None:
    """Every revision is reached from the one root, and the chain ends in one head.

    A ``down_revision`` naming no file, or a revision off to the side, would be
    silently skipped by ``upgrade head``. Two heads make ``alembic upgrade head``
    ambiguous and deploys non-deterministic.
    """
    chain = _chain()
    for path, parents in chain.values():
        for parent in parents:
            assert parent in chain, (
                f"{path.name} revises {parent!r}, which no revision file declares"
            )
    roots = [revision for revision, (_, parents) in chain.items() if not parents]
    assert roots == ["0141_schema_baseline"], roots
    reachable = {"0141_schema_baseline"}
    while True:
        newly = {
            revision
            for revision, (_, parents) in chain.items()
            if parents and set(parents) <= reachable
        }
        updated = reachable | newly
        if updated == reachable:
            break
        reachable = updated
    assert reachable == set(chain), f"unreachable revisions: {sorted(set(chain) - reachable)}"
    parents = {parent for _, revision_parents in chain.values() for parent in revision_parents}
    heads = [revision for revision in chain if revision not in parents]
    assert len(heads) == 1, f"the chain has {len(heads)} heads: {sorted(heads)}"


def test_no_revision_number_is_used_twice_without_being_known() -> None:
    """A new collision means two branches picked the same number again.

    Alembic tolerates it (ids are the key, not numbers), so nothing else in the
    system notices until a human reads the directory. Reusing a number makes
    "which file is 0046?" ambiguous in review, in this file, and in the release
    manifest's ``database_revision`` when someone pastes a short form. The
    comparison is exact, so a register entry whose collision was fixed fails as
    well: silence about fixed problems is worse.
    """
    numbers = collections.defaultdict(list)
    for path in VERSIONS.glob("*.py"):
        revision, _ = _revision_pair(path)
        numbers[revision.split("_")[0]].append(revision)
    found = {
        number: tuple(sorted(revisions))
        for number, revisions in numbers.items()
        if len(revisions) > 1
    }
    assert found == KNOWN_NUMBER_COLLISIONS, (
        "the set of duplicated revision numbers changed. Absorb the new pair into "
        "KNOWN_NUMBER_COLLISIONS with a note, renumber it, or drop an entry that no "
        f"longer collides: {found}"
    )


#: Statements that lock a table the running control plane may be writing.
_LOCKING_SQL = re.compile(
    r"\b(?:(?:ALTER|DROP|LOCK) TABLE|REFERENCES|TRUNCATE|ALTER INDEX"
    r"|CREATE (?:OR REPLACE )?(?:CONSTRAINT )?TRIGGER|DROP TRIGGER"
    r"|(?:CREATE (?:UNIQUE )?INDEX|DROP INDEX|REINDEX \w+)(?! CONCURRENTLY))\b",
    re.IGNORECASE,
)
_SET_LOCK_TIMEOUT = re.compile(
    r"^SET (LOCAL |SESSION )?lock_timeout\s*(?:=|TO)\s*'?(\w+) ?(\w*)'?$", re.IGNORECASE
)
_RESET_LOCK_TIMEOUT = re.compile(r"^RESET (?:lock_timeout|ALL)$", re.IGNORECASE)


def _is_a_limit(value: str, unit: str) -> bool:
    """Whether it ends the wait, within five seconds: ``0`` and ``DEFAULT`` wait forever."""
    number = re.fullmatch(r"(\d+)(ms|s|)", value + unit)
    return number is not None and 0 < int(number[1]) * (1000 if number[2] == "s" else 1) <= 5000


class _RecordingOp:
    """Stands in for ``alembic.op``: keeps what a revision runs without a limit on its wait.

    It follows PostgreSQL: ``SET LOCAL`` ends with its transaction and does nothing in an
    autocommit block, ``SET`` lasts for the connection, which later revisions use too.
    """

    def __init__(self) -> None:
        self.unlimited: list[str] = []
        #: Whether a limit set for the connection is still on it.
        self.leaks = False
        self._local: bool | None = None
        self._autocommit = False

    def execute(self, statement: object, *_args: object, **_kwargs: object) -> None:
        for part in re.sub(r"--.*", "", str(statement)).split(";"):
            self._run(" ".join(part.split()))

    def _run(self, sql: str) -> None:
        if setting := _SET_LOCK_TIMEOUT.match(sql):
            limited = _is_a_limit(setting[2], setting[3])
            if (setting[1] or "").strip().upper() != "LOCAL":
                self.leaks, self._local = limited, None
            elif not self._autocommit:
                self._local = limited
        elif _RESET_LOCK_TIMEOUT.match(sql):
            self.leaks, self._local = False, None
        elif _LOCKING_SQL.search(sql):
            self._lock(sql)

    def _lock(self, what: str) -> None:
        if not (self.leaks if self._local is None else self._local):
            self.unlimited.append(what[:80])

    def get_bind(self) -> _RecordingOp:
        return self

    get_context = get_bind

    @contextlib.contextmanager
    def autocommit_block(self) -> Iterator[None]:
        self._local, self._autocommit = None, True
        yield
        self._autocommit = False

    def __getattr__(self, name: str) -> Callable[..., None]:
        """``op.add_column`` and the like, each taken for a lock unless it is concurrent."""

        def call(*args: object, **kwargs: object) -> None:
            if not kwargs.get("postgresql_concurrently"):
                self._lock(f"op.{name}{args}")

        return call


def _recorded_upgrade(path: Path) -> _RecordingOp:
    """What ``upgrade()`` of this revision runs, helpers, constants and loops included."""
    revision = runpy.run_path(str(path))
    recording = _RecordingOp()
    revision["upgrade"].__globals__["op"] = recording
    revision["upgrade"]()
    return recording


def test_a_revision_that_locks_a_table_first_limits_its_wait() -> None:
    """Behind one open transaction, a waiting ALTER TABLE or foreign key stops every later write.

    The database is migrated while the previous control plane serves, so a revision gives up after
    a few seconds instead. Those up to ``0183`` are older than the rule.
    """
    recorded = {
        path.name: _recorded_upgrade(path)
        for revision, (path, _) in _chain().items()
        if revision[:4] > "0183"
    }
    unlimited = {name: upgrade.unlimited for name, upgrade in recorded.items() if upgrade.unlimited}
    assert not unlimited, (
        "op.execute(\"SET LOCAL lock_timeout = '5s'\") has to come before these, and again after "
        "an autocommit block; inside one, SET lock_timeout before and RESET lock_timeout after: "
        f"{unlimited}"
    )
    leaking = [name for name, upgrade in recorded.items() if upgrade.leaks]
    assert not leaking, f"RESET lock_timeout is missing at the end of: {leaking}"


_LIMIT = "op.execute(\"SET LOCAL lock_timeout = '5s'\")"
_ALTER = "op.execute('ALTER TABLE t ADD COLUMN c TEXT')"
_BLOCK = "with op.get_context().autocommit_block():"


@pytest.mark.parametrize(
    ("body", "unlimited"),
    [
        ([_LIMIT, _ALTER], 0),
        ([_ALTER, _LIMIT], 1),
        (["op.execute('set local lock_timeout to 5000')", _ALTER.lower()], 0),
        ([_ALTER.lower()], 1),
        (["op.execute('SET LOCAL lock_timeout = 0')", _ALTER], 1),
        (["op.execute(\"SET LOCAL lock_timeout = '0s'\")", _ALTER], 1),
        (["op.execute('SET LOCAL lock_timeout = DEFAULT')", _ALTER], 1),
        (["op.execute(\"SET LOCAL lock_timeout = '1h'\")", _ALTER], 1),
        ([_LIMIT, f"{_BLOCK} pass", _ALTER], 1),
        ([_LIMIT, f"{_BLOCK} pass", _LIMIT, _ALTER], 0),
        ([_LIMIT, f"{_BLOCK} {_ALTER}"], 1),
        ([f"{_BLOCK} {_LIMIT}; {_ALTER}"], 1),
        (
            [
                f"{_BLOCK} op.execute(\"SET lock_timeout = '5s'\"); {_ALTER}; "
                "op.execute('RESET lock_timeout')",
                _ALTER,
            ],
            1,
        ),
        (["op.execute('create index i on t (c)')"], 1),
        (["op.execute('CREATE UNIQUE INDEX i ON t (c)')"], 1),
        (["op.execute('DROP INDEX IF EXISTS i')"], 1),
        (["op.execute('CREATE TRIGGER g BEFORE UPDATE ON t EXECUTE FUNCTION f()')"], 1),
        (["op.execute('TRUNCATE t')"], 1),
        (["op.execute('ALTER\\n  TABLE t DROP c')"], 1),
        ([f"{_BLOCK} op.execute('CREATE INDEX CONCURRENTLY i ON t (c)')"], 0),
        ([f"{_BLOCK} op.execute('DROP INDEX CONCURRENTLY IF EXISTS i')"], 0),
        (["op.add_column('t', None)"], 1),
        ([_LIMIT, "op.add_column('t', None)"], 0),
        (["op.create_index('i', 't', ['c'])"], 1),
        ([f"{_BLOCK} op.create_index('i', 't', ['c'], postgresql_concurrently=True)"], 0),
    ],
)
def test_the_limit_is_followed_as_postgresql_applies_it(
    tmp_path: Path, body: list[str], unlimited: int
) -> None:
    recorded = _recorded_upgrade(_revision_with(tmp_path, *body))
    assert len(recorded.unlimited) == unlimited, recorded.unlimited
    assert not recorded.leaks


def test_a_limit_left_on_the_connection_is_found(tmp_path: Path) -> None:
    left = f"{_BLOCK} op.execute(\"SET lock_timeout = '5s'\")"
    assert _recorded_upgrade(_revision_with(tmp_path, left)).leaks


def _revision_with(folder: Path, *body: str) -> Path:
    path = folder / "revision.py"
    lines = "".join(f"    {line}\n" for line in body)
    path.write_text(f"from alembic import op\n\ndef upgrade():\n{lines}")
    return path


# ── orphaned tables ───────────────────────────────────────────────────────


def test_no_table_stands_after_the_chain_without_a_reader_or_a_reason() -> None:
    """A live table nothing reads is a schema that advertises a dead feature.

    The replay must read the baseline parts: the baseline's revision file holds
    no DDL, so reading only it would miss every table. And it must apply later
    drops: the baseline creates both identity namespace tables and ``0142``
    drops them, so a scan for ``CREATE TABLE`` alone would call them orphans and
    invite a "fix" that re-creates tables the design retired.

    Every table recorded as an orphan must still be an orphan. Without this, the
    register becomes a place orphan tables go to be forgotten: a table gets a
    reader and the entry stays, so the next reader believes the schema still
    carries dead weight that it does not.
    """
    assert "CREATE TABLE" not in (VERSIONS / "0141_schema_baseline.py").read_text(encoding="utf-8")
    live = _live_tables()
    assert live, "the table replay produced nothing; the parser lost its target"
    assert "agent_mcp_connections" in live
    retired_in_chain = {
        "agent_identity_namespace",  # the baseline -> dropped by 0142
        "agent_local_identity_namespace",  # the baseline -> dropped by 0142
        "agent_mcp_invocations",  # the baseline -> dropped by 0173
        "agent_mcp_transport_sessions",  # the baseline -> dropped by 0170
        "agent_model_connection_scan_keys",  # the baseline -> dropped by 0198
        "agent_native_session_edges",  # the baseline -> dropped by 0198
    }
    assert retired_in_chain <= set(re.findall(r"CREATE TABLE (\w+)", _baseline_text()))
    still_standing = retired_in_chain & live
    assert not still_standing, (
        f"tables the chain retires are standing again: {sorted(still_standing)}"
    )

    # Writing a table is not reading it.
    names = set(re.findall(r"\w+", re.sub(r"INSERT INTO \w+", "", _backend_source())))
    orphans = live - names
    unexplained = orphans - set(KNOWN_ORPHANS)
    assert not unexplained, (
        f"tables created by the chain and read by no Python code: {sorted(unexplained)}. "
        "Either drop them in a migration or add them to KNOWN_ORPHANS with the reason"
    )
    for table in KNOWN_ORPHANS:
        if table not in live:
            continue  # dropped -- the register entry is merely historical
        assert table not in names, (
            f"{table} is recorded as an orphan but Python code now reads it; "
            "drop its KNOWN_ORPHANS entry"
        )


# ── the schema page ───────────────────────────────────────────────────────

SCHEMA_PAGE = REPO / "docs/developer/database-schema.md"


def test_the_schema_page_describes_every_table_the_chain_leaves() -> None:
    """The schema page has one row for each live table, and none for a dropped one.

    It is where a reader looks up what a table is for, and each row ends with
    the file under ``versions/`` whose statement creates the table: a baseline
    part, or a later revision. A table added without a row is invisible there,
    and a row left for a dropped table describes a schema that no longer exists.
    """
    page = SCHEMA_PAGE.relative_to(REPO)
    rows = re.findall(
        r"^\| `(agent_\w+)` \|.*\| `([\w/.]+)` \|$",
        SCHEMA_PAGE.read_text(encoding="utf-8"),
        re.M,
    )
    counts = collections.Counter(table for table, _ in rows)
    twice = sorted(table for table, count in counts.items() if count > 1)
    assert not twice, f"{page} has more than one row for: {twice}"
    live = _replay()
    missing = sorted(set(live) - set(counts))
    assert not missing, (
        f"{page} has no row for these tables. Add `| `<table>` | <what a row is> | "
        f"`<file that creates it>` |` to the section for their area: {missing}"
    )
    dropped = sorted(set(counts) - set(live))
    assert not dropped, (
        f"{page} describes tables the chain drops or never creates; remove their rows: {dropped}"
    )
    wrong = sorted(
        f"{table} names {named}, not {live[table]}" for table, named in rows if live[table] != named
    )
    assert not wrong, f"{page} names the wrong file for: {wrong}"
