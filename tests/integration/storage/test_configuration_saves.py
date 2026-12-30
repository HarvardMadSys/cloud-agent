"""One save of several documents: all or nothing, and a conflict at each setting somebody changed."""

from __future__ import annotations

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
import pytest_asyncio
from tests.support.audit import BY_ADMIN
from tests.support.host_pool import enrol
from tests.support.setting_values import another_value

from cloud_agent import settings
from cloud_agent.application.configuration import PLACED, checked_edits
from cloud_agent.domain.audited_changes import RecordedChange
from cloud_agent.domain.configuration import (
    ConfigurationChanged,
    Edit,
    SettingsRefused,
)
from cloud_agent.setting_definition import Setting
from cloud_agent.storage._sql import configuration
from cloud_agent.storage._sql.documents import ServerDocument
from cloud_agent_shared.host_settings import HOST_SETTINGS_BY_KEY

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ADA = {"actor_id": "admin:ada", "admin_ip": "192.0.2.1"}
_BEN = {"actor_id": "admin:ben", "admin_ip": "192.0.2.2"}


@pytest_asyncio.fixture(name="saves")
async def _saves(host_pool_db, host_pool_store, hosts, monkeypatch):
    """The save as the route calls it, with two servers, and a view of what is stored."""
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-save-tests-00001")
    for name in ("cedar", "birch"):
        await enrol(host_pool_store, name, hosts, slots_total=4)
    await host_pool_store.settings.seed_settings(settings.initial_settings())

    async def save(*edits: Edit, by=_ADA, note=None) -> dict[Any, int]:
        checked, refused = checked_edits(edits)
        saved = await host_pool_store.configuration.save(checked, refused=refused, note=note, **by)
        return {one.target or one.document: one.revision for one in saved}

    async def refused(*edits: Edit) -> dict[tuple[str, str], str]:
        before = await stored()
        with pytest.raises(SettingsRefused) as raised:
            await save(*edits)
        assert await stored() == before
        return {(one.target or one.document, one.key): one.message for one in raised.value.refusals}

    async def conflicts(*edits: Edit) -> dict[str, tuple[Any, str | None]]:
        before = await stored()
        with pytest.raises(ConfigurationChanged) as raised:
            await save(*edits)
        assert await stored() == before
        found = raised.value.conflicts
        assert all((one.by is None) == (one.at is None) for one in found)
        return {one.key: (one.value, one.by) for one in found}

    async def stored() -> str:
        return await host_pool_db.fetchval(
            """SELECT jsonb_build_object(
                   'settings', (SELECT to_jsonb(s) FROM agent_settings s),
                   'policy', (SELECT to_jsonb(p) FROM agent_runner_policy p),
                   'hosts', (SELECT jsonb_agg(to_jsonb(h) ORDER BY host) FROM agent_runner_hosts h),
                   'records', (SELECT count(*) FROM agent_admin_audit_log))::text"""
        )

    async def revision(host: str) -> int:
        return (await hosts.get_host(host=host))["settings_revision"]

    return SimpleNamespace(
        save=save,
        refused=refused,
        conflicts=conflicts,
        revision=revision,
        db=host_pool_db,
        store=host_pool_store,
        hosts=hosts,
    )


def _application(reviewed: int | None, **changes: Any) -> Edit:
    named = {"apps": "accounts.signup_per_hour", "name": "site.app_name"}
    return Edit(
        "application",
        {named.get(key, key): value for key, value in changes.items()},
        reviewed_revision=reviewed,
    )


def _servers(reviewed: int | None, **changes: Any) -> Edit:
    return Edit("servers", changes, reviewed_revision=reviewed)


def _server(host: str, reviewed: int | None, **changes: Any) -> Edit:
    return Edit("server", changes, host, reviewed)


def _default(key: str) -> int:
    return HOST_SETTINGS_BY_KEY[key].default


def _signups() -> int:
    return settings.SETTINGS_BY_KEY["accounts.signup_per_hour"].default


async def _records(saves) -> list[tuple[Any, ...]]:
    rows = await saves.db.fetch(
        """SELECT action, target_type || '/' || target_id AS target, actor_id, reason, details::text
           FROM agent_admin_audit_log ORDER BY id"""
    )
    return [(*tuple(row)[:4], json.loads(row["details"])) for row in rows]


