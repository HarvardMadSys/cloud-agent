"""The Audit log route: what it asks the trail for, and what it answers."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.support.services import use_services

from cloud_agent.api import admin_audit
from cloud_agent.domain.audit import ACTIONS, PEOPLE, actions_in
from cloud_agent.domain.audited_changes import RecordedChange

ADMIN = {"Authorization": "Bearer test-audit-admin"}


def _row(row_id: int, action: str = "agent.runner_host.drain", **over: Any) -> dict[str, Any]:
    return {
        "id": row_id,
        "action": action,
        "actor_id": "admin:u-1",
        "actor_type": "admin",
        "actor_label": "juncheng",
        "actor_deleted": False,
        "actor_erased": False,
        "admin_ip": "203.0.113.9",
        "target_user_id": None,
        "subject_label": None,
        "subject_deleted": False,
        "subject_erased": False,
        "target_type": "host",
        "target_id": "rtx6000b",
        "target_label": None,
        "details": {"host": "rtx6000b"},
        "changes": [],
        "success": True,
        "outcome": "applied",
        "reason": None,
        "correlation_id": None,
        "result": None,
        "result_at": None,
        "progress_at": None,
        "created_at": datetime(2026, 10, 9, 12, 0, tzinfo=UTC),
        **over,
    }


class FakeTrail:
    """Answers with canned rows, newest first, and remembers how it was asked."""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.failures: tuple[int, datetime | None] = (0, None)

    async def list_admin_actions(self, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls.append(kwargs)
        return self.rows[: kwargs["limit"]]

    async def write_failures_since(self, since: datetime) -> tuple[int, datetime | None]:
        return self.failures


@pytest.fixture
async def audit_api(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-audit-admin")
    trail = FakeTrail()
    app = FastAPI()
    use_services(app, storage=SimpleNamespace(audit_log=trail))
    app.include_router(admin_audit.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, trail, app


@pytest.mark.asyncio
async def test_only_an_admin_reads_the_trail(audit_api) -> None:
    client, trail, _ = audit_api
    response = await client.get("/admin/agent/audit-log")
    assert response.status_code in {401, 403}
    assert trail.calls == []


@pytest.mark.asyncio
async def test_a_page_is_newest_first_with_a_cursor_to_the_next(audit_api) -> None:
    client, trail, _ = audit_api
    trail.rows = [_row(5), _row(4), _row(3)]
    trail.failures = (3, datetime(2026, 11, 5, 8, 0, tzinfo=UTC))

    response = await client.get("/admin/agent/audit-log?limit=2", headers=ADMIN)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert [entry["id"] for entry in body["entries"]] == [5, 4]
    assert body["next_before"] == 4
    # One more than the page, to learn whether an older page exists.
    assert trail.calls[0]["limit"] == 3
    assert trail.calls[0]["before_id"] is None
    # Recent write failures are reported beside the page.
    assert body["write_failures"] == {"count": 3, "latest_at": "2026-11-05T08:00:00Z"}


@pytest.mark.asyncio
async def test_people_are_shown_unless_everything_is_asked_for(audit_api) -> None:
    """Automation, the control plane's policy and self-service stay out by default."""
    client, trail, _ = audit_api

    await client.get("/admin/agent/audit-log", headers=ADMIN)
    await client.get("/admin/agent/audit-log?actors=all", headers=ADMIN)

    default, everything = trail.calls
    assert default["actor_types"] == PEOPLE == ("admin", "named_token", "break_glass")
    assert everything["actor_types"] == ()
    assert default["actions"] == everything["actions"] == ()


@pytest.mark.asyncio
async def test_a_filter_asks_only_for_its_own_actions(audit_api) -> None:
    client, trail, _ = audit_api

    await client.get("/admin/agent/audit-log?category=servers", headers=ADMIN)
    await client.get("/admin/agent/audit-log?category=settings", headers=ADMIN)
    await client.get("/admin/agent/audit-log?category=accounts", headers=ADMIN)

    servers, settings, accounts = trail.calls
    assert servers["actions"] == actions_in("servers")
    assert "agent.runner_host.drain" in servers["actions"]
    # A server's own settings are a settings change, shown under one filter only.
    assert "agent.runner_host.set_settings" not in servers["actions"]
    assert "agent.runner_host.set_settings" in settings["actions"]
    assert "agent.compute.cloudlab_defaults.set" in settings["actions"]
    assert "agent.local_account.approve" in accounts["actions"]
    assert "agent.local_account.signup" in accounts["actions"]


