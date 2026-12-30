"""Team routes: session identity, stable refusals, one-time tokens and Gateway checks."""

from __future__ import annotations

import hashlib
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, DirectorySessions, account_record, use_session_secret
from tests.support.services import use_services
from tests.support.storage import capability_mock, partial_storage

from cloud_agent.accounts.directory import LocalOwnerDirectory, OwnerDirectoryError
from cloud_agent.api import teams
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.domain.teams import (
    ApplicantRecord,
    InvitationRecord,
    MemberRecord,
    OwnJoinRequestRecord,
    TeamConflict,
    TeamForbidden,
    TeamNotFound,
    TeamRecord,
)
from cloud_agent.profile.user_avatar import generate_user_avatar

NOW = datetime(2026, 10, 15, tzinfo=UTC)
TOKEN = "A" * 43
TEAM = TeamRecord(
    id="ateam_1",
    name="Platform",
    owner_user_id="alice",
    revision=3,
    member_count=2,
    created_at=NOW,
    role="owner",
)
INVITATION = InvitationRecord(
    id="atinv_1",
    created_by_user_id="alice",
    status="open",
    expires_at=NOW,
    created_at=NOW,
    claimed_by_user_id=None,
    request_state=None,
)
APPLICANT = ApplicantRecord(
    id="atjr_1",
    user_id="bob",
    first_name="",
    last_name="",
    state="pending",
    created_at=NOW,
    expires_at=NOW,
)
OWN_REQUEST = OwnJoinRequestRecord(
    id="atjr_1",
    team_id="ateam_1",
    team_name="Platform",
    inviter_user_id="alice",
    inviter_first_name="Alice",
    inviter_last_name="Liddell",
    state="pending",
    created_at=NOW,
    expires_at=NOW,
)


@pytest.fixture
def app(monkeypatch):
    use_session_secret(monkeypatch)
    application = FastAPI()
    application.include_router(teams.router)
    repository = capability_mock("teams")
    repository.get_team.return_value = TEAM
    gateway = AsyncMock()
    admitted = {"alice", "bob", "carol"}
    gateway.agent_access.side_effect = lambda user_id: AgentAccess(
        allowed=user_id in admitted, permissions=["agent.use"] if user_id in admitted else []
    )
    gateway.accounts.side_effect = lambda user_ids: {
        user_id: account_record(user_id, email=f"{user_id}@example.com") for user_id in user_ids
    }
    application.dependency_overrides[get_owner_directory] = lambda: gateway
    profiles = capability_mock("user_profile")
    profiles.companions.return_value = {}
    sessions = DirectorySessions(gateway)
    store = partial_storage(local_accounts=sessions, teams=repository, user_profile=profiles)
    application.state.sessions = sessions
    application.state.profiles = profiles
    application.dependency_overrides[get_storage] = lambda: store
    application.state.repository = repository
    use_services(application, owners=gateway)
    application.state.admitted = admitted
    return application


def headers(user="alice"):
    return {"Authorization": f"Bearer {SESSIONS.sign_in(user)}"}


async def call(app, method, path, user="alice", **kwargs):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        return await client.request(method, path, headers=headers(user) if user else {}, **kwargs)


async def test_every_route_needs_a_session(app):
    response = await call(app, "GET", "/v1/agent/teams", user=None)
    assert response.status_code == 401
    assert response.headers["Cache-Control"] == "no-store"
    app.state.repository.list_teams.assert_not_called()


async def test_the_actor_comes_from_the_session_not_the_request(app):
    app.state.repository.create_team.return_value = TEAM
    response = await call(
        app,
        "POST",
        "/v1/agent/teams?user_id=mallory",
        json={"name": "  Platform  ", "request_key": "create-1"},
    )
    assert response.status_code == 201
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["role"] == "owner"
    app.state.repository.create_team.assert_awaited_once_with(
        "alice", name="Platform", request_key="create-1"
    )


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (TeamNotFound("No such team."), 404, "not_found"),
        (TeamConflict("Changed.", code="revision_conflict"), 409, "revision_conflict"),
    ],
)
async def test_refusals_have_stable_types_and_are_never_cached(app, error, status, code):
    app.state.repository.get_team.side_effect = error
    response = await call(app, "GET", "/v1/agent/teams/ateam_1")
    assert response.status_code == status
    assert response.json() == {"error": {"type": code, "message": error.message}}
    assert response.headers["Cache-Control"] == "no-store"


