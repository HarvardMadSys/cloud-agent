"""The mascot's weather needs a current owner and an estimated place, and answers no-store."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, DirectorySessions, use_session_secret
from tests.support.saved_settings import adopt_settings

from cloud_agent.api import weather
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.application.weather import WEATHER_SETTING, WeatherReader
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.providers.weather import WeatherUnavailable
from cloud_agent.schemas.weather import Weather

PATH = "/v1/agent/weather"
#: What Cloudflare adds to a request.
BOSTON = {"cf-iplatitude": "42.36010", "cf-iplongitude": "-71.05890"}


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
    directory = AsyncMock()
    directory.agent_access.side_effect = lambda owner: AgentAccess(
        allowed=owner != "revoked-1", permissions=["agent.use"] if owner != "revoked-1" else []
    )
    reader = WeatherReader(read)
    application.dependency_overrides[get_owner_directory] = lambda: directory
    application.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=DirectorySessions(directory)
    )
    application.dependency_overrides[weather.get_weather_reader] = lambda: reader
    return application


async def _get(
    app: FastAPI, headers: Any = None, *, owner: str | None = "owner-1"
) -> httpx.Response:
    session = {"Authorization": f"Bearer {SESSIONS.sign_in(owner)}"} if owner else {}
    sent = httpx.Headers(BOSTON if headers is None else headers)
    sent.update(session)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as http:
        return await http.get(PATH, headers=sent)


async def test_an_owner_gets_the_weather_of_the_rounded_place(app, read):
    response = await _get(app)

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
    response = await _get(app)
    assert (response.status_code, response.json()) == (200, {"weather": None})


async def test_nothing_is_asked_while_an_administrator_has_it_off(app, read, monkeypatch):
    assert (await _get(app)).json()["weather"]
    adopt_settings(monkeypatch, {WEATHER_SETTING: False})

    # Nor is the answer in memory shown.
    response = await _get(app)
    assert (response.status_code, response.json()) == (200, {"weather": None})
    read.assert_awaited_once()


@pytest.mark.parametrize(("owner", "status"), [(None, 401), ("revoked-1", 403)])
async def test_no_session_and_no_agent_access_ask_nothing(app, read, owner, status):
    response = await _get(app, owner=owner)

    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    read.assert_not_awaited()


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"cf-iplatitude": "42.4"},
        {"cf-iplongitude": "-71.1"},
        {"cf-iplatitude": "", "cf-iplongitude": ""},
        {"cf-iplatitude": "90.1", "cf-iplongitude": "0"},
        {"cf-iplatitude": "0", "cf-iplongitude": "-180.1"},
        {"cf-iplatitude": "nan", "cf-iplongitude": "0"},
        {"cf-iplatitude": "0", "cf-iplongitude": "inf"},
        {"cf-iplatitude": "north", "cf-iplongitude": "0"},
        [("cf-iplatitude", "1"), ("cf-iplatitude", "2"), ("cf-iplongitude", "0")],
    ],
)
async def test_without_one_estimated_place_there_is_no_weather(app, read, headers):
    response = await _get(app, headers)

    assert (response.status_code, response.json()) == (200, {"weather": None})
    read.assert_not_awaited()
