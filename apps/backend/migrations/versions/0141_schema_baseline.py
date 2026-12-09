"""The agent schema, created in one step.

This replaces the chain from ``0001_schema_baseline`` to the first
``0141_schema_baseline``. It creates the schema that chain left at ``0141``:
- the same tables, columns, constraints, indexes, sequences, views, functions,
  triggers and comments, compared as normalized ``pg_dump`` output;
- the same seed rows.

That is why it keeps the id. A database stamped ``0141_schema_baseline``
already holds this schema, so ``alembic upgrade head`` there goes on with the
next revision, and only a new database runs this one. A database at an older
revision fails with "can't locate revision" rather than being taken for a
migrated one: Cloud Agent has not been released, and staging was at ``0141``
before the chain was removed, so none should exist. Rebuild one if it does.

What each earlier revision did, and the rows it carried over, stays in git:
``git log -- apps/backend/migrations/versions``.

**How the constraints are shaped.** Wherever two identifiers on a row must
belong to the same chain of execution, the pair is a composite foreign key
against a unique pair on the parent:
- ``(thread_id, id)`` on jobs lets a message, a membership, a parent link and
  a fork source prove it names a job of that thread;
- ``(job_id, id)`` and ``(thread_id, id)`` on attempts do the same for events,
  resource rows and the job's own ``current_attempt_id``.

Ownership travels the same way: ``(id, user_id)`` on threads, sandboxes,
environments and bindings is what the rows that use them reference, so a row
cannot cross owners without the database noticing.

State vocabularies are CHECKs, generations and ordinals are positive, and a
succeeded job carries its native turn ordinal. Hosts are labels on the rows
that run on them rather than foreign keys, so forgetting a decommissioned
machine never fails on a stopped container that still names it; attempts
reference hosts ``ON DELETE SET NULL`` for the same reason.

**Layout.** The statements live in ``baseline/``, one module per domain, so no
file outgrows the repository's size budget. Alembic loads only this
directory's own files as revisions, so it never reads a part as one.

They run in this order:
1. the sequences no column owns;
2. each domain's tables with their indexes, in an order where every foreign key
   names a table already created;
3. views, then functions, after the tables their bodies name;
4. the few foreign keys that point forward, once both tables exist;
5. triggers and comments;
6. the seed rows a new database starts with.

The downgrade drops everything the upgrade created.

Revision ID: 0141_schema_baseline
Revises:
"""

from __future__ import annotations

import re
import runpy
import textwrap
from pathlib import Path

from alembic import op

revision = "0141_schema_baseline"
down_revision = None
branch_labels = None
depends_on = None

_PARTS = Path(__file__).with_name("baseline")

#: The domains, in the order their tables are created.
_DOMAINS = (
    "hosts",
    "accounts",
    "conversations",
    "sandboxes",
    "environments",
    "connections",
    "compute",
    "operations",
)

#: What ``common`` holds besides its sequences, in the order it runs.
_COMMON_AFTER_TABLES = ("VIEWS", "FUNCTIONS", "DEFERRED_FOREIGN_KEYS", "TRIGGERS", "COMMENTS")

_SEED_ROWS = (
    # The singleton rows the runner policy, the Admin sandbox change feed and
    # CloudLab autoscaling are read and locked through.
    "INSERT INTO agent_runner_policy DEFAULT VALUES",
    "INSERT INTO agent_admin_sandbox_change_floor DEFAULT VALUES",
    # Renewal names its move-out window, which compute reads without a fallback.
    "INSERT INTO agent_cloudlab_autoscaling_policy (renewal_policy) "
    """VALUES ('{"move_out_before_seconds": 7200}')""",
    "INSERT INTO agent_cloudlab_autoscaling_runtime DEFAULT VALUES",
    # Profiling control, off: the row of a deployment that names none, and the
    # row that answers for a deployment never commanded under its own name.
    "INSERT INTO agent_operation_profiling_control (deployment) VALUES ('default'), ('')",
    # A binding starts at permission revision 1, its column default, so the
    # allocator hands out revisions above it.
    "SELECT setval('agent_mcp_policy_revision_seq', 1)",
)


def _part(name: str) -> dict[str, tuple[str, ...]]:
    return runpy.run_path(str(_PARTS / f"{name}.py"))


def _statements() -> list[str]:
    """Every statement of the schema, in the order it runs.

    Dedented: a function's body is stored as written, so the indentation the
    part modules add would otherwise become part of it.
    """
    common = _part("common")
    statements = list(common["SEQUENCES"])
    for domain in _DOMAINS:
        statements.extend(_part(domain)["STATEMENTS"])
    for section in _COMMON_AFTER_TABLES:
        statements.extend(common[section])
    return [textwrap.dedent(statement).strip() for statement in statements]


def upgrade() -> None:
    """Create the schema, then the rows a new database starts with."""
    for statement in (*_statements(), *_SEED_ROWS):
        op.execute(statement)


def downgrade() -> None:
    """Drop every view, table, function and sequence the upgrade created.

    A sequence a column owns goes with its table. Nothing is dropped with
    ``CASCADE``: an object a later revision left behind fails the downgrade
    instead of going with them.
    """
    created = "\n".join(_statements())
    owned = set(re.findall(r"^ALTER SEQUENCE (\w+) OWNED BY ", created, re.MULTILINE))
    for kind in ("VIEW", "TABLE", "FUNCTION", "SEQUENCE"):
        names = [
            name
            for name in re.findall(rf"^CREATE {kind} (\w+)", created, re.MULTILINE)
            if name not in owned
        ]
        op.execute(f"DROP {kind} {', '.join(names)}")