async def test_three_documents_are_saved_and_recorded_together(saves):
    first = await saves.revision("cedar")
    saved = await saves.save(
        _server("cedar", first, slots=8, agent_timeout_s=600),
        _servers(0, sandbox_memory_mib=8192, active_host="birch"),
        _application(1, name="Example"),
        note="Course week",
    )

    assert saved == {"cedar": first + 1, "servers": 1, "application": 2}
    _, values = await saves.store.settings.read_settings()
    assert values["site.app_name"] == "Example"
    assert await saves.hosts.host_settings() == (1, {"sandbox_memory_mib": 8192})
    cedar = await saves.hosts.get_host(host="cedar")
    assert (cedar["slots_desired"], cedar["settings_desired"]) == (8, {"agent_timeout_s": 600})
    assert await _records(saves) == [
        (
            "agent.settings.update",
            "setting/application",
            "admin:ada",
            "Course week",
            {
                "revision": 2,
                "changes": {"site.app_name": {"previous": "Cloud Agent", "value": "Example"}},
            },
        ),
        (
            "agent.host_settings.set",
            "setting/host_defaults",
            "admin:ada",
            "Course week",
            {
                "revision": 1,
                "changes": {
                    "active_host": {"previous": None, "value": "birch"},
                    "sandbox_memory_mib": {"previous": None, "value": 8192},
                },
            },
        ),
        (
            "agent.runner_host.set_settings",
            "host/cedar",
            "admin:ada",
            "Course week",
            {
                "host": "cedar",
                "revision": first + 1,
                "changes": {
                    "agent_timeout_s": {"previous": None, "value": 600},
                    "slots": {"previous": None, "value": 8},
                },
            },
        ),
    ]


async def test_every_refusal_of_every_document_is_in_one_answer(saves):
    first = await saves.revision("cedar")
    assert set(
        await saves.refused(
            _application(
                1,
                name="Example",
                max_attempts=-1,
                unknown="x",
                **{"goals.arm_after_seconds": 3600.0, "goals.stalled_after_seconds": 60.0},
            ),
            _servers(0, sandbox_memory_mib=-4, active_host="gone", agent_timeout_s=700),
            _server("cedar", first, slots=1),
        )
    ) == {
        ("application", "max_attempts"),
        ("application", "unknown"),
        ("application", "goals.arm_after_seconds"),
        ("application", "goals.stalled_after_seconds"),
        ("servers", "sandbox_memory_mib"),
        ("servers", "active_host"),
        ("cedar", "slots"),
    }


async def test_a_pair_is_not_refused_for_a_half_that_is_wrong_alone(saves):
    refusals = await saves.refused(
        _application(1, **{"goals.arm_after_seconds": "soon", "goals.stalled_after_seconds": 60.0})
    )
    assert set(refusals) == {("application", "goals.arm_after_seconds")}


async def test_a_server_that_is_gone_is_said_at_each_setting(saves):
    refusals = await saves.refused(_server("gone", 5, slots=4, agent_timeout_s=600))
    assert refusals == {
        ("gone", "slots"): "There is no server gone.",
        ("gone", "agent_timeout_s"): "There is no server gone.",
    }


async def test_a_failure_in_the_last_document_saves_and_records_nothing(saves, monkeypatch):
    before = await saves.store.settings.read_settings(), await saves.hosts.host_settings()

    async def stops(_document, _conn):
        raise RuntimeError("the process stopped here")

    monkeypatch.setattr(ServerDocument, "write", stops)
    first = await saves.revision("cedar")
    with pytest.raises(RuntimeError, match="stopped here"):
        await saves.save(
            _application(1, name="Example"),
            _servers(0, sandbox_memory_mib=8192),
            _server("cedar", first, slots=8),
        )

    assert (await saves.store.settings.read_settings(), await saves.hosts.host_settings()) == before
    assert await _records(saves) == []


async def test_two_administrators_who_changed_different_settings_both_succeed(saves):
    first = await saves.revision("cedar")
    await saves.save(
        _application(1, name="Example"),
        _servers(0, sandbox_memory_mib=8192),
        _server("cedar", first, slots=8),
        by=_BEN,
    )

    assert await saves.save(
        _application(1, apps=7),
        _servers(0, active_host="birch"),
        _server("cedar", first, lease_ttl_s=900),
    ) == {"application": 3, "servers": 2, "cedar": first + 2}

    _, values = await saves.store.settings.read_settings()
    assert (values["site.app_name"], values["accounts.signup_per_hour"]) == ("Example", 7)
    policy = await saves.hosts.host_settings()
    assert policy == (2, {"sandbox_memory_mib": 8192})