@pytest.mark.asyncio
async def test_changes_can_be_asked_for_without_what_was_only_looked_at(audit_api) -> None:
    """The Overview lists the newest changes, however many rows of data access came after them."""
    client, trail, _ = audit_api

    await client.get("/admin/agent/audit-log?kind=change&limit=5", headers=ADMIN)
    await client.get("/admin/agent/audit-log?kind=change&category=servers", headers=ADMIN)
    await client.get("/admin/agent/audit-log?kind=change&category=sensitive_access", headers=ADMIN)

    changes, servers, none = (set(call["actions"]) for call in trail.calls)
    assert changes == {name for name, action in ACTIONS.items() if action.kind == "change"}
    assert "agent.database.query" not in changes
    assert "agent.admin_token.shared_use" not in changes
    assert servers == set(actions_in("servers"))
    # Two filters that no action meets ask for none, and not for every action.
    assert none
    assert not none & set(ACTIONS)


@pytest.mark.asyncio
async def test_a_user_or_a_target_narrows_the_read(audit_api) -> None:
    client, trail, _ = audit_api

    await client.get("/admin/agent/audit-log?user=acct-7", headers=ADMIN)
    await client.get("/admin/agent/audit-log?target_type=sandbox&target_id=asbx_1", headers=ADMIN)

    by_user, by_target = trail.calls
    assert by_user["subject_user_id"] == "acct-7"
    assert by_user["target"] is None
    assert by_target["target"] == ("sandbox", "asbx_1")


@pytest.mark.asyncio
async def test_a_setting_is_named_with_its_document_and_its_server(audit_api) -> None:
    client, trail, _ = audit_api

    async def status(query: str) -> int:
        response = await client.get(f"/admin/agent/audit-log?{query}", headers=ADMIN)
        return response.status_code

    assert await status("document=application&setting=turns.max_running_per_user") == 200
    assert await status("document=server&host=cedar&setting=slots") == 200
    assert await status("document=lease&allocation_id=a1&setting=reason") == 200
    # A setting that a later release no longer has still has its records.
    assert await status("document=servers&setting=gone") == 200
    assert [call["setting"] for call in trail.calls] == [
        ("application", None, "turns.max_running_per_user"),
        ("server", "cedar", "slots"),
        ("lease", "a1", "reason"),
        ("servers", None, "gone"),
    ]
    for incomplete in (
        "setting=slots",
        "document=application",
        "host=cedar",
        "document=server&setting=slots",
        "document=servers&host=cedar&setting=slots",
        "document=lease&host=cedar&setting=reason",
        "document=lease&setting=reason",
        "allocation_id=a1",
        "document=other&setting=slots",
        "document=application&setting=",
    ):
        assert await status(incomplete) == 422, incomplete
    assert len(trail.calls) == 4


@pytest.mark.asyncio
async def test_an_entry_names_who_acted_on_whom(audit_api) -> None:
    """The question the page exists for: which administrator did what to which user."""
    client, trail, _ = audit_api
    trail.rows = [
        _row(
            3,
            "agent.local_account.approve",
            target_user_id="acct-7",
            subject_label="alice@example.com",
            subject_deleted=True,
            target_type="account",
            target_id="acct-7",
            target_label="alice@example.com",
            reason="lab member",
            details={"from": {}, "to": {}},
        ),
    ]

    entry = (await client.get("/admin/agent/audit-log", headers=ADMIN)).json()["entries"][0]

    assert entry["category"] == "accounts"
    assert entry["kind"] == "change"
    assert entry["actor_type"] == "admin"
    assert entry["actor_account_id"] == "u-1"
    assert entry["actor_label"] == "juncheng"
    assert entry["target_user_id"] == "acct-7"
    assert entry["subject_label"] == "alice@example.com"
    assert entry["subject_deleted"] is True
    assert entry["subject_erased"] is False
    assert entry["reason"] == "lab member"
    assert entry["actor_token"] is None


@pytest.mark.asyncio
async def test_a_named_token_entry_names_the_token_and_its_owner(audit_api) -> None:
    """A token's row says which token acted and which administrator owns it."""
    client, trail, _ = audit_api
    trail.rows = [
        _row(
            4,
            actor_id="token:atk_01KQ",
            actor_type="named_token",
            actor_label="ada",
            actor_token_name="deploy-bot",
            actor_token_owner_id="u-1",
        ),
        _row(3, actor_id="token:atk_gone", actor_type="named_token", actor_label=None),
    ]

    named, lost = (await client.get("/admin/agent/audit-log", headers=ADMIN)).json()["entries"]

    assert named["actor_type"] == "named_token"
    assert named["actor_account_id"] is None
    assert named["actor_label"] == "ada"
    assert named["actor_token"] == {
        "id": "atk_01KQ",
        "name": "deploy-bot",
        "owner_account_id": "u-1",
    }
    assert lost["actor_token"] == {"id": "atk_gone", "name": None, "owner_account_id": None}


