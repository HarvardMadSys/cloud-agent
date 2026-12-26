"""The mascot's weather needs a current owner, answers no-store, and echoes no place."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, use_session_secret
from tests.support.saved_settings import adopt_settings

from cloud_agent.accounts.agent_access import AgentAccess
from cloud_agent.accounts.config import LOCAL_SESSION_COOKIE
from cloud_agent.api import weather
from cloud_agent.api._cross_site import CrossSiteWriteGuard
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.application.weather import WEATHER_SETTING, WeatherReader
from cloud_agent.providers.weather import WeatherUnavailable
from cloud_agent.schemas.weather import Weather

PATH = "/v1/agent/weather"
_BODY = {"latitude": 42.3601, "longitude": -71.0589}


@pytest.fixture()
def read() -> AsyncMock:
    """The one call that would leave the process."""
    return AsyncMock(
        return_value=Weather(sky="rain", heavy=True, is_day=False, temperature_c=8.5, wind_kmh=31)
    )


@pytest.fixture()
def app(monkeypatch: pytest.MonkeyPatch, read: AsyncMock) -> FastAPI:
    use_session_secret(monkeypatch)
    application = FastAPI()
    application.include_router(weather.router)
    application.add_middleware(CrossSiteWriteGuard)
    directory = AsyncMock()
    directory.agent_access.side_effect = lambda owner: AgentAccess(
        allowed=owner != "revoked-1", permissions=["agent.use"] if owner != "revoked-1" else []
    )
    reader = WeatherReader(read)
    application.dependency_overrides[get_owner_directory] = lambda: directory
    application.dependency_overrides[get_storage] = lambda: SimpleNamespace(local_accounts=SESSIONS)
    application.dependency_overrides[weather.get_weather_reader] = lambda: reader
    return application


async def _post(
    app: FastAPI, body: Any = None, *, owner: str | None = "owner-1", **request: Any
) -> httpx.Response:
    headers = {"Authorization": f"Bearer {SESSIONS.sign_in(owner)}"} if owner else {}
    sent = request or {"json": _BODY if body is None else body}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as http:
        return await http.post(PATH, headers={**headers, **sent.pop("headers", {})}, **sent)


async def test_an_owner_gets_the_weather_of_the_rounded_place(app, read):
    response = await _post(app)

    assert response.status_code == 200
    assert response.json() == {
        "weather": {
            "sky": "rain",
            "heavy": True,
            "is_day": False,
            "temperature_c": 8.5,
            "wind_kmh": 31.0,
        }
    }
    assert response.headers["cache-control"] == "no-store"
    read.assert_awaited_once_with((42.4, -71.1))


async def test_an_outage_is_no_weather(app, read):
    read.side_effect = WeatherUnavailable("http_503")
    response = await _post(app)
    assert (response.status_code, response.json()) == (200, {"weather": None})


async def test_nothing_is_asked_while_an_administrator_has_it_off(app, read, monkeypatch):
    assert (await _post(app)).json()["weather"]
    adopt_settings(monkeypatch, {WEATHER_SETTING: False})

    # Nor is the answer in memory shown.
    response = await _post(app)
    assert (response.status_code, response.json()) == (200, {"weather": None})
    read.assert_awaited_once()


@pytest.mark.parametrize(("owner", "status"), [(None, 401), ("revoked-1", 403)])
async def test_no_session_and_no_agent_access_ask_nothing(app, read, owner, status):
    response = await _post(app, owner=owner)

    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    read.assert_not_awaited()


async def test_another_site_cannot_ask_with_the_owners_cookie(app, read):
    cookie = f"{LOCAL_SESSION_COOKIE}={SESSIONS.sign_in('owner-1')}"

    async def status(site: str) -> int:
        headers = {"Cookie": cookie, "Sec-Fetch-Site": site}
        return (await _post(app, owner=None, json=_BODY, headers=headers)).status_code

    assert await status("cross-site") == 403
    read.assert_not_awaited()
    assert await status("same-origin") == 200


@pytest.mark.parametrize(
    "content",
    [
        '{"latitude": 90.123, "longitude": 0}',
        '{"latitude": 0, "longitude": -180.123}',
        '{"latitude": NaN, "longitude": 0}',
        '{"latitude": 0, "longitude": Infinity}',
        '{"latitude": 1e999, "longitude": 0}',
        '{"latitude": "42.123", "longitude": 0}',
        '{"latitude": true, "longitude": 0}',
        '{"latitude": 42.123}',
        '{"latitude": 42.123, "longitude": 0, "city": "x"}',
    ],
)
async def test_a_bad_place_is_refused_without_repeating_it(app, read, content):
    response = await _post(app, content=content, headers={"Content-Type": "application/json"})

    assert response.status_code == 422
    assert response.headers["cache-control"] == "no-store"
    assert ".123" not in response.text
    read.assert_not_awaited()
