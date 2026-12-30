"""Who changed the configuration, as the route reads it from the records."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.audit import BY_ADMIN
from tests.support.host_pool import enrol
from tests.support.services import use_services

from cloud_agent import settings
from cloud_agent.api import admin_audit, admin_configuration
from cloud_agent.api.deps import verify_admin_access
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.application.configuration import checked_edits
from cloud_agent.deployment import site_content
from cloud_agent.domain.configuration import Edit

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_URL = "/admin/agent/configuration/history"
_NAME, _LIMIT = "site.app_name", "accounts.signup_per_hour"
_DEFAULT = settings.SETTINGS_BY_KEY[_NAME].default
_SECRET_GONE = "A secret is not recorded. Enter it again."


@pytest.fixture(name="trail")
async def _trail(host_pool_db, host_pool_store, hosts, monkeypatch):
    """The route, with two servers, and saves by one administrator or another."""
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "settings-root-key-for-save-tests-00001")
    monkeypatch.setenv("AGENT_WEB_ORG_NAME", "Example University")
    store = host_pool_store
    for name in ("cedar", "birch"):
        await enrol(store, name, hosts, slots_total=4)
    await store.settings.seed_settings(settings.initial_settings())
    app = FastAPI()
    app.include_router(admin_configuration.router)
    app.include_router(admin_audit.router)
    install_domain_errors(app)
    use_services(app, storage=store)
    app.dependency_overrides[verify_admin_access] = lambda: "admin:ada"

    async def save(document: str, changes: dict[str, Any], host=None, *, by="ada", note=None):
        checked, refused = checked_edits([Edit(document, changes, host)])
        await store.configuration.save(
            checked, refused=refused, actor_id=f"admin:{by}", admin_ip="192.0.2.1", note=note
        )

    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
    ) as client:

        async def in_audit_log(**query: Any) -> dict[str, Any]:
            answer = await client.get("/admin/agent/audit-log", params=query)
            assert answer.status_code == 200, answer.text
            return answer.json()

        async def ask(**query: Any) -> dict[str, Any]:
            """The answer. The Audit log has the same records when it is asked for one setting."""
            answer = await client.get(_URL, params=query)
            assert answer.status_code == 200, answer.text
            history = answer.json()
            if "key" in query:
                asked = {name: value for name, value in query.items() if name != "key"}
                records = await in_audit_log(**asked, setting=query["key"], actors="all")
                told = [one["id"] for one in history["changes"] if one["id"]]
                assert [entry["id"] for entry in records["entries"]] == told
                assert records["next_before"] == history["next_before"]
            return history

        async def values(document: str, key: str, host: str | None = None) -> list[tuple[Any, ...]]:
            """Each value with who gave it, and whether it is in use."""
            asked = {"document": document, "key": key, **({"host": host} if host else {})}
            changes = (await ask(**asked))["changes"]
            assert all((one["origin"] == "save") == (one["by"] is not None) for one in changes)
            assert all((one["id"] is None) == (one["at"] is None) for one in changes)
            return [
                (one["value"], one["by"] and one["by"]["actor_id"], one["origin"], one["in_use"])
                for one in changes
            ]

        yield SimpleNamespace(
            save=save,
            ask=ask,
            values=values,
            in_audit_log=in_audit_log,
            client=client,
            db=host_pool_db,
            store=store,
            hosts=hosts,
        )


async def test_a_setting_says_who_changed_it_from_what_to_what_and_why(trail):
    assert await trail.ask(document="application", key=_NAME) == {
        "changes": [],
        "next_before": None,
    }
    await trail.save("application", {_NAME: "Example", _LIMIT: 7}, note="Course week")
    await trail.save("application", {_LIMIT: 9}, by="ben")
    await trail.save("application", {_NAME: "Theirs"}, by="ben")

    answer = await trail.ask(document="application", key=_NAME)

    assert [
        (one["previous"], one["value"], one["by"]["actor_id"], one["note"], one["revision"])
        for one in answer["changes"]
    ] == [
        ("Example", "Theirs", "admin:ben", None, 4),
        (_DEFAULT, "Example", "admin:ada", "Course week", 2),
    ]
    assert [one["in_use"] for one in answer["changes"]] == [True, False]
    assert {(one["document"], one["host"], one["key"]) for one in answer["changes"]} == {
        ("application", None, _NAME)
    }
    assert {(one["final"], one["value_final"]) for one in answer["changes"]} == {(None, None)}


async def test_a_value_from_the_environment_has_nobody_who_saved_it(trail):
    organization = "site.org_name"
    assert await trail.values("application", organization) == [
        ("Example University", None, "earlier", True)
    ]
    await trail.save("application", {organization: "Theirs"})
    await trail.save("application", {organization: None})
    default = settings.SETTINGS_BY_KEY[organization].default
    assert await trail.values("application", organization) == [
        (default, "admin:ada", "save", True),
        ("Theirs", "admin:ada", "save", False),
        ("Example University", None, "earlier", False),
    ]


async def test_a_value_without_a_record_is_not_given_to_who_saved_the_last_one(trail):
    await trail.save("application", {_LIMIT: 7})
    await trail.db.execute(
        """UPDATE agent_settings SET "values" = jsonb_set("values", $1::text[], '9')""", [_LIMIT]
    )
    assert await trail.values("application", _LIMIT) == [
        (9, None, "unrecorded", True),
        (7, "admin:ada", "save", False),
    ]


async def test_a_domain_added_by_the_release_before_says_where_its_record_is(trail):
    """That release writes the table, and a record that no setting is named in."""
    domains = "accounts.signup_domains"

    async def added(domain: str) -> list[tuple[Any, ...]]:
        await trail.db.execute(
            "INSERT INTO agent_local_signup_domains (domain, is_wildcard, created_by) "
            "VALUES ($1, FALSE, 'admin:ben')",
            domain,
        )
        changes = (await trail.ask(document="application", key=domains))["changes"]
        return [(one["value"], one["origin"], bool(one["elsewhere"])) for one in changes]

    assert await added("lab.edu") == [("lab.edu", "earlier", True)]
    await trail.save("application", {domains: "a.edu"})
    assert await added("b.edu") == [
        ("a.edu, b.edu", "unrecorded", True),
        ("a.edu", "save", False),
        ("lab.edu", "earlier", True),
    ]


async def test_a_secret_says_that_it_was_set_replaced_or_removed_and_no_more(trail):
    answers = []
    for value in ("first-value", "second-value", None):
        await trail.save("application", {"serper_api_key": value})
        # Also while a secret is set, whose stored form is read for the value in use.
        answers.append(
            await trail.client.get(
                _URL, params={"document": "application", "key": "serper_api_key"}
            )
        )

    in_use = [answer.json()["changes"][0] for answer in answers]
    assert [(one["value"], one["origin"], one["in_use"]) for one in in_use] == [
        (True, "save", True),
        (True, "save", True),
        (False, "save", True),
    ]
    changes = answers[-1].json()["changes"]
    assert [(one["previous"], one["value"], one["in_use"]) for one in changes] == [
        (True, False, True),
        (True, True, False),
        (False, True, False),
    ]
    assert {(one["secret"], one["final"], one["value_final"]) for one in changes} == {
        (True, _SECRET_GONE, _SECRET_GONE)
    }
    for answer in answers:
        for hidden in ("first-value", "second-value", "ciphertext"):
            assert hidden not in answer.text


async def test_a_secret_without_a_record_says_only_that_it_is_set(trail):
    await trail.save("application", {"serper_api_key": "first-value"})
    await trail.db.execute("DELETE FROM agent_admin_audit_log")
    answer = await trail.client.get(
        _URL, params={"document": "application", "key": "serper_api_key"}
    )
    [change] = answer.json()["changes"]
    assert (change["value"], change["secret"], change["origin"]) == (True, True, "earlier")
    assert "ciphertext" not in answer.text


async def test_a_plain_record_of_what_is_a_secret_now_says_only_that_it_was_set(trail):
    """An earlier release may have had the setting before it was declared secret."""
    values = [(None, "first-value"), ("first-value", "second-value"), ("second-value", None)]
    for old, new in values:
        await _live_record(
            trail,
            "agent.settings.update",
            {"changes": {"serper_api_key": {"previous": old, "value": new}}},
            ("setting", "application"),
        )
    answer = await trail.client.get(_URL, params={"document": "application"})
    assert [
        (one["previous"], one["value"], one["secret"], one["value_final"])
        for one in answer.json()["changes"]
    ] == [
        (True, False, True, _SECRET_GONE),
        (True, True, True, _SECRET_GONE),
        (False, True, True, _SECRET_GONE),
    ]
    assert "-value" not in answer.text


async def test_a_text_that_was_cut_says_so_and_is_still_known_as_the_one_in_use(trail):
    first, second = "a" * 5000, "a" * 4999 + "b"
    for text in (first, second):
        await trail.save("application", {"accounts.terms_text": text})
    newer, older = (await trail.ask(document="application", key="accounts.terms_text"))["changes"]
    cut = "Only the start of this text was recorded."
    assert (newer["in_use"], newer["value_final"], newer["final"]) == (True, cut, cut)
    assert (older["in_use"], older["value_final"], older["final"]) == (False, cut, None)
    assert newer["value"].startswith("a" * 4096 + "… (5,000 characters")
    start = {"start": "a" * 4096, "length": 5000}
    assert (newer["value_cut"], newer["previous_cut"]) == (start, start)
    assert (older["value_cut"], older["previous_cut"]) == (start, None)


async def test_a_long_text_that_was_recorded_whole_is_the_one_in_use(trail):
    whole = "a" * 5000
    await trail.save("application", {"accounts.terms_text": whole})
    await trail.db.execute("DELETE FROM agent_admin_audit_log")
    await _live_record(
        trail,
        "agent.settings.update",
        {"changes": {"accounts.terms_text": {"previous": "Before", "value": whole}}},
        ("setting", "application"),
    )
    changes = (await trail.ask(document="application", key="accounts.terms_text"))["changes"]
    assert [(one["value"], one["origin"], one["in_use"]) for one in changes] == [
        (whole, "save", True),
        ("Before", "earlier", False),
    ]
    # Nothing of it is missing, so it can be saved again.
    assert changes[0]["value_final"] is None


async def test_a_record_that_names_a_setting_twice_counts_once(trail):
    policy = {"s3_uri": "s3://first-archives/cloud-agent/sandbox", "bucket": "first-archives"}
    moved = {"s3_uri": "s3://second-archives/cloud-agent/sandbox", "bucket": "second-archives"}
    await _live_record(
        trail,
        "agent.sandbox_archive_settings.set",
        {"old_settings": policy, "new_settings": moved},
        ("setting", "sandbox_archive"),
    )
    changes = (await trail.ask(document="sandbox-archive", key="bucket"))["changes"]
    assert [(one["previous"], one["value"]) for one in changes if one["origin"] == "save"] == [
        ("first-archives", "second-archives")
    ]


async def test_the_terms_of_the_site_files_are_in_use_and_not_the_saved_ones(trail, monkeypatch):
    await trail.save("application", {"accounts.terms_text": "Saved terms"})
    monkeypatch.setattr(
        site_content, "site_content", lambda: SimpleNamespace(terms={"en": "Our terms"})
    )
    assert await trail.values("application", "accounts.terms_text") == [
        ("Our terms", None, "unrecorded", True),
        ("Saved terms", "admin:ada", "save", False),
    ]


async def test_a_long_history_comes_in_pages(trail):
    organization = "site.org_name"
    for number in range(4):
        await trail.save("application", {organization: f"Name {number}"})
        await trail.save("application", {_LIMIT: 20 + number})

    asked = {"document": "application", "key": organization, "limit": 2}
    pages = [await trail.ask(**asked)]
    pages.append(await trail.ask(**asked, before=pages[0]["next_before"]))

    assert pages[1]["next_before"] is None
    assert [[(one["value"], one["in_use"]) for one in page["changes"]] for page in pages] == [
        [("Name 3", True), ("Name 2", False)],
        [("Name 1", False), ("Name 0", False), ("Example University", False)],
    ]


async def test_what_every_server_and_one_server_has(trail):
    memory = "sandbox_memory_mib"
    assert await trail.values("server", memory, "cedar") == []
    await trail.save("servers", {memory: 8192, "active_host": "birch"})
    await trail.save("servers", {memory: 4096})
    await trail.save("server", {memory: 1024, "slots": 8}, "cedar", by="ben")
    await trail.save("server", {memory: None}, "cedar")
    await trail.hosts.set_active_runner_host(host="cedar", **BY_ADMIN)

    assert await trail.values("servers", memory) == [
        (4096, "admin:ada", "save", True),
        (8192, "admin:ada", "save", False),
    ]
    assert await trail.values("server", memory, "cedar") == [
        (None, "admin:ada", "save", True),
        (1024, "admin:ben", "save", False),
    ]
    assert await trail.values("server", "slots", "cedar") == [(8, "admin:ben", "save", True)]
    assert await trail.values("server", "slots", "birch") == []
    # Chosen alone it is recorded under the server, and with a setting under the settings.
    assert await trail.values("servers", "active_host") == [
        ("cedar", "admin:test", "save", True),
        ("birch", "admin:ada", "save", False),
    ]


async def test_a_server_keeps_its_history_under_a_new_name_and_not_when_it_is_added_again(trail):
    await trail.save("server", {"slots": 8}, "cedar")
    await trail.hosts.record_host_heartbeat(host="cedar", physical_host="new-name")
    assert await trail.values("server", "slots", "cedar") == [(8, "admin:ada", "save", True)]

    await trail.db.execute("DELETE FROM agent_runner_hosts WHERE host = 'cedar'")
    gone = await trail.client.get(
        _URL, params={"document": "server", "host": "cedar", "key": "slots"}
    )
    assert gone.status_code == 404
    assert gone.json()["detail"]["error"]["message"] == "There is no server cedar."

    await enrol(trail.store, "cedar", trail.hosts, slots_total=4)
    assert await trail.values("server", "slots", "cedar") == []
    # The list of all changes still has it.
    assert [(one["host"], one["value"]) for one in (await trail.ask())["changes"]] == [("cedar", 8)]


async def test_a_setting_that_is_not_there_is_not_one_that_nobody_changed(trail):
    gone = await trail.client.get(_URL, params={"document": "servers", "key": _NAME})
    assert gone.status_code == 404
    assert gone.json()["detail"]["error"]["type"] == "setting_not_found"


async def test_who_acted_is_named_as_in_the_audit_log(trail):
    ada, ben = "0" * 25 + "A", "0" * 25 + "B"
    await trail.db.executemany(
        "INSERT INTO agent_local_accounts (id, user_name) VALUES ($1, $2)",
        [(ada, "ada"), (ben, "ben")],
    )
    await trail.save("application", {_LIMIT: 7}, by=ben)
    await trail.save("application", {_LIMIT: 8}, by=ada)
    await trail.db.execute(
        """UPDATE agent_local_accounts
           SET status = 'deleted', deleted_at = NOW(), erased_at = NOW(), user_name = NULL
           WHERE id = $1""",
        ben,
    )
    changes = (await trail.ask(document="application", key=_LIMIT))["changes"]
    assert [
        (one["by"]["actor_label"], one["by"]["actor_account_id"], one["by"]["actor_erased"])
        for one in changes
    ] == [("ada", ada, False), ("ben", ben, True)]
    assert {one["by"]["actor_type"] for one in changes} == {"admin"}


async def test_the_latest_changes_of_every_document_in_one_list(trail):
    await trail.save("application", {_NAME: "Example", "serper_api_key": "hidden"})
    await trail.save("servers", {"sandbox_memory_mib": 8192})
    await trail.save("sandbox-archive", {"region": "us-east-1"}, by="ben")
    await trail.save("server", {"slots": 8}, "cedar")
    # No setting of the configuration.
    await _live_record(trail, "agent.runner_host.drain", {"host": "birch"}, ("host", "birch"))

    latest = await trail.ask(limit=3)

    assert [
        (one["document"], one["host"], one["key"], one["previous"], one["value"])
        for one in latest["changes"]
    ] == [
        ("server", "cedar", "slots", None, 8),
        ("sandbox-archive", None, "region", "", "us-east-1"),
        ("servers", None, "sandbox_memory_mib", None, 8192),
    ]
    assert {one["in_use"] for one in latest["changes"]} == {None}
    rest = await trail.ask(before=latest["next_before"])
    assert {(one["key"], one["value"]) for one in rest["changes"]} == {
        ("serper_api_key", True),
        (_NAME, "Example"),
    }
    assert rest["next_before"] is None
    assert [one["key"] for one in (await trail.ask(document="servers"))["changes"]] == [
        "sandbox_memory_mib"
    ]


async def test_the_records_of_one_save_share_who_and_when(trail):
    """The web app joins them by these: each document has a record of its own."""
    await trail.save("application", {_LIMIT: 9})
    edits, refused = checked_edits(
        [Edit("application", {_LIMIT: 7}), Edit("servers", {"agent_timeout_s": 1800})]
    )
    await trail.store.configuration.save(
        edits, refused=refused, actor_id="admin:ada", admin_ip="192.0.2.1"
    )
    servers, application, before = (await trail.ask())["changes"]
    assert (servers["document"], application["document"]) == ("servers", "application")
    assert servers["id"] != application["id"]
    assert (servers["at"], servers["by"]) == (application["at"], application["by"])
    assert before["at"] != application["at"]


async def test_what_the_control_plane_did_by_itself_is_among_the_latest_changes_when_asked(trail):
    await trail.save("server", {"slots": 8}, "cedar")
    await trail.db.execute("UPDATE agent_admin_audit_log SET actor_id = 'service:autoscaling'")
    await trail.save("server", {"slots": 6}, "cedar")

    async def slots(**asked) -> list[tuple[Any, ...]]:
        changes = (await trail.ask(**asked))["changes"]
        return [(one["value"], one["by"]["actor_type"]) for one in changes]

    everyone = [(6, "admin"), (8, "service")]
    assert await slots() == [(6, "admin")]
    assert await slots(document="server", host="cedar") == [(6, "admin")]
    assert await slots(actors="all") == everyone
    # The history of one setting has no value that comes from nowhere.
    assert await slots(document="server", host="cedar", key="slots") == everyone
    # The Audit log leaves automation out as it does without a setting.
    people = await trail.in_audit_log(document="server", host="cedar", setting="slots")
    assert [entry["actor_type"] for entry in people["entries"]] == ["admin"]


async def _live_record(trail, action: str, details: dict, target=("setting", "x")) -> None:
    """As the release before the audited saves wrote it."""
    await trail.db.execute(
        """INSERT INTO agent_admin_audit_log
               (action, actor_id, admin_ip, target_type, target_id, details, success, outcome)
           VALUES ($1, 'admin:ada', '192.0.2.1', $2, $3, $4::jsonb, TRUE, 'applied')""",
        action,
        *target,
        json.dumps(details),
    )


async def test_the_records_of_the_live_release_keep_their_values(trail):
    policy = {
        "enabled": True,
        "s3_uri": "s3://first-archives/cloud-agent/sandbox",
        "region": "us-east-1",
        "aws_secret_access_key_configured": True,
    }
    moved = {**policy, "s3_uri": "s3://second-archives/cloud-agent/sandbox"}
    for number, (old, new) in enumerate([(policy, moved), (moved, moved)]):
        await _live_record(
            trail,
            "agent.sandbox_archive_settings.set",
            {
                "old_revision": number,
                "new_revision": number + 1,
                "old_settings": old,
                "new_settings": new,
            },
            ("setting", "sandbox_archive"),
        )
    limits, cedar = ("setting", "host_defaults"), ("host", "cedar")
    values = {"agent_timeout_s": 7200, "lease_ttl_s": None}
    old = {"agent_timeout_s": 1800, "lease_ttl_s": None}
    await _live_record(
        trail, "agent.host_settings.set", {"changes": values, "old_values": old}, limits
    )
    for _ in range(3):
        await _live_record(
            trail, "agent.host_settings.set", {"changes": values, "old_values": values}, limits
        )
    await _live_record(
        trail, "agent.runner_host.set_active", {"old_host": "birch", "new_host": "cedar"}, cedar
    )
    slots = {"host": "cedar", "old_slots": None, "new_slots": 8, "reported": 4}
    await _live_record(trail, "agent.runner_host.set_slots", slots, cedar)

    async def changed(document, key, **host) -> list[tuple[Any, ...]]:
        found = await trail.ask(document=document, key=key, **host)
        return [
            (one["revision"], one["previous"], one["value"])
            for one in found["changes"]
            if one["origin"] == "save"
        ]

    assert await changed("sandbox-archive", "bucket") == [(1, "first-archives", "second-archives")]
    assert await changed("sandbox-archive", "region") == []
    # Nothing else can have changed in a save that was recorded.
    assert await changed("sandbox-archive", "aws_secret_access_key") == [(2, True, True)]
    assert await changed("servers", "agent_timeout_s") == [(None, 1800, 7200)]
    assert await changed("servers", "lease_ttl_s") == []
    assert await changed("servers", "active_host") == [(None, "birch", "cedar")]
    assert await changed("server", "slots", host="cedar") == [(None, None, 8)]
    # A page is full although the newest records tell of no change.
    [latest] = (await trail.ask(document="servers", limit=1))["changes"]
    assert latest["key"] == "active_host"
    second = await trail.ask(document="servers", limit=1, before=latest["id"])
    assert [(one["key"], one["value"]) for one in second["changes"]] == [("agent_timeout_s", 7200)]
    assert len((await trail.ask())["changes"]) == 5


async def test_a_failed_action_changed_nothing(trail):
    await trail.save("application", {_LIMIT: 7})
    await trail.db.execute("UPDATE agent_admin_audit_log SET success = FALSE, outcome = 'failed'")
    assert (await trail.ask())["changes"] == []
    [kept] = (await trail.ask(document="application", key=_LIMIT))["changes"]
    assert (kept["value"], kept["origin"]) == (7, "earlier")
