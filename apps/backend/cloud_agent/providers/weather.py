"""The current weather at a rounded place, from Open-Meteo.

The request holds the place and nothing about the reader or the deployment. No failure here
names the place or the URL that contains it.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from cloud_agent.outbound.clients import AddressPolicy, outbound_client
from cloud_agent.outbound.tls import shared_tls_context
from cloud_agent.schemas.weather import Weather

if TYPE_CHECKING:
    from cloud_agent.schemas.weather import Sky

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
REQUEST_TIMEOUT_S = 4.0
#: An answer is about 500 bytes.
MAX_RESPONSE_BYTES = 16 * 1024

#: Latitude and longitude, each in degrees rounded to one decimal.
Place = tuple[float, float]

#: The WMO weather codes Open-Meteo documents.
_SKY_CODES: Final[dict[Sky, tuple[int, ...]]] = {
    "clear": (0, 1),
    "partly_cloudy": (2,),
    "cloudy": (3,),
    "fog": (45, 48),
    "drizzle": (51, 53, 55, 56, 57),
    "rain": (61, 63, 65, 66, 67, 80, 81, 82),
    "snow": (71, 73, 75, 77, 85, 86),
    "thunder": (95, 96, 97, 99),
}
_SKY_BY_CODE = {code: sky for sky, codes in _SKY_CODES.items() for code in codes}
_HEAVY_CODES = frozenset({55, 57, 65, 67, 75, 82, 86, 97, 99})


class WeatherUnavailable(Exception):
    """Open-Meteo gave no usable answer; ``category`` says why, without the place."""

    def __init__(self, category: str) -> None:
        super().__init__(category)
        self.category = category


class _Current(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)

    temperature_2m: float = Field(ge=-100, le=70)
    weather_code: int
    is_day: Literal[0, 1]
    wind_speed_10m: float = Field(ge=0, le=500)


class _Forecast(BaseModel):
    current: _Current


def _parsed(body: bytes) -> Weather:
    try:
        current = _Forecast.model_validate_json(body).current
    except ValidationError:
        raise WeatherUnavailable("invalid_answer") from None
    sky = _SKY_BY_CODE.get(current.weather_code)
    if sky is None:
        raise WeatherUnavailable("unknown_weather_code")
    return Weather(
        sky=sky,
        heavy=current.weather_code in _HEAVY_CODES,
        is_day=current.is_day == 1,
        temperature_c=current.temperature_2m,
        wind_kmh=current.wind_speed_10m,
    )


async def _read(client: httpx.AsyncClient, place: Place) -> bytes:
    latitude, longitude = place
    async with client.stream(
        "GET",
        OPEN_METEO_URL,
        params={
            "latitude": f"{latitude:.1f}",
            "longitude": f"{longitude:.1f}",
            "current": "temperature_2m,weather_code,is_day,wind_speed_10m",
        },
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
        timeout=REQUEST_TIMEOUT_S,
        follow_redirects=False,
    ) as response:
        if response.status_code != 200:
            raise WeatherUnavailable(f"http_{response.status_code}")
        # Reading a compressed body expands it before its size can be checked.
        if response.headers.get("Content-Encoding", "identity").strip().lower() != "identity":
            raise WeatherUnavailable("compressed_answer")
        body = bytearray()
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > MAX_RESPONSE_BYTES:
                raise WeatherUnavailable("answer_too_large")
        return bytes(body)


async def current_weather(place: Place, *, client: httpx.AsyncClient | None = None) -> Weather:
    """Ask Open-Meteo once, or raise :class:`WeatherUnavailable`."""
    try:
        async with asyncio.timeout(REQUEST_TIMEOUT_S):
            if client is not None:
                return _parsed(await _read(client, place))
            async with outbound_client(
                AddressPolicy.CODE_NAMED, verify=shared_tls_context()
            ) as owned:
                return _parsed(await _read(owned, place))
    except (TimeoutError, httpx.TimeoutException):
        raise WeatherUnavailable("timeout") from None
    except httpx.HTTPError:
        # Its text and its request can hold the URL.
        raise WeatherUnavailable("network_error") from None