async def test_malformed_requests_do_not_echo_their_input(app):
    secret = "x" * 42 + "!"
    response = await call(app, "POST", "/v1/agent/team-invitations/claim", json={"token": secret})
    assert response.status_code == 422
    assert secret not in response.text
    assert response.json()["error"]["type"] == "invalid_request"
    for body in (
        {"name": "", "request_key": "k"},
        {"name": "a‮b", "request_key": "k"},
        {"name": "x" * 81, "request_key": "k"},
        {"name": "ok", "request_key": "k", "owner_user_id": "mallory"},
    ):
        assert (await call(app, "POST", "/v1/agent/teams", json=body)).status_code == 422
    revision = {"name": "ok", "expected_revision": True}
    assert (await call(app, "PATCH", "/v1/agent/teams/t", json=revision)).status_code == 422
    app.state.repository.create_team.assert_not_called()


async def test_an_invitation_token_is_returned_once_and_only_its_hash_is_stored(app):
    app.state.repository.create_invitation.return_value = (INVITATION, True)
    created = await call(
        app, "POST", "/v1/agent/teams/ateam_1/invitations", json={"request_key": "inv-1"}
    )
    assert created.status_code == 201
    token = created.json()["token"]
    assert len(token) == 43
    kwargs = app.state.repository.create_invitation.await_args.kwargs
    assert kwargs["token_hash"] == hashlib.sha256(token.encode()).digest()
    assert kwargs["request_key"] == "inv-1"

    app.state.repository.create_invitation.return_value = (INVITATION, False)
    replay = await call(
        app, "POST", "/v1/agent/teams/ateam_1/invitations", json={"request_key": "inv-1"}
    )
    assert replay.json()["token"] is None
    assert replay.json()["invitation"]["id"] == "atinv_1"


_JOINED_NAMES = [
    "\U0001f469\u200d\U0001f4bb Dev",
    "\u2764\ufe0f\u200d\U0001f525",
    "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645",
]


@pytest.mark.parametrize("name", _JOINED_NAMES)
async def test_a_name_may_join_visible_characters(app, name):
    app.state.repository.create_team.return_value = TEAM
    app.state.repository.rename_team.return_value = TEAM
    created = await call(app, "POST", "/v1/agent/teams", json={"name": name, "request_key": "k"})
    renamed = await call(
        app, "PATCH", "/v1/agent/teams/ateam_1", json={"name": name, "expected_revision": 1}
    )
    assert (created.status_code, renamed.status_code) == (201, 200)
    for write in (app.state.repository.create_team, app.state.repository.rename_team):
        assert write.await_args.kwargs["name"] == name


@pytest.mark.parametrize(
    "name",
    [
        "a\u202eb",
        "a\u200bb",
        "a\x07b",
        "\u200d",
        "\u200dDev",
        "Dev\u200c",
        "a \u200db",
        "a\u200d\u3000b",
        "a\u200d\u200cb",
        "a\u200d\u202eb",
    ],
)
async def test_a_name_with_an_invisible_character_is_refused_for_that_reason(app, name):
    created = await call(app, "POST", "/v1/agent/teams", json={"name": name, "request_key": "k"})
    renamed = await call(
        app, "PATCH", "/v1/agent/teams/ateam_1", json={"name": name, "expected_revision": 1}
    )
    for response in (created, renamed):
        assert response.status_code == 422
        assert response.json()["error"]["type"] == "invalid_name_characters"
        assert name not in response.text
    app.state.repository.create_team.assert_not_called()
    app.state.repository.rename_team.assert_not_called()


async def test_claiming_sends_the_hash_and_shows_only_team_name_and_inviter(app):
    app.state.repository.claim_invitation.return_value = OWN_REQUEST
    response = await call(
        app, "POST", "/v1/agent/team-invitations/claim", user="bob", json={"token": TOKEN}
    )
    assert response.status_code == 200
    app.state.repository.claim_invitation.assert_awaited_once_with(
        "bob", token_hash=hashlib.sha256(TOKEN.encode()).digest()
    )
    body = response.json()
    assert body["team_name"] == "Platform"
    assert body["inviter_display_name"] == "Alice Liddell"
    assert "owner_user_id" not in body and "email" not in body
    # The inviter had a name, so the Gateway was not asked for an email.
    app.state.services.owners.accounts.assert_awaited_once_with({})


async def test_approval_requires_the_applicants_current_admission(app):
    repository = app.state.repository
    repository.get_join_request.return_value = APPLICANT
    app.state.admitted.discard("bob")
    refused = await call(
        app,
        "POST",
        "/v1/agent/teams/ateam_1/join-requests/atjr_1/decision",
        json={"approve": True},
    )
    assert refused.status_code == 409
    assert refused.json()["error"]["type"] == "applicant_not_admitted"
    repository.decide_join_request.assert_not_called()

    app.state.services.owners.agent_access.side_effect = OwnerDirectoryError("down")
    unavailable = await call(
        app,
        "POST",
        "/v1/agent/teams/ateam_1/join-requests/atjr_1/decision",
        json={"approve": True},
    )
    assert unavailable.status_code == 503
    repository.decide_join_request.assert_not_called()


