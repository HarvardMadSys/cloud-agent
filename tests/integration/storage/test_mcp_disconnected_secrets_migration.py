"""The migration 0166: the secrets disconnected MCP connections left are deleted, and only those.

The upgrade notes repeat its statements for an operator to run by hand, so the
same test runs both, and the two are compared.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import REPO, apply_migrations, downgrade_to

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0165_account_running_turns"
_REVISION = "0166_disconnected_mcp_secrets"
_HEADING = "### Secrets of disconnected MCP servers are deleted\n"

#: A launch whose ``env`` also has a variable called ``env_secrets``: only the
#: top-level key holds sealed values.
_LAUNCH: dict[str, Any] = {
    "command": "npx",
    "args": ["-y", "@scope/search-mcp@1.0.0"],
    "env": {"API_KEY": "secret://API_KEY", "env_secrets": "a plain value"},
    "cwd": None,
    "mounts": [],
}
_KEYS = {**_LAUNCH, "env_secrets": {"API_KEY": "sealed-one", "TOKEN": "sealed-two"}}
_AUTH: dict[str, Any] = {"header_name": "Authorization", "scheme": "Bearer"}
_HINT = {**_AUTH, "hint": "abyz"}

#: State -> (status, enabled). Every one has a program, a static key and sign-ins.
_LIVE = {
    "active": ("active", True),
    "draft": ("draft", True),
    "error": ("error", True),
    "disabled": ("disabled", True),
    "paused": ("active", False),
}
#: Disconnected: label -> (launch_spec, auth_config, and both afterwards).
_GONE: dict[str, tuple[Any, Any, Any, Any]] = {
    "keys": (_KEYS, {}, _LAUNCH, {}),
    "hint": (None, _HINT, None, _AUTH),
    "empty hint": (None, {**_AUTH, "hint": ""}, None, _AUTH),
    "both": (_KEYS, _HINT, _LAUNCH, _AUTH),
    "neither": (_LAUNCH, _AUTH, _LAUNCH, _AUTH),
    "empty keys": ({**_LAUNCH, "env_secrets": {}}, {}, {**_LAUNCH, "env_secrets": {}}, {}),
    "json null": (_LAUNCH, None, _LAUNCH, None),
    "array": (_LAUNCH, ["hint"], _LAUNCH, ["hint"]),
    "text": (_LAUNCH, "hint", _LAUNCH, "hint"),
}


def _note_sql() -> str:
    """The SQL block of this revision's upgrade note, as an operator would paste it."""
    notes = (REPO / "docs" / "developer" / "upgrade-notes.md").read_text(encoding="utf-8")
    section = notes.split(_HEADING, 1)[1].split("\n### ", 1)[0]
    assert section.count("```sql\n") == 1
    return section.split("```sql\n", 1)[1].split("```", 1)[0]


