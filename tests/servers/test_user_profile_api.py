"""Profile APIs persist only their admitted owner's validated display data."""

from __future__ import annotations

import base64
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, DirectorySessions, use_session_secret
from tests.support.services import use_services
from tests.unit.test_user_profile import data_url, picture

from cloud_agent.accounts.directory import OwnerDirectoryError
from cloud_agent.api import user_profile
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.app import install_admin_no_store
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.profile.user_avatar import generate_user_avatar
from cloud_agent.profile.user_profile import (
    MAX_PROFILE_IMAGE_DATA_URL,
    MAX_PROFILE_REQUEST_BYTES,
    ProfileConflict,
)
from cloud_agent.schemas.user_profile import CompanionSpecies, ProfileView

PATH = "/v1/agent/profile"


@pytest.fixture
def app(monkeypatch):
    use_session_secret(monkeypatch)
    application = FastAPI()
    application.include_router(user_profile.router)
    install_admin_no_store(application)
    repository = AsyncMock()
    repository.get_user_profile.return_value = ProfileView()
    repository.save_user_profile.return_value = ProfileView(
        first_name="沐昕", last_name="田", revision=1
    )
    gateway = AsyncMock()
    gateway.agent_access.side_effect = lambda owner: AgentAccess(
        allowed=True, permissions=["agent.use"]
    )
    gateway.user_email.return_value = "owner@example.com"
    application.dependency_overrides[get_owner_directory] = lambda: gateway
    application.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=DirectorySessions(gateway), user_profile=repository
    )
    application.state.repository = repository
    use_services(application, owners=gateway)
    return application


def headers(owner="owner-1"):
    return {"Authorization": f"Bearer {SESSIONS.sign_in(owner)}"}


