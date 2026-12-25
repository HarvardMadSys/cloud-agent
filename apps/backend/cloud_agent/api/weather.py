"""The weather where the reader is, for the mascot.

A POST whose body holds the place, so that no access log records it.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._sensitive_routes import SensitiveRoute
from cloud_agent.application.weather import WeatherReader, rounded_place, weather_enabled
from cloud_agent.schemas.weather import WeatherRequest, WeatherResponse

router = APIRouter(prefix="/v1/agent", tags=["weather"], route_class=SensitiveRoute)

_READER = WeatherReader()


def get_weather_reader() -> WeatherReader:
    """Dependency: this process's one reader, so that readers share its answers and limits."""
    return _READER


@router.post("/weather", response_model=WeatherResponse)
async def read_weather(
    body: WeatherRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    reader: WeatherReader = Depends(get_weather_reader),
) -> WeatherResponse:
    """The current weather near a place, or null; an outage is not an error."""
    if not weather_enabled():
        return WeatherResponse(weather=None)
    place = rounded_place(body.latitude, body.longitude)
    return WeatherResponse(weather=await reader.weather(place, user_id=user["user_id"]))