def _migration_statements() -> tuple[str, ...]:
    path = Path(REPO, "apps", "backend", "migrations", "versions", f"{_REVISION}.py")
    spec = importlib.util.spec_from_file_location("disconnected_mcp_secrets", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.STATEMENTS


async def test_the_upgrade_note_repeats_the_revision() -> None:
    note = [" ".join(statement.split()) for statement in _note_sql().split(";")]
    assert note.pop() == ""
    assert note == [" ".join(statement.split()) for statement in _migration_statements()]


async def _insert(
    conn: asyncpg.Connection,
    label: str,
    *,
    launch: Any,
    auth: Any,
    status: str,
    enabled: bool,
    deleted: bool,
) -> None:
    """One connection, with a finished and an unfinished OAuth sign-in."""
    connection_id = await conn.fetchval(
        """
        INSERT INTO agent_mcp_connections
            (user_id, label, launch_spec, auth_config, status, enabled, updated_at, deleted_at)
        VALUES ('user-1', $1, $2::jsonb, $3::jsonb, $4, $5, NOW() - interval '9 days',
                CASE WHEN $6::boolean THEN NOW() - interval '9 days' END)
        RETURNING id
        """,
        label,
        None if launch is None else json.dumps(launch),
        json.dumps(auth),
        status,
        enabled,
        deleted,
    )
    for finished in (True, False):
        await conn.execute(
            """
            INSERT INTO agent_mcp_oauth_flows
                (state_hash, user_id, connection_id, config_revision, authorization_epoch,
                 oauth_generation, code_verifier_ciphertext, client_id,
                 client_secret_ciphertext, issuer, resource, redirect_uri,
                 authorization_endpoint, token_endpoint, expires_at, consumed_at)
            VALUES ($1, 'user-1', $2, 1, 1, 1, 'sealed-verifier', 'client', 'sealed-secret',
                    'https://issuer.example', 'https://mcp.example', 'https://app.example/cb',
                    'https://issuer.example/authorize', 'https://issuer.example/token',
                    NOW(), CASE WHEN $3::boolean THEN NOW() END)
            """,
            f"{label} {'finished' if finished else 'unfinished'}",
            connection_id,
            finished,
        )


async def _snapshot(conn: asyncpg.Connection) -> dict[str, tuple[Any, ...]]:
    """Every connection by label and sign-in by state: its whole row and stored version.

    ``xmin`` and ``ctid`` move whenever a row is written, even with equal values.
    """
    rows = await conn.fetch(
        "SELECT label AS name, c::text AS whole, xmin::text AS written, ctid::text AS place "
        "FROM agent_mcp_connections c UNION ALL "
        "SELECT state_hash, f::text, xmin::text, ctid::text FROM agent_mcp_oauth_flows f"
    )
    return {row["name"]: (row["whole"], row["written"], row["place"]) for row in rows}


async def _connections(conn: asyncpg.Connection) -> dict[str, dict[str, Any]]:
    rows = await conn.fetch("SELECT * FROM agent_mcp_connections")
    return {row["label"]: dict(row) for row in rows}


@pytest.mark.parametrize("through", ["revision", "note"])
async def test_only_the_secrets_of_disconnected_connections_are_deleted(
    upgrade_store: Storage, through: str
) -> None:
    config = db_config()
    downgrade_to(config, _BEFORE)
    conn = await asyncpg.connect(**config)
    try:
        for state, (status, enabled) in _LIVE.items():
            await _insert(
                conn,
                f"live {state}",
                launch=_KEYS,
                auth=_HINT,
                status=status,
                enabled=enabled,
                deleted=False,
            )
        for label, (launch, auth, _launch_after, _auth_after) in _GONE.items():
            await _insert(
                conn,
                f"gone {label}",
                launch=launch,
                auth=auth,
                status="disabled",
                enabled=label != "both",
                deleted=True,
            )
        before = await _snapshot(conn)
        columns = await _connections(conn)

        async def run() -> None:
            if through == "revision":
                apply_migrations(config, _REVISION)
            else:
                await conn.execute(_note_sql())

        await run()

        after = await _snapshot(conn)
        signed_in = {
            f"gone {label} {kind}" for label in _GONE for kind in ("finished", "unfinished")
        }
        assert set(before) - set(after) == signed_in
        assert {name for name in after if after[name] != before[name]} == {
            "gone keys",
            "gone hint",
            "gone empty hint",
            "gone both",
        }
        now = await _connections(conn)
        for label, (_launch, _auth, launch_after, auth_after) in _GONE.items():
            old, new = columns[f"gone {label}"], now[f"gone {label}"]
            launch_text = new.pop("launch_spec")
            assert (None if launch_text is None else json.loads(launch_text)) == launch_after
            assert json.loads(new.pop("auth_config")) == auth_after
            assert new == {key: old[key] for key in new}

        # The downgrade restores nothing, and running it again writes no row.
        if through == "revision":
            downgrade_to(config, _BEFORE)
            assert await _snapshot(conn) == after
        await run()
        assert await _snapshot(conn) == after
    finally:
        await conn.close()