async def test_a_conflict_names_each_setting_with_its_value_and_who_changed_it(saves):
    first = await saves.revision("cedar")
    await saves.save(_application(1, name="Theirs"), _servers(0, sandbox_memory_mib=1024), by=_BEN)
    await saves.save(_server("cedar", first, slots=6, agent_timeout_s=900), by=_BEN)
    await saves.save(_server("cedar", first + 1, agent_timeout_s=None), by=BY_ADMIN)

    assert await saves.conflicts(
        _application(1, name="Mine", apps=7),
        _servers(0, sandbox_memory_mib=2048),
        _server("cedar", first, slots=8, agent_timeout_s=800),
    ) == {
        "site.app_name": ("Theirs", "admin:ben"),
        "sandbox_memory_mib": (1024, "admin:ben"),
        # Set and cleared again since: as it was reviewed.
        "slots": (6, "admin:ben"),
    }


async def test_a_conflict_says_the_revision_that_answers_it(saves):
    await saves.save(_application(1, name="Theirs"), by=_BEN)
    await saves.save(_application(2, apps=7), by=_BEN)
    # A setting is asked about once, whatever else the save holds and however old its review is.
    with pytest.raises(ConfigurationChanged) as raised:
        await saves.save(_application(1, name="Mine", serper_api_key="mine"))
    (conflict,) = raised.value.conflicts
    assert (conflict.key, conflict.revision) == ("site.app_name", 3)
    edit = _application(1, name="Mine", serper_api_key="mine")
    answered = replace(edit, reviewed={conflict.key: conflict.revision})
    assert await saves.save(answered) == {"application": 4}


async def test_a_document_says_what_the_save_changed(saves):
    """A setting that somebody else had set to the same already is not among it."""
    await saves.save(_application(1, name="Mine"), by=_BEN)
    changes = {"name": "Mine", "apps": 7, "serper_api_key": "added"}
    checked, _ = checked_edits([_application(1, **changes), _servers(0, sandbox_memory_mib=1024)])
    first = await saves.store.configuration.save(checked, refused=[], note=None, **_ADA)
    again = await saves.store.configuration.save(checked, refused=[], note=None, **_ADA)
    apps = "accounts.signup_per_hour"
    default = settings.SETTINGS_BY_KEY[apps].default
    assert [list(one.changes) for one in first] == [
        [
            RecordedChange(apps, True, default, 7, secret=False),
            RecordedChange("serper_api_key", True, False, True, secret=True),
        ],
        [RecordedChange("sandbox_memory_mib", True, None, 1024, secret=False)],
    ]
    # An answer that was lost: the same save again is not somebody else's change.
    assert [(one.revision, list(one.changes)) for one in again] == [(3, []), (1, [])]


async def test_a_setting_that_was_not_saved_has_no_previous_value(saves):
    """Taking the save back leaves it unsaved, so it follows the default of a later release."""
    await saves.db.execute(
        """UPDATE agent_settings
           SET "values" = "values" - 'accounts.signup_per_hour' - 'serper_api_key'"""
    )
    await saves.db.execute("UPDATE agent_runner_policy SET sandbox_archive_settings = '{}'")
    checked, _ = checked_edits(
        [
            _application(1, apps=7, serper_api_key="added"),
            Edit("sandbox-archive", {"region": "us-west-2"}, reviewed_revision=0),
        ]
    )
    saved = await saves.store.configuration.save(checked, refused=[], note=None, **_ADA)
    # Of a secret it is said that none was set.
    assert [{one.key: one.previous for one in document.changes} for document in saved] == [
        {"accounts.signup_per_hour": None, "serper_api_key": False},
        {"region": None},
    ]
    # The record says what was in use.
    [(*_, application), (*_, archive)] = await _records(saves)
    assert application["changes"]["accounts.signup_per_hour"]["previous"] == _signups()
    assert archive["changes"]["region"]["previous"] == ""

    back = [
        Edit(one.document, {change.key: None for change in one.changes}, None, one.revision)
        for one in saved
    ]
    await saves.save(*back)
    _, values = await saves.store.settings.read_settings()
    assert "accounts.signup_per_hour" not in values


async def test_what_is_wanted_already_or_was_put_back_is_no_conflict(saves):
    await saves.save(_servers(0, sandbox_memory_mib=1024, agent_timeout_s=900), by=_BEN)
    await saves.save(_servers(1, sandbox_memory_mib=2048), by=_BEN)
    await saves.save(_servers(2, sandbox_memory_mib=1024), by=_BEN)

    # Seen at revision 1 and the same again at 3; and the value both want.
    assert await saves.save(_servers(1, sandbox_memory_mib=4096, agent_timeout_s=900)) == {
        "servers": 4
    }


