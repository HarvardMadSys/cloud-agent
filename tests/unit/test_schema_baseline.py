"""The baseline is the whole schema, and the store never adds to it.

What these hold: the chain runs straight from one baseline to one head; the
baseline is never edited; every table the store names is created by a
revision; types are the ones the store expects; and the store executes no DDL
of its own -- the schema has one owner.
"""

from __future__ import annotations

import ast
import hashlib
import re
import runpy
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
VERSIONS = REPO / "apps/backend/migrations/versions"
BASELINE = VERSIONS / "0141_schema_baseline.py"
BASELINE_PARTS = VERSIONS / "baseline"
STORAGE = REPO / "apps" / "backend" / "cloud_agent/storage"

#: What the baseline runs, hashed. A database at ``0141_schema_baseline``
#: already holds what these statements create, and Alembic never runs them
#: there again, so an edit would build new databases unlike that one. A change
#: to the schema is a new revision.
BASELINE_SHA256 = "e1ad67a24889b4475e35e0daf2cdda3ea7c810a7f21055f1d31d95e6b0a93dce"


def _storage_source() -> str:
    """Every line of the storage layer, as one text to scan.

    The store's statements live across ``storage/_sql`` and
    ``storage/repositories``, so the scan follows them all, which is what keeps
    "the schema has one owner" checkable.
    """
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(STORAGE.rglob("*.py")))


def _baseline() -> tuple[str, ...]:
    """Every statement the baseline's upgrade runs, in order: the schema, then its rows."""
    module = runpy.run_path(str(BASELINE))
    return (*module["_statements"](), *module["_SEED_ROWS"])


def _revision_pair(path: Path) -> tuple[str, str | None]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    values: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) in (
            "revision",
            "down_revision",
        ):
            values[node.targets[0].id] = ast.literal_eval(node.value)
    parent = values.get("down_revision")
    assert parent is None or isinstance(parent, str), f"{path} merges: {parent!r}"
    return str(values["revision"]), parent


def test_the_chain_runs_straight_from_the_baseline_to_one_head() -> None:
    """No merge, no fork: every revision revises the one before it."""
    pairs = dict(map(_revision_pair, VERSIONS.glob("*.py")))
    roots = [revision for revision, parent in pairs.items() if parent is None]
    assert roots == ["0141_schema_baseline"], roots
    parents = [parent for parent in pairs.values() if parent is not None]
    assert all(parent in pairs for parent in parents), "a down_revision names no file"
    assert len(parents) == len(set(parents)), "two revisions revise the same one"
    children = {parent: revision for revision, parent in pairs.items() if parent is not None}
    walked = ["0141_schema_baseline"]
    while walked[-1] in children:
        walked.append(children[walked[-1]])
    assert sorted(walked) == sorted(pairs), f"unreachable: {sorted(set(pairs) - set(walked))}"


def test_the_baseline_is_never_edited() -> None:
    """The statements a database at the baseline was built from, exactly."""
    digest = hashlib.sha256("\n".join(_baseline()).encode("utf-8")).hexdigest()
    assert digest == BASELINE_SHA256, (
        "the baseline changed. A database already at 0141_schema_baseline keeps "
        "what it was built with, so put the change in a new revision instead"
    )


def _tables_created_by_every_revision() -> set[str]:
    """Every table and view the chain creates: the baseline's parts and each revision.

    Read from the files rather than from a list maintained here: the schema
    has one owner, and a table added by a later revision is still a table the
    store may name. ``IF NOT EXISTS`` is matched too: a table created that way
    is no less created. So is ``CREATE VIEW``: the store reads a view exactly as
    it reads a table, and one no revision creates fails the same way.
    """
    created: set[str] = set()
    for path in (*sorted(VERSIONS.glob("*.py")), *sorted(BASELINE_PARTS.glob("*.py"))):
        created.update(
            re.findall(
                r"CREATE (?:TABLE|VIEW) (?:IF NOT EXISTS )?(\w+)", path.read_text(encoding="utf-8")
            )
        )
    return created


def test_every_table_the_store_names_is_created_by_a_revision() -> None:
    """A store query against a table no revision creates fails in production only."""
    created = _tables_created_by_every_revision()
    assert len(created) > 100, "the table scan lost its target"
    store_source = _storage_source()
    named_by_store = set(re.findall(r"\b(agent_[a-z_]+)\b", store_source))
    tables_in_store = {name for name in named_by_store if name in created or name.endswith("s")}
    missing = {
        name
        for name in tables_in_store
        if name not in created and re.search(rf"(FROM|INTO|UPDATE|JOIN) {name}\b", store_source)
    }
    assert not missing, f"the store names tables no revision creates: {sorted(missing)}"


def test_no_statement_uses_a_softer_type_than_the_store_expects() -> None:
    """Timestamps carry a zone and documents are JSONB; the store relies on both."""
    joined = "\n".join(_baseline())
    assert "TIMESTAMPTZ" in joined
    assert not re.search(r"\bTIMESTAMP\b(?! WITH)(?!TZ)", joined)
    assert "JSONB" in joined
    assert " JSON " not in joined and " JSON," not in joined


def test_the_legacy_shapes_are_gone() -> None:
    """Residue the first rewrite removed stays removed, from the schema and the store."""
    joined = "\n".join(_baseline())
    for residue in (
        "agent_thread_sandboxes",
        "agent_job_artifacts",
        "included_job_ids",
        "retained_followup_eligible",
        "legacy_1to1",
    ):
        assert residue not in joined, residue
    # A snapshot state once, never a job state.
    jobs_ddl = next(s for s in _baseline() if s.startswith("CREATE TABLE agent_jobs "))
    assert "'publishing'" not in jobs_ddl
    store = _storage_source()
    for residue in (
        "agent_thread_sandboxes",
        "agent_job_artifacts",
        "included_job_ids ",
        "retained_followup_eligible",
    ):
        assert residue not in store, residue
    # The sandbox ``mode`` column went with the topology it selected, and no
    # table in the schema has a bare ``mode`` column, so an alias-qualified one
    # in the store's SQL can only be a leftover: a query still naming a column
    # the schema dropped. (``routes.py``'s ``body.mode`` is a request field,
    # not SQL, which is why this reads the storage layer alone.)
    leftover = re.search(r"\b\w+\.mode\b", store)
    assert leftover is None, f"the storage layer names a dropped column: {leftover.group(0)}"


def test_the_storage_layer_executes_no_ddl() -> None:
    """The schema has one owner. A repository that creates tables is two owners."""
    source = _storage_source()
    offenders = [
        line.strip()
        for line in source.splitlines()
        if re.search(r"\b(CREATE TABLE|ALTER TABLE|CREATE INDEX|DROP TABLE)\b", line)
        and not line.strip().startswith("#")
    ]
    assert not offenders, f"the storage layer still executes DDL: {offenders}"
