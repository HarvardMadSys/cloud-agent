"""The weather near the reader, for the mascot.

The place is an estimate from the reader's address, made by the proxy in front of this deployment.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Depends, Request

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import SensitiveRoute
from cloud_agent.application.weather import WeatherReader, rounded_place, weather_enabled
from cloud_agent.schemas.weather import WeatherResponse

if TYPE_CHECKING:
    from cloud_agent.providers.weather import Place

router = APIRouter(prefix="/v1/agent", tags=["weather"], route_class=SensitiveRoute)

#: Cloudflare's names, each with the largest number of degrees it can hold.
_LATITUDE = ("cf-iplatitude", 90)
_LONGITUDE = ("cf-iplongitude", 180)

_READER = WeatherReader()


def get_weather_reader() -> WeatherReader:
    """Dependency: this process's one reader, whose limits hold for all accounts together."""
    return _READER


def _degrees(request: Request, name: str, limit: int) -> float | None:
    values = request.headers.getlist(name)
    if len(values) != 1:
        return None
    try:
        degrees = float(values[0])
    except ValueError:
        return None
    # Not a number is not within the limit either.
    return degrees if -limit <= degrees <= limit else None


def estimated_place(request: Request) -> Place | None:
    """Where the proxy in front takes the reader's address to be, rounded; None if it says nothing.

    Any peer is believed. A reader who could write these headers themself would get the weather
    of elsewhere, and might tell that someone had just asked there, so the proxy replaces them.
    """
    latitude, longitude = _degrees(request, *_LATITUDE), _degrees(request, *_LONGITUDE)
    if latitude is None or longitude is None:
        return None
    return rounded_place(latitude, longitude)


@router.get("/weather", response_model=WeatherResponse)
async def read_weather(
    request: Request,
    user: dict[str, Any] = Depends(require_agent_owner),
    reader: WeatherReader = Depends(get_weather_reader),
) -> WeatherResponse:
    """The current weather near the reader, or null; an outage is not an error."""
    place = estimated_place(request) if weather_enabled() else None
    if place is None:
        return WeatherResponse(weather=None)
    return WeatherResponse(weather=await reader.weather(place, user_id=user["user_id"]))