async def test_a_chosen_server_for_new_sandboxes_conflicts_with_itself_alone(saves):
    """The choice alone is recorded under the server, apart from the other settings."""
    await saves.hosts.set_active_runner_host(host="birch", **_BEN)
    await saves.save(_servers(1, agent_timeout_s=900), by=_BEN)

    assert await saves.conflicts(_servers(0, active_host="cedar")) == {
        "active_host": ("birch", "admin:ben")
    }
    await saves.hosts.set_active_runner_host(host=None, **_BEN)
    # As the published default says it.
    assert await saves.conflicts(_servers(2, active_host="cedar")) == {
        "active_host": ("", "admin:ben")
    }
    assert await saves.save(_servers(0, sandbox_memory_mib=2048)) == {"servers": 4}


async def test_a_revision_above_the_current_one_is_a_conflict(saves):
    """The database was put back to an earlier state: these are not the reviewed values."""
    await saves.save(_servers(0, sandbox_memory_mib=1024), by=_BEN)

    assert await saves.conflicts(_servers(9, sandbox_memory_mib=1024, agent_timeout_s=900)) == {
        "sandbox_memory_mib": (1024, None),
        "agent_timeout_s": (_default("agent_timeout_s"), None),
    }


async def _without_a_record(saves, monkeypatch, edit: Edit) -> None:
    """Save ``edit`` while the audit trail cannot be written, as ``insert_audit_row`` lets it."""

    async def lost(_conn, **_record) -> None:
        return None

    with monkeypatch.context() as patched:
        patched.setattr(configuration, "insert_audit_row", lost)
        await saves.save(edit, by=_BEN)


async def test_a_missing_record_makes_every_changed_setting_a_conflict(saves, monkeypatch):
    await saves.save(_servers(0, agent_timeout_s=900), by=_BEN)
    await _without_a_record(saves, monkeypatch, _servers(1, sandbox_memory_mib=1024))
    await saves.save(_servers(2, lease_ttl_s=900), by=_BEN)

    assert await saves.conflicts(_servers(0, sandbox_memory_mib=2048, terminal_max_sessions=9)) == {
        "sandbox_memory_mib": (1024, None),
        "terminal_max_sessions": (_default("terminal_max_sessions"), None),
    }
    # The records after the gap are enough for a review after it.
    assert await saves.save(_servers(2, sandbox_memory_mib=2048)) == {"servers": 4}


async def _remove_and_add(saves, name: str) -> None:
    await saves.db.execute("DELETE FROM agent_runner_hosts WHERE host = $1", name)
    await enrol(saves.store, name, saves.hosts, slots_total=4)


async def test_a_review_of_a_removed_server_conflicts_with_the_one_added_under_its_name(saves):
    first = await saves.revision("cedar")
    await saves.save(_server("cedar", first, slots=8), by=_BEN)
    await _remove_and_add(saves, "cedar")
    again = await saves.revision("cedar")
    await saves.save(_server("cedar", again, agent_timeout_s=900), by=_BEN)

    assert await saves.conflicts(_server("cedar", first + 1, slots=6)) == {"slots": (None, None)}
    assert again > first + 1


async def test_a_removed_servers_record_does_not_stand_in_for_a_missing_one(saves, monkeypatch):
    """Were the revisions to start again, the old server's second record would hide the loss."""
    first = await saves.revision("cedar")
    await saves.save(_server("cedar", first, slots=8), by=_BEN)
    await saves.save(_server("cedar", first + 1, agent_timeout_s=900), by=_BEN)
    await _remove_and_add(saves, "cedar")
    again = await saves.revision("cedar")
    await saves.save(_server("cedar", again, slots=8), by=_BEN)
    await _without_a_record(saves, monkeypatch, _server("cedar", again + 1, slots=5))

    assert await saves.conflicts(_server("cedar", again + 1, slots=6)) == {"slots": (5, None)}


async def test_a_setting_this_release_does_not_know_makes_its_record_unreadable(saves):
    await saves.save(_servers(0, sandbox_memory_mib=1024), by=_BEN)
    await saves.db.execute(
        """UPDATE agent_admin_audit_log SET details = jsonb_set(details, '{changes}',
               '{"sandbox_memory_former_name": {"previous": null, "value": 1024}}')"""
    )
    assert await saves.conflicts(_servers(0, sandbox_memory_mib=2048)) == {
        "sandbox_memory_mib": (1024, None)
    }


