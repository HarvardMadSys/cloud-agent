"""The sign-up domains move into the settings while the release before still writes their table."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import asyncpg
import pytest
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

from cloud_agent import settings
from cloud_agent.domain.signup_domains import SIGNUP_DOMAINS, checked_domains
from cloud_agent.storage.repositories.settings import SettingsRevisionConflict

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_BEFORE = "0207_given_up_indexes"
_REVISION = "0208_sign_up_domains_setting"

# As the release before the migration adds, removes and saves.
_ADD = (
    "INSERT INTO agent_local_signup_domains (domain, is_wildcard, created_by) "
    "VALUES ($1, $2, 'admin:ada') ON CONFLICT DO NOTHING"
)
_REMOVE = "DELETE FROM agent_local_signup_domains WHERE domain = $1 AND is_wildcard = $2"
_SAVE = (
    'UPDATE agent_settings SET "values" = $1::jsonb, revision = revision + 1, updated_at = NOW()'
)


@pytest.fixture
async def conn(storage):
    connection = await asyncpg.connect(**db_config())
    yield connection
    await connection.close()
    apply_migrations(db_config())


async def _start(conn: asyncpg.Connection, **values: Any) -> None:
    await conn.execute("DELETE FROM agent_settings")
    await conn.execute(
        'INSERT INTO agent_settings (id, revision, "values") VALUES (TRUE, 5, $1::jsonb)',
        json.dumps(values),
    )


async def _saved(conn: asyncpg.Connection) -> tuple[int, dict[str, Any]]:
    row = await conn.fetchrow('SELECT revision, "values" FROM agent_settings')
    return row["revision"], json.loads(row["values"])


async def _listed(conn: asyncpg.Connection) -> dict[str, str]:
    rows = await conn.fetch(
        "SELECT domain, is_wildcard, created_by FROM agent_local_signup_domains ORDER BY 1, 2"
    )
    return {("*." if row["is_wildcard"] else "") + row["domain"]: row["created_by"] for row in rows}


async def test_the_domains_there_are_become_the_setting_and_stay_in_the_table(conn):
    downgrade_to(db_config(), _BEFORE)
    await _start(conn, **{"site.app_name": "Lab", "unknown.key": 1})
    for domain, wildcard in (("lab.edu", True), ("lab.edu", False), ("a-b.edu", False)):
        await conn.execute(_ADD, domain, wildcard)
    apply_migrations(db_config(), _REVISION)

    text = "a-b.edu, lab.edu, *.lab.edu"
    assert await _saved(conn) == (
        6,
        {"site.app_name": "Lab", "unknown.key": 1, SIGNUP_DOMAINS: text},
    )
    # As a save writes it, so that saving it again is no change.
    assert checked_domains(text) == text
    assert await _listed(conn) == dict.fromkeys(text.split(", "), "admin:ada")


async def test_without_domains_the_settings_are_left_alone(conn):
    downgrade_to(db_config(), _BEFORE)
    await _start(conn, **{"site.app_name": "Lab"})
    apply_migrations(db_config(), _REVISION)
    assert await _saved(conn) == (5, {"site.app_name": "Lab"})


async def test_a_domain_that_the_release_before_adds_or_removes_changes_the_setting(conn):
    await _start(conn)
    await conn.execute(_ADD, "lab.edu", False)
    await conn.execute(_ADD, "lab.edu", True)
    assert await _saved(conn) == (7, {SIGNUP_DOMAINS: "lab.edu, *.lab.edu"})
    # One that is there, or is not, changes nothing for a process to read again.
    await conn.execute(_ADD, "lab.edu", True)
    await conn.execute(_REMOVE, "other.edu", False)
    assert (await _saved(conn))[0] == 7
    # Its saves keep what they do not know.
    await conn.execute(_SAVE, json.dumps({"tasks.x": 1, SIGNUP_DOMAINS: "lab.edu, *.lab.edu"}))
    assert (await _saved(conn))[0] == 8
    await conn.execute(_REMOVE, "lab.edu", False)
    await conn.execute(_REMOVE, "lab.edu", True)
    assert await _saved(conn) == (10, {"tasks.x": 1, SIGNUP_DOMAINS: ""})
    assert await _listed(conn) == {}


async def test_a_save_of_the_setting_changes_the_table(conn, storage):
    await _start(conn)
    await conn.execute(_ADD, "lab.edu", False)

    async def save(text: str | None) -> tuple[int, dict[str, Any]]:
        return await storage.settings.update_settings(
            settings.encode_changes({SIGNUP_DOMAINS: text}), actor_id="admin:bo", admin_ip="t"
        )

    # What the syntax takes, the table takes: the longest domain, an international one, a number.
    longest = ".".join(["a" * 63] * 3 + ["b" * 61])
    assert len(longest) == 253
    revision, values = await save(f"lab.edu, *.Lab.edu, bücher.de, 1.2, *.{longest}")
    assert revision == 7
    entries = values[SIGNUP_DOMAINS].split(", ")
    assert await _listed(conn) == {
        entry: "admin:ada" if entry == "lab.edu" else "settings" for entry in sorted(entries)
    }
    assert len(entries) == 5 and f"*.{longest}" in entries

    # Another setting leaves the rows alone, and the default empties the table.
    await storage.settings.update_settings(
        settings.encode_changes({"site.app_name": "Lab"}), actor_id="admin:bo", admin_ip="t"
    )
    assert len(await _listed(conn)) == 5
    await save(None)
    assert await _listed(conn) == {}
    assert SIGNUP_DOMAINS not in (await _saved(conn))[1]


async def _until_waiting(conn: asyncpg.Connection, task: asyncio.Task[Any]) -> None:
    """Return once ``task`` waits for a lock in the database."""
    for _ in range(200):
        assert not task.done()
        if await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
            "WHERE datname = current_database() AND wait_event_type = 'Lock')"
        ):
            return
        await asyncio.sleep(0.02)
    pytest.fail("nothing waits")


async def test_both_releases_changing_the_domains_at_once_lose_none(conn, pool, storage):
    await _start(conn)
    save = settings.encode_changes({SIGNUP_DOMAINS: "saved.edu"})

    async with pool.acquire() as before:
        # The setting first: the row waits, and adds itself to what was saved.
        transaction = conn.transaction()
        await transaction.start()
        await conn.execute(_SAVE, json.dumps(save))
        adding = asyncio.create_task(before.execute(_ADD, "added.edu", False))
        await _until_waiting(conn, adding)
        await transaction.commit()
        await adding
        assert (await _saved(conn))[1][SIGNUP_DOMAINS] == "added.edu, saved.edu"

        # The row first: a save that was reviewed before it is refused, and drops nothing.
        reviewed, _values = await storage.settings.read_settings()
        transaction = before.transaction()
        await transaction.start()
        await before.execute(_ADD, "later.edu", False)
        saving = asyncio.create_task(
            storage.settings.update_settings(
                save, actor_id="admin:bo", admin_ip="t", expected_revision=reviewed
            )
        )
        await _until_waiting(conn, saving)
        await transaction.commit()
        with pytest.raises(SettingsRevisionConflict):
            await saving
    text = "added.edu, later.edu, saved.edu"
    assert (await _saved(conn))[1][SIGNUP_DOMAINS] == text
    assert list(await _listed(conn)) == text.split(", ")


async def test_a_removal_by_the_release_before_waits_for_a_save_without_a_deadlock(conn, pool):
    """Each would hold what the other needs next, were the row of the domain locked first."""
    await _start(conn)
    await conn.execute(_ADD, "lab.edu", False)
    async with pool.acquire() as before:
        transaction = conn.transaction()
        await transaction.start()
        # As a save begins: it takes the settings, and only then writes them.
        await conn.execute("SELECT 1 FROM agent_settings WHERE id FOR UPDATE")
        removing = asyncio.create_task(before.execute(_REMOVE, "lab.edu", False))
        await _until_waiting(conn, removing)
        await conn.execute(_SAVE, json.dumps({SIGNUP_DOMAINS: "saved.edu"}))
        await transaction.commit()
        assert await removing == "DELETE 0"
    assert (await _saved(conn))[1] == {SIGNUP_DOMAINS: "saved.edu"}
    assert list(await _listed(conn)) == ["saved.edu"]


async def test_the_two_follow_each_other_without_a_search_path(conn):
    """As in a session that restores the data of a dump."""
    await _start(conn)
    await conn.execute("SELECT set_config('search_path', '', FALSE)")
    await conn.execute(_ADD.replace("agent_local", "public.agent_local"), "lab.edu", False)
    await conn.execute(
        'UPDATE public.agent_settings SET "values" = "values" || $1::jsonb',
        json.dumps({SIGNUP_DOMAINS: "lab.edu, saved.edu"}),
    )
    await conn.execute("RESET search_path")
    assert (await _saved(conn))[1] == {SIGNUP_DOMAINS: "lab.edu, saved.edu"}
    assert list(await _listed(conn)) == ["lab.edu", "saved.edu"]


async def test_after_a_downgrade_both_releases_have_every_domain(conn, storage):
    """One that still serves must not find an empty list, which approves everybody."""
    await _start(conn, **{"site.app_name": "Lab"})
    await storage.settings.update_settings(
        settings.encode_changes({SIGNUP_DOMAINS: "lab.edu, old.edu"}),
        actor_id="admin:bo",
        admin_ip="t",
    )
    before = await _saved(conn)
    downgrade_to(db_config(), _BEFORE)
    assert await _saved(conn) == before
    assert list(await _listed(conn)) == ["lab.edu", "old.edu"]

    # From now on the table counts, also where it lost every domain.
    await conn.execute(_ADD, "x.edu", False)
    await conn.execute(_REMOVE, "old.edu", False)
    apply_migrations(db_config(), _REVISION)
    assert (await _saved(conn))[1] == {"site.app_name": "Lab", SIGNUP_DOMAINS: "lab.edu, x.edu"}
    downgrade_to(db_config(), _BEFORE)
    await conn.execute("DELETE FROM agent_local_signup_domains")
    apply_migrations(db_config(), _REVISION)
    assert (await _saved(conn))[1] == {"site.app_name": "Lab", SIGNUP_DOMAINS: ""}