@pytest.mark.asyncio
async def test_an_entry_says_whether_an_account_was_since_closed_or_erased(audit_api) -> None:
    """An erased account stays ``deleted``, so a second flag tells it from a closed one."""
    client, trail, _ = audit_api
    trail.rows = [
        _row(
            4,
            "agent.local_account.suspend",
            actor_deleted=True,
            actor_erased=True,
            target_user_id="acct-8",
            subject_label="bob@example.com",
            subject_deleted=True,
            subject_erased=True,
            target_type="account",
            target_id="acct-8",
        ),
    ]

    entry = (await client.get("/admin/agent/audit-log", headers=ADMIN)).json()["entries"][0]

    assert (entry["actor_deleted"], entry["actor_erased"]) == (True, True)
    assert (entry["subject_deleted"], entry["subject_erased"]) == (True, True)


@pytest.mark.asyncio
async def test_an_entry_says_what_changed(audit_api) -> None:
    client, trail, _ = audit_api
    trail.rows = [_row(2, changes=[RecordedChange("slots", True, 4, 8, secret=False)]), _row(1)]

    entries = (await client.get("/admin/agent/audit-log", headers=ADMIN)).json()["entries"]

    slots = {"key": "slots", "has_previous": True, "previous": 4, "value": 8, "secret": False}
    assert [entry["changes"] for entry in entries] == [[slots], []]


@pytest.mark.asyncio
async def test_a_bad_filter_or_page_size_is_refused(audit_api) -> None:
    client, trail, _ = audit_api
    # A target needs both halves: a type alone is refused too.
    for query in (
        "category=nope",
        "actors=robots",
        "kind=nope",
        "limit=0",
        "limit=101",
        "before=0",
        "target_type=host",
        f"q={'x' * 201}",
        "since=yesterday",
        # An empty stretch of time is a mistake, not a request for nothing.
        "since=2026-12-02T00:00:00Z&until=2026-12-01T00:00:00Z",
        "since=2026-12-01T00:00:00Z&until=2026-12-01T00:00:00Z",
    ):
        response = await client.get(f"/admin/agent/audit-log?{query}", headers=ADMIN)
        assert response.status_code == 422, query
    assert trail.calls == []


@pytest.mark.asyncio
async def test_sensitive_access_has_its_own_filter(audit_api) -> None:
    client, trail, _ = audit_api
    trail.rows = [_row(2, "agent.database.query"), _row(1, "agent.database.pgadmin.open")]

    response = await client.get("/admin/agent/audit-log?category=sensitive_access", headers=ADMIN)

    assert response.status_code == 200
    assert set(trail.calls[0]["actions"]) == {
        "agent.database.backup.download",
        "agent.database.pgadmin.open",
        "agent.database.query",
    }
    entries = response.json()["entries"]
    assert [entry["kind"] for entry in entries] == ["access", "access"]


@pytest.mark.asyncio
async def test_without_a_database_the_route_says_so(audit_api) -> None:
    client, _, app = audit_api
    use_services(app, storage=None)
    response = await client.get("/admin/agent/audit-log", headers=ADMIN)
    assert response.status_code == 503


@pytest.mark.asyncio
async def test_text_action_and_time_filters_reach_the_trail(audit_api) -> None:
    client, trail, _ = audit_api

    await client.get(
        "/admin/agent/audit-log",
        params={
            "action": "agent.runner_host.drain",
            "actor": " juncheng ",
            "target": "rtx6000",
            "q": "lab member",
            "since": "2026-12-01T05:00:00Z",
            "until": "2026-12-02T05:00:00-05:00",
            "before": "40",
        },
        headers=ADMIN,
    )
    await client.get("/admin/agent/audit-log?q=%20&actor=&since=2026-12-01T00:00:00", headers=ADMIN)

    narrowed, blank = trail.calls
    assert narrowed["action"] == "agent.runner_host.drain"
    # Text is matched as typed, without the spaces around it.
    assert narrowed["actor"] == "juncheng"
    assert narrowed["target_text"] == "rtx6000"
    assert narrowed["text"] == "lab member"
    assert narrowed["since"] == datetime(2026, 12, 1, 5, 0, tzinfo=UTC)
    assert narrowed["until"] == datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    # The next page is the same filters with the cursor.
    assert narrowed["before_id"] == 40
    # A blank filter is no filter, and an instant without a zone is UTC.
    assert (blank["text"], blank["actor"], blank["action"]) == (None, None, None)
    assert blank["since"] == datetime(2026, 12, 1, tzinfo=UTC)
    assert blank["until"] is None


@pytest.mark.asyncio
async def test_a_running_operation_says_when_it_last_changed(audit_api) -> None:
    client, trail, _ = audit_api
    trail.rows = [
        _row(
            2,
            "agent.compute.server.add",
            outcome="requested",
            target_type="compute_operation",
            target_id="op-1",
            progress_at=datetime(2026, 10, 9, 13, 0, tzinfo=UTC),
        ),
        _row(1),
    ]

    entries = (await client.get("/admin/agent/audit-log", headers=ADMIN)).json()["entries"]

    assert entries[0]["progress_at"] == "2026-10-09T13:00:00Z"
    assert entries[1]["progress_at"] is None