@pytest.mark.parametrize(
    ("path", "body", "decides"),
    [
        ("join-requests/atjr_1/decision", {"approve": True}, "decide_join_request"),
        (
            "transfer-ownership",
            {"user_id": "bob", "expected_revision": 3},
            "transfer_ownership",
        ),
    ],
)
async def test_nobody_is_admitted_whose_account_cannot_be_read(app, path, body, decides):
    repository = app.state.repository
    repository.get_join_request.return_value = APPLICANT
    repository.list_members.return_value = [
        MemberRecord(user_id="bob", first_name="", last_name="", joined_at=NOW, role="member")
    ]
    # The owner who asks is read, so the request passes the route's own check.
    owners = app.state.services.owners
    owners.agent_access.side_effect = [
        AgentAccess(allowed=True, permissions=["agent.use"]),
        OwnerDirectoryError("down"),
    ]

    response = await call(app, "POST", f"/v1/agent/teams/ateam_1/{path}", json=body)

    assert [c.args for c in owners.agent_access.await_args_list] == [("alice",), ("bob",)]
    assert response.status_code == 503
    assert response.json()["error"]["type"] == "unavailable"
    getattr(repository, decides).assert_not_called()


async def test_declining_asks_the_gateway_nothing_about_the_applicant(app):
    repository = app.state.repository
    repository.decide_join_request.return_value = ApplicantRecord(
        **{**APPLICANT.__dict__, "state": "declined"}
    )
    response = await call(
        app,
        "POST",
        "/v1/agent/teams/ateam_1/join-requests/atjr_1/decision",
        json={"approve": False},
    )
    assert response.status_code == 200
    assert response.json()["state"] == "declined"
    assert response.json()["display_name"] == "bob@example.com"
    assert [c.args for c in app.state.services.owners.agent_access.await_args_list] == [("alice",)]
    repository.get_join_request.assert_not_called()


async def test_transfer_asks_the_gateway_only_about_an_actual_member(app):
    repository = app.state.repository
    repository.list_members.return_value = [
        MemberRecord(user_id="alice", first_name="", last_name="", joined_at=NOW, role="owner"),
        MemberRecord(user_id="bob", first_name="", last_name="", joined_at=NOW, role="member"),
    ]
    outsider = await call(
        app,
        "POST",
        "/v1/agent/teams/ateam_1/transfer-ownership",
        json={"user_id": "carol", "expected_revision": 3},
    )
    assert outsider.status_code == 404
    assert [c.args for c in app.state.services.owners.agent_access.await_args_list] == [("alice",)]

    repository.transfer_ownership.return_value = TeamRecord(
        **{**TEAM.__dict__, "owner_user_id": "bob", "role": "member", "revision": 4}
    )
    moved = await call(
        app,
        "POST",
        "/v1/agent/teams/ateam_1/transfer-ownership",
        json={"user_id": "bob", "expected_revision": 3},
    )
    assert moved.status_code == 200 and moved.json()["owner_user_id"] == "bob"
    repository.transfer_ownership.assert_awaited_once_with(
        "alice", "ateam_1", user_id="bob", expected_revision=3
    )


def _directory(app, *records):
    """Read the people of a page from ``records``, as the store would."""
    known = {record.id: record for record in records}
    accounts = AsyncMock()
    accounts.get_account.side_effect = known.get
    accounts.get_accounts.side_effect = lambda ids: [known[i] for i in ids if i in known]
    directory = LocalOwnerDirectory(accounts)
    app.dependency_overrides[get_owner_directory] = lambda: directory
    app.state.sessions.directory = directory
    return accounts


async def test_roster_shows_names_and_survives_an_account_that_cannot_be_read(app):
    app.state.repository.list_members.return_value = [
        MemberRecord(
            user_id="alice", first_name="Alice", last_name="", joined_at=NOW, role="owner"
        ),
        MemberRecord(user_id="bob", first_name="", last_name="", joined_at=NOW, role="member"),
    ]
    accounts = _directory(app, account_record("alice"))
    response = await call(app, "GET", "/v1/agent/teams/ateam_1/members")
    assert response.status_code == 200
    alice, bob = response.json()["members"]
    assert (alice["display_name"], alice["email"], alice["you"]) == (
        "Alice",
        "alice@example.org",
        True,
    )
    assert (bob["display_name"], bob["email"], bob["you"]) == ("", None, False)
    assert bob["avatar_data_url"] == generate_user_avatar("bob").data_url

    app.state.profiles.companions.return_value = {"bob": "eevee"}
    response = await call(app, "GET", "/v1/agent/teams/ateam_1/members")
    again, chosen = response.json()["members"]
    assert again["avatar_data_url"] == alice["avatar_data_url"]
    assert chosen["avatar_data_url"] == generate_user_avatar("bob", companion="eevee").data_url

    accounts.get_accounts.side_effect = ConnectionError
    response = await call(app, "GET", "/v1/agent/teams/ateam_1/members")
    assert response.status_code == 200
    assert [member["email"] for member in response.json()["members"]] == [None, None]