async def test_owner_is_taken_from_session_and_email_is_read_only(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        read = await client.get(PATH + "?user_id=another", headers=headers())
        saved = await client.patch(
            PATH,
            headers=headers(),
            json={"first_name": "  沐昕  ", "last_name": "田", "expected_revision": 0},
        )
    assert read.status_code == saved.status_code == 200
    assert read.json()["email"] == "owner@example.com"
    assert read.headers["Cache-Control"] == saved.headers["Cache-Control"] == "no-store"
    app.state.repository.get_user_profile.assert_awaited_once_with(user_id="owner-1")
    app.state.repository.save_user_profile.assert_awaited_once_with(
        user_id="owner-1",
        first_name="沐昕",
        last_name="田",
        expected_revision=0,
        replace_image=False,
        image_data_url=None,
    )
    assert all(
        call.args == ("owner-1",) for call in app.state.services.owners.user_email.await_args_list
    )


async def test_every_answer_carries_the_accounts_fixed_companion(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        read = await client.get(PATH, headers=headers())
        saved = await client.patch(
            PATH,
            headers=headers(),
            json={"first_name": "", "last_name": "", "expected_revision": 0},
        )
        other = await client.get(PATH, headers=headers("owner-2"))
    fixed = generate_user_avatar("owner-1").data_url
    assert read.json()["companion_data_url"] == saved.json()["companion_data_url"] == fixed
    assert other.json()["companion_data_url"] == generate_user_avatar("owner-2").data_url != fixed


async def test_image_is_sanitized_before_storage_and_null_removes_it(app):
    raw = data_url(picture())
    body = {"first_name": "", "last_name": "", "expected_revision": 0, "image_data_url": raw}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        upload = await client.patch(PATH, headers=headers(), json=body)
        stored = app.state.repository.save_user_profile.await_args.kwargs
        removed = await client.patch(PATH, headers=headers(), json={**body, "image_data_url": None})
    assert upload.status_code == removed.status_code == 200
    assert stored["replace_image"] is True
    assert stored["image_data_url"] != raw
    assert stored["image_data_url"].startswith("data:image/png;base64,")
    assert app.state.repository.save_user_profile.await_args.kwargs["image_data_url"] is None
    assert app.state.repository.save_user_profile.await_args.kwargs["replace_image"] is True


@pytest.mark.parametrize(
    "extra",
    [
        {"email": "private@example.com"},
        {"user_id": "another"},
        {"image_data_url": "data:image/png;base64,not-an-image"},
    ],
)
async def test_invalid_updates_do_not_echo_personal_data_or_write(app, extra):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        result = await client.patch(
            PATH,
            headers=headers(),
            json={"first_name": "private-name", "last_name": "", "expected_revision": 0, **extra},
        )
    assert result.status_code == 422
    assert "private" not in result.text
    app.state.repository.save_user_profile.assert_not_awaited()


async def test_a_refused_picture_is_typed_apart_from_a_refused_name(app):
    """Both are 422s, and only the picture's own refusal names it."""
    body = {"first_name": "Alice", "last_name": "", "expected_revision": 0}
    unusable = "data:image/png;base64," + base64.b64encode(b"not an image").decode()
    oversized = "data:image/png;base64," + "A" * MAX_PROFILE_IMAGE_DATA_URL
    tabbed = {**body, "first_name": "Ali\tcia"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        sanitized = await client.patch(
            PATH, headers=headers(), json={**body, "image_data_url": unusable}
        )
        bounded = await client.patch(
            PATH, headers=headers(), json={**body, "image_data_url": oversized}
        )
        name = await client.patch(
            PATH, headers=headers(), json={**tabbed, "image_data_url": data_url(picture())}
        )
        removed = await client.patch(
            PATH, headers=headers(), json={**tabbed, "image_data_url": None}
        )
        both = await client.patch(
            PATH, headers=headers(), json={**tabbed, "image_data_url": oversized}
        )
    answers = [sanitized, bounded, name, removed, both]
    assert [answer.status_code for answer in answers] == [422] * 5
    assert all(answer.headers["Cache-Control"] == "no-store" for answer in answers)
    for refused in (sanitized, bounded):
        assert refused.json()["detail"]["error"]["type"] == "invalid_profile_image"
        assert "A" * 100 not in refused.text
    for refused in (name, removed, both):
        assert refused.json() == {"detail": "Check the profile fields and image size."}
    app.state.repository.save_user_profile.assert_not_awaited()


async def test_chunked_upload_cannot_bypass_body_limit(app):
    async def chunks():
        for _ in range(5):
            yield b"x" * (MAX_PROFILE_REQUEST_BYTES // 4)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        result = await client.patch(PATH, headers=headers(), content=chunks())
    assert result.status_code == 413
    app.state.repository.save_user_profile.assert_not_awaited()


async def test_revision_conflicts_and_gateway_failures_do_not_report_success(app):
    body = {"first_name": "A", "last_name": "B", "expected_revision": 2}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        app.state.repository.save_user_profile.side_effect = ProfileConflict()
        conflict = await client.patch(PATH, headers=headers(), json=body)
        app.state.repository.save_user_profile.reset_mock()
        app.state.services.owners.user_email.side_effect = OwnerDirectoryError("unavailable")
        unavailable = await client.patch(PATH, headers=headers(), json=body)
    assert conflict.status_code == 409
    assert unavailable.status_code == 503
    app.state.repository.save_user_profile.assert_not_awaited()


async def test_unauthenticated_and_revoked_users_cannot_read_or_write(app):
    body = {"first_name": "", "last_name": "", "expected_revision": 0}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        assert (await client.get(PATH)).status_code == 401
        app.state.services.owners.agent_access.side_effect = lambda owner: AgentAccess(
            allowed=False, permissions=[]
        )
        assert (await client.get(PATH, headers=headers())).status_code == 403
        assert (await client.patch(PATH, headers=headers(), json=body)).status_code == 403
    app.state.repository.get_user_profile.assert_not_awaited()
    app.state.repository.save_user_profile.assert_not_awaited()


async def test_every_companion_is_offered_as_it_would_look_on_this_account(app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        offered = await client.get(PATH + "/companions", headers=headers())
        anonymous = await client.get(PATH + "/companions")
    assert anonymous.status_code == 401
    assert offered.headers["Cache-Control"] == "no-store"
    assert offered.json()["companions"] == [
        {
            "companion": species,
            "data_url": generate_user_avatar("owner-1", companion=species).data_url,
        }
        for species in get_args(CompanionSpecies)
    ]


async def test_a_choice_is_saved_for_its_owner_and_answers_with_the_companion(app):
    repository = app.state.repository
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        before = await client.get(PATH, headers=headers())
        chosen = await client.put(
            PATH + "/companion", headers=headers(), json={"companion": "eevee"}
        )
        repository.get_user_profile.return_value = ProfileView(companion="eevee")
        after = await client.get(PATH, headers=headers())
    assert before.json()["companion_chosen"] is False
    repository.choose_companion.assert_awaited_once_with("owner-1", "eevee")
    # Picking needs neither the account directory nor the profile's revision.
    repository.save_user_profile.assert_not_awaited()
    assert chosen.json() == {
        "companion": "eevee",
        "companion_chosen": True,
        "companion_data_url": generate_user_avatar("owner-1", companion="eevee").data_url,
    }
    assert after.json().items() >= chosen.json().items()


@pytest.mark.parametrize(
    "body", [{"companion": "missingno"}, {}, {"companion": "eevee", "user_id": "another"}]
)
async def test_an_unknown_companion_is_refused_and_not_saved(app, body):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as client:
        refused = await client.put(PATH + "/companion", headers=headers(), json=body)
        anonymous = await client.put(PATH + "/companion", json={"companion": "eevee"})
    assert refused.status_code == 422 and anonymous.status_code == 401
    app.state.repository.choose_companion.assert_not_awaited()