@pytest.mark.parametrize(
    ("changes", "conflicts"),
    [
        # A secret was recorded by a word, and pgAdmin's setup recorded values alone.
        (
            {"serper_api_key": {"previous": "[redacted]", "value": "[redacted]"}},
            {"serper_api_key": (True, "admin:ben")},
        ),
        (
            {"serper_api_key": "x"},
            {"serper_api_key": (True, None), "site.app_name": ("Cloud Agent", None)},
        ),
    ],
)
async def test_the_records_of_the_release_before_are_understood_or_missing(
    saves, changes, conflicts
):
    """A page that was open during the update names a revision from before it."""
    await saves.save(_application(1, serper_api_key="theirs"), by=_BEN)
    await saves.db.execute(
        "UPDATE agent_admin_audit_log SET details = jsonb_set(details, '{changes}', $1::jsonb)",
        json.dumps(changes),
    )
    mine = _application(1, serper_api_key="mine", name="Mine")
    assert await saves.conflicts(mine) == conflicts


async def test_records_that_reach_too_far_back_are_not_read(saves, monkeypatch):
    monkeypatch.setattr(configuration, "_MAX_REVISIONS_READ", 1)
    await saves.save(_servers(0, agent_timeout_s=900), by=_BEN)
    assert await saves.save(_servers(0, sandbox_memory_mib=1024)) == {"servers": 2}
    assert await saves.conflicts(_servers(0, terminal_max_sessions=9)) == {
        "terminal_max_sessions": (_default("terminal_max_sessions"), None)
    }


_SMTP = {
    "accounts.smtp_host": "mail.example.org",
    "accounts.smtp_password": "first-password",
}


async def test_a_secret_conflicts_without_its_value(saves):
    await saves.save(_application(1, serper_api_key="theirs"), by=_BEN)
    assert await saves.conflicts(_application(1, serper_api_key="mine")) == {
        "serper_api_key": (True, "admin:ben")
    }
    await saves.save(_application(2, serper_api_key=None), by=_BEN)
    assert await saves.conflicts(_application(2, serper_api_key="mine")) == {
        "serper_api_key": (False, "admin:ben")
    }
    records = json.dumps(await _records(saves))
    assert "theirs" not in records
    assert "ciphertext" not in records


async def test_a_secret_is_not_sent_where_somebody_else_moved_it(saves):
    """It was entered for the server the administrator saw."""
    await saves.save(_application(1, **_SMTP))
    await saves.save(
        _application(
            2,
            **{"accounts.smtp_host": "other.example.org", "accounts.smtp_password": None},
        ),
        by=_BEN,
    )
    await saves.save(_application(3, **{"accounts.smtp_port": 2525}), by=BY_ADMIN)

    mine = {"accounts.smtp_password": "second-password"}
    with pytest.raises(ConfigurationChanged) as raised:
        await saves.save(_application(2, **mine))
    [conflict] = raised.value.conflicts
    assert (conflict.key, conflict.value, conflict.by) == (
        "accounts.smtp_password",
        False,
        "admin:ben",
    )
    assert [(one.key, one.value, one.by) for one in conflict.destinations] == [
        ("accounts.smtp_host", "other.example.org", "admin:ben"),
        ("accounts.smtp_port", 2525, "admin:test"),
    ]
    # Somebody changed only where it is sent, which is not said to be a change of the secret.
    with pytest.raises(ConfigurationChanged) as raised:
        await saves.save(_application(3, **mine))
    [conflict] = raised.value.conflicts
    assert (conflict.value, conflict.by, conflict.at) == (False, None, None)
    assert [one.key for one in conflict.destinations] == ["accounts.smtp_port"]
    # Reviewed with the new address, or with an address of its own.
    assert await saves.save(_application(4, **mine)) == {"application": 5}


@pytest.mark.parametrize("with_an_older_draft", [True, False])
async def test_a_secret_is_not_sent_to_a_place_that_was_put_back(saves, with_an_older_draft):
    """One document, two reviews: a draft from before the host was changed, a password after it."""
    host = "accounts.smtp_host"
    await saves.save(_application(1, **_SMTP))
    await saves.save(
        _application(2, **{host: "other.example.org", "accounts.smtp_password": None}), by=_BEN
    )
    await saves.save(_application(3, **{host: _SMTP[host]}), by=_BEN)

    password = {"accounts.smtp_password": "for-the-other-host"}
    mine = _application(3, **password)
    if with_an_older_draft:
        mine = replace(
            _application(2, name="Mine", **password), reviewed={"accounts.smtp_password": 3}
        )
    with pytest.raises(ConfigurationChanged) as raised:
        await saves.save(mine)
    [conflict] = raised.value.conflicts
    assert (conflict.key, conflict.by) == ("accounts.smtp_password", None)
    assert [(one.key, one.value, one.by) for one in conflict.destinations] == [
        (host, _SMTP[host], "admin:ben")
    ]
    # The older draft conflicts with nothing, and the password was entered again for this host.
    seen = dict.fromkeys(mine.reviewed, 4)
    again = replace(mine, reviewed=seen) if seen else replace(mine, reviewed_revision=4)
    assert await saves.save(again) == {"application": 5}


