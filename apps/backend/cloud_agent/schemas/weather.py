"""The place a reader asks the weather for, and what the mascot shows of it."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Sky = Literal["clear", "partly_cloudy", "cloudy", "fog", "drizzle", "rain", "snow", "thunder"]


class WeatherRequest(BaseModel):
    """Where the reader is; the server rounds it before it uses it."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    latitude: float = Field(ge=-90, le=90, description="Degrees north. Rounded to 0.1.")
    longitude: float = Field(ge=-180, le=180, description="Degrees east. Rounded to 0.1.")


class Weather(BaseModel):
    """The current weather at one rounded place."""

    model_config = ConfigDict(frozen=True)

    sky: Sky
    heavy: bool = Field(description="Whether the rain, snow or thunderstorm is a heavy one.")
    is_day: bool
    temperature_c: float
    wind_kmh: float


class WeatherResponse(BaseModel):
    """The weather, or null when there is none to show."""

    weather: Weather | None = Field(
        description=(
            "Null while the deployment has weather turned off, when the weather service gave "
            "no usable answer, and when a limit on asking it was reached."
        )
    )
