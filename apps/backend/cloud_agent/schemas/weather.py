"""What the mascot shows of the weather."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Sky = Literal["clear", "partly_cloudy", "cloudy", "fog", "drizzle", "rain", "snow", "thunder"]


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
            "Null while the deployment has weather turned off, when the proxy in front estimates "
            "no place, when the weather service gave no usable answer, and when a limit on "
            "asking it was reached."
        )
    )