async def test_each_setting_is_compared_with_what_its_own_review_saw(saves):
    memory = "sandbox_memory_mib"
    await saves.save(_servers(0, sandbox_memory_mib=1024), by=_BEN)
    await saves.save(_servers(1, sandbox_memory_mib=2048), by=_BEN)
    await saves.save(_servers(2, sandbox_memory_mib=1024), by=_BEN)

    mine = _servers(1, sandbox_memory_mib=4096, agent_timeout_s=900)
    # Written over 2048, which is gone again.
    assert await saves.conflicts(replace(mine, reviewed={memory: 2})) == {
        memory: (1024, "admin:ben")
    }
    # Written over 1024, which it is again.
    assert await saves.save(replace(mine, reviewed={memory: 1})) == {"servers": 4}


async def test_an_old_draft_does_not_make_a_new_one_conflict(saves, monkeypatch):
    """The record that is missing is one that only the older draft needs."""
    await _without_a_record(saves, monkeypatch, _servers(0, agent_timeout_s=900))
    await saves.save(_servers(1, lease_ttl_s=900), by=_BEN)

    mine = _servers(0, sandbox_memory_mib=2048, terminal_max_sessions=9)
    needed = {"terminal_max_sessions": (_default("terminal_max_sessions"), None)}
    assert await saves.conflicts(replace(mine, reviewed={"sandbox_memory_mib": 1})) == needed
    with monkeypatch.context() as patched:
        patched.setattr(configuration, "_MAX_REVISIONS_READ", 1)
        assert await saves.conflicts(replace(mine, reviewed={"sandbox_memory_mib": 1})) == needed
    both = {"sandbox_memory_mib": 1, "terminal_max_sessions": 2}
    assert await saves.save(replace(mine, reviewed=both)) == {"servers": 3}


async def test_one_revision_above_the_current_one_makes_every_change_a_conflict(saves):
    """The database was put back, and the older reviews are of what is gone as well."""
    await saves.save(_servers(0, sandbox_memory_mib=1024), by=_BEN)
    mine = _servers(1, sandbox_memory_mib=2048, agent_timeout_s=900)
    assert await saves.conflicts(replace(mine, reviewed={"agent_timeout_s": 9})) == {
        "sandbox_memory_mib": (1024, None),
        "agent_timeout_s": (_default("agent_timeout_s"), None),
    }


async def test_a_conflict_after_a_restore_is_settled_by_the_revision_it_names(saves):
    """The page sends that revision for each setting, and the document's as it was."""
    await saves.save(_servers(0, sandbox_memory_mib=1024), by=_BEN)
    mine = _servers(9, sandbox_memory_mib=2048, agent_timeout_s=900)
    both = {"sandbox_memory_mib", "agent_timeout_s"}
    assert set(await saves.conflicts(mine)) == both
    assert set(await saves.conflicts(replace(mine, reviewed={"sandbox_memory_mib": 1}))) == both

    await saves.save(_servers(1, sandbox_memory_mib=512), by=_BEN)
    assert await saves.conflicts(replace(mine, reviewed=dict.fromkeys(both, 1))) == {
        "sandbox_memory_mib": (512, "admin:ben")
    }
    assert await saves.save(replace(mine, reviewed=dict.fromkeys(both, 2))) == {"servers": 3}


_SENT = [
    (secret, PLACED[document, destination])
    for (document, _), secret in PLACED.items()
    if isinstance(secret, Setting)
    for destination in secret.sent_to
]


@pytest.mark.parametrize(
    ("secret", "destination"), _SENT, ids=[f"{one.key}-{at.key}" for one, at in _SENT]
)
async def test_every_secret_says_which_destination_somebody_changed(saves, secret, destination):
    """From the settings as they are declared, whichever document they are in."""
    reviewed = {"application": 1, "sandbox-archive": 0}[secret.document]
    value = another_value(destination)
    # Both, since half of an access key is refused.
    theirs = {destination.key: value, secret.key: "t" * 40}
    await saves.save(Edit(secret.document, theirs, reviewed_revision=reviewed), by=_BEN)

    with pytest.raises(ConfigurationChanged) as raised:
        await saves.save(Edit(secret.document, {secret.key: "m" * 40}, reviewed_revision=reviewed))
    [conflict] = raised.value.conflicts
    assert (conflict.key, conflict.value, conflict.by) == (secret.key, True, "admin:ben")
    assert [(one.key, one.value, one.by) for one in conflict.destinations] == [
        (destination.key, value, "admin:ben")
    ]