async def test_roster_reads_its_accounts_at_once_and_names_those_without_an_email(app):
    # Named by the name it chose or signs in with, never by its phone number:
    # teammates see the roster.
    people = ["chosen", "login", "phone-only", "alice"]
    app.state.repository.list_members.return_value = [
        MemberRecord(user_id=user_id, first_name="", last_name="", joined_at=NOW, role="member")
        for user_id in people
    ]
    without_email = {"email": None, "phone": "+15550100"}
    accounts = _directory(
        app,
        replace(account_record("chosen"), user_name="Ops", login_name="ops", **without_email),
        replace(account_record("login"), login_name="ops-login", **without_email),
        replace(account_record("phone-only"), **without_email),
        account_record("alice"),
    )
    response = await call(app, "GET", "/v1/agent/teams/ateam_1/members")
    assert response.status_code == 200
    assert [(m["display_name"], m["email"]) for m in response.json()["members"]] == [
        ("Ops", ""),
        ("ops-login", ""),
        ("", ""),
        ("alice@example.org", "alice@example.org"),
    ]
    accounts.get_accounts.assert_awaited_once_with(people)
    # Only the caller's own admission is a read of one account.
    accounts.get_account.assert_awaited_once_with("alice")


@pytest.mark.parametrize("action", ["team_renamed"])
async def test_audit_pages_with_a_cursor(app, action):
    from cloud_agent.domain.teams import AuditRecord

    events = [
        AuditRecord(
            id=n,
            actor_user_id="alice",
            action=action,
            target_user_id=None,
            target_id=None,
            created_at=NOW,
        )
        for n in (9, 8, 7)
    ]
    app.state.repository.list_audit_events.return_value = events
    response = await call(app, "GET", "/v1/agent/teams/ateam_1/audit-events?limit=2")
    assert response.status_code == 200
    assert [e["id"] for e in response.json()["events"]] == [9, 8]
    assert all(e["action"] == action for e in response.json()["events"])
    assert response.json()["next_before"] == 8
    app.state.repository.list_audit_events.assert_awaited_once_with(
        "alice", "ateam_1", before=None, limit=3
    )


async def test_delete_takes_the_read_revision(app):
    response = await call(app, "DELETE", "/v1/agent/teams/ateam_1?expected_revision=3")
    assert response.status_code == 204
    app.state.repository.delete_team.assert_awaited_once_with(
        "alice", "ateam_1", expected_revision=3
    )
    assert (await call(app, "DELETE", "/v1/agent/teams/ateam_1")).status_code == 422


async def test_role_change_uses_session_actor_and_requires_revision(app):
    app.state.repository.set_member_role.return_value = TEAM
    path = "/v1/agent/teams/ateam_1/members/bob/role"
    response = await call(app, "PATCH", path, json={"role": "admin", "expected_revision": 3})
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    app.state.repository.set_member_role.assert_awaited_once_with(
        "alice", "ateam_1", "bob", role="admin", expected_revision=3
    )
    for body in (
        {"role": "owner", "expected_revision": 3},
        {"role": "admin"},
        {"role": "admin", "expected_revision": True},
    ):
        assert (await call(app, "PATCH", path, json=body)).status_code == 422
    app.state.repository.set_member_role.side_effect = TeamForbidden("Owner only")
    denied = await call(app, "PATCH", path, json={"role": "member", "expected_revision": 3})
    assert denied.status_code == 403
    assert denied.json()["error"]["type"] == "forbidden"


async def test_admin_cannot_use_transfer_to_probe_a_members_gateway_access(app):
    app.state.repository.get_team.return_value = TeamRecord(**{**TEAM.__dict__, "role": "admin"})
    response = await call(
        app,
        "POST",
        "/v1/agent/teams/ateam_1/transfer-ownership",
        user="bob",
        json={"user_id": "carol", "expected_revision": 3},
    )
    assert response.status_code == 403
    app.state.repository.list_members.assert_not_called()
    app.state.repository.transfer_ownership.assert_not_called()
    # Only the caller's own access was read: nothing about carol.
    assert [c.args for c in app.state.services.owners.agent_access.await_args_list] == [("bob",)]