async def test_a_destination_that_the_save_sets_itself_is_not_named(saves):
    """The administrator chose that address with the secret; the other one somebody else did."""
    await saves.save(_application(1, **_SMTP))
    theirs = {"accounts.smtp_host": "other.example.org", "accounts.smtp_port": 2525}
    await saves.save(_application(2, **theirs, **{"accounts.smtp_password": None}), by=_BEN)

    mine = {"accounts.smtp_host": "mine.example.org", "accounts.smtp_password": "for-my-host"}
    with pytest.raises(ConfigurationChanged) as raised:
        await saves.save(_application(2, **mine))
    host, password = raised.value.conflicts
    assert (host.key, host.value) == ("accounts.smtp_host", "other.example.org")
    assert not host.destinations
    assert [one.key for one in password.destinations] == ["accounts.smtp_port"]


async def test_a_mounted_key_is_not_sent_to_a_new_address(saves, monkeypatch, tmp_path):
    file = tmp_path / "github-app.pem"
    file.write_text("mounted")
    monkeypatch.setenv("AGENT_GITHUB_APP_PRIVATE_KEY_PATH", str(file))
    moved = {"github_api_url": "https://github.example.org"}
    refused = await saves.refused(_application(1, **moved))
    assert set(refused) == {("application", "github_app_private_key")}
    entered = _application(1, **moved, github_app_private_key="entered")
    assert await saves.save(entered) == {"application": 2}
    assert set(await saves.refused(_application(2, github_app_private_key=None))) == {
        ("application", "github_app_private_key")
    }


async def test_an_unchanged_secret_and_an_equal_value_are_no_change(saves):
    await saves.save(_application(1, serper_api_key="same", apps=7))
    assert await saves.save(_application(2, serper_api_key="same", apps=7)) == {"application": 2}
    assert len(await _records(saves)) == 1


async def test_null_returns_each_document_to_its_default(saves):
    first = await saves.revision("cedar")
    await saves.save(
        _application(1, apps=7),
        _servers(0, sandbox_memory_mib=1024, active_host="birch"),
        _server("cedar", first, slots=8, agent_timeout_s=600),
    )
    await saves.save(
        _application(2, apps=None),
        _servers(1, sandbox_memory_mib=None, active_host=""),
        _server("cedar", first + 1, slots=None, agent_timeout_s=None),
    )

    _, values = await saves.store.settings.read_settings()
    assert "accounts.signup_per_hour" not in values
    settings.apply_settings(3, values)
    default = settings.SETTINGS_BY_KEY["accounts.signup_per_hour"].default
    assert settings.integer_setting("accounts.signup_per_hour") == default
    settings.reset_settings()
    assert await saves.hosts.host_settings() == (2, {})
    cedar = await saves.hosts.get_host(host="cedar")
    assert (cedar["slots_desired"], cedar["settings_desired"]) == (None, {})
    assert await saves.db.fetchval("SELECT active_host FROM agent_runner_policy") is None


async def test_a_secret_that_no_longer_decrypts_is_replaced_but_not_an_encryption_key(saves):
    await saves.save(_application(1, serper_api_key="first", compute_encryption_key="k" * 40))
    broken = '"broken"'
    await saves.db.execute(
        f"""UPDATE agent_settings SET "values" =
            jsonb_set("values", '{{serper_api_key,ciphertext}}', '{broken}')"""
    )
    # Another setting is not saved with it: no process would take the settings over.
    assert await saves.refused(_application(2, apps=7)) == {
        (
            "application",
            "serper_api_key",
        ): "Stored secret for Serper API key (serper_api_key) could "
        "not be decrypted. Enter it again, or clear it."
    }
    assert await saves.save(_application(2, apps=7, serper_api_key="second")) == {"application": 3}
    await saves.db.execute(
        f"""UPDATE agent_settings SET "values" =
            jsonb_set("values", '{{compute_encryption_key,ciphertext}}', '{broken}')"""
    )
    refused = await saves.refused(_application(3, compute_encryption_key="n" * 40))
    assert set(refused) == {("application", "compute_encryption_key")}
    with pytest.raises(settings.SettingsEncryptionError):
        await saves.save(_application(3, apps=8))


async def test_a_saved_value_outside_the_limits_is_a_problem(saves):
    await saves.db.execute(
        """UPDATE agent_runner_policy SET host_settings = '{"sandbox_memory_mib": -5}'"""
    )
    documents, _ = await saves.store.configuration.read()
    assert set(documents[1].problems) == {"sandbox_memory_mib"}


async def test_a_draining_server_that_went_silent_is_not_connected(saves):
    await saves.db.execute("UPDATE agent_runner_hosts SET status = 'draining'")
    await saves.db.execute(
        "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '2 minutes' "
        "WHERE host = 'cedar'"
    )
    _, servers = await saves.store.configuration.read()
    assert [one.host for one in servers] == ["birch"]


async def test_what_is_saved_is_read_with_what_each_server_uses(saves):
    await saves.hosts.record_host_heartbeat(
        host="birch",
        settings_applied={"sandbox_memory_mib": 1024},
        sandbox_archive_settings_applied_revision=0,
    )
    await saves.save(
        _application(1, apps=7),
        _servers(0, sandbox_memory_mib=1024, active_host="birch"),
        _server("cedar", await saves.revision("cedar"), sandbox_memory_mib=2048),
    )
    await saves.db.execute("UPDATE agent_runner_hosts SET status = 'offline' WHERE host = 'cedar'")

    documents, servers = await saves.store.configuration.read()

    assert [(one.document, one.revision) for one in documents] == [
        ("application", 2),
        ("servers", 1),
        ("sandbox-archive", 0),
        ("compute", 0),
        ("autoscaling", 0),
    ]
    assert documents[0].values["accounts.signup_per_hour"] == 7
    assert documents[1].values == {"sandbox_memory_mib": 1024, "active_host": "birch"}
    assert [(one.host, one.own, one.applied, one.archive_revision) for one in servers] == [
        ("birch", {}, {"sandbox_memory_mib": 1024}, 0)
    ]


async def test_an_encryption_key_that_is_in_use_is_said_to_stay(saves):
    documents, _ = await saves.store.configuration.read()
    assert "compute_encryption_key" not in documents[0].fixed
    await saves.save(_application(1, compute_encryption_key="k" * 40))
    documents, _ = await saves.store.configuration.read()
    assert "compute_encryption_key" in documents[0].fixed


async def test_a_value_that_is_the_default_is_stored_without_a_change(saves):
    """A later release may have another default, and somebody chose this value."""
    await saves.save(_application(1, max_attempts=None))
    recorded = await _records(saves)
    chosen = settings.SETTINGS_BY_KEY["max_attempts"].default

    assert await saves.save(_application(1, max_attempts=chosen)) == {"application": 1}

    assert await _records(saves) == recorded
    _, values = await saves.store.settings.read_settings()
    assert values["max_attempts"] == chosen


async def test_a_stored_default_is_forgotten_without_a_change(saves):
    """A first start stores every setting, and the next release may have another default."""
    apps, name = "accounts.signup_per_hour", "site.app_name"
    memory = _default("sandbox_memory_mib")
    _, values = await saves.store.settings.read_settings()
    assert values[name] == settings.SETTINGS_BY_KEY[name].default
    await saves.save(_servers(0, sandbox_memory_mib=memory + 1), _application(1, apps=9))
    await saves.save(_servers(1, sandbox_memory_mib=memory))
    recorded = await _records(saves)

    saved = await saves.save(
        _application(2, name=None), _servers(2, sandbox_memory_mib=None), by=_BEN
    )

    assert saved == {"application": 2, "servers": 2}
    assert await _records(saves) == recorded
    _, values = await saves.store.settings.read_settings()
    assert (name in values, values[apps]) == (False, 9)
    assert await saves.hosts.host_settings() == (2, {})
    # Beside a change, and with somebody else at the values from before.
    await saves.save(_application(2, apps=8, max_attempts=None))
    _, values = await saves.store.settings.read_settings()
    assert "max_attempts" not in values
    [*_, (*_, details)] = await _records(saves)
    assert set(details["changes"]) == {apps}
    assert await saves.save(_application(2, name="Mine"), _servers(2, sandbox_memory_mib=1024)) == {
        "application": 4,
        "servers": 3,
    }


async def test_undo_is_a_save_of_the_earlier_values(saves):
    """Over two documents, and what somebody else changed in between stays."""
    await saves.save(_application(1, apps=7), _servers(0, sandbox_memory_mib=1024))
    saved = await saves.save(_application(2, apps=9), _servers(1, sandbox_memory_mib=2048))
    await saves.save(_application(3, name="Theirs"), by=_BEN)

    await saves.save(
        _application(saved["application"], apps=7),
        _servers(saved["servers"], sandbox_memory_mib=1024),
    )

    _, values = await saves.store.settings.read_settings()
    assert (values["accounts.signup_per_hour"], values["site.app_name"]) == (7, "Theirs")
    assert await saves.hosts.host_settings() == (3, {"sandbox_memory_mib": 1024})
