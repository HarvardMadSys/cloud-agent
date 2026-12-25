"""The weather the mascot shows a reader who turned that on, asked for as rarely as possible.

Open-Meteo's free service allows 600 calls a minute, 5,000 an hour and 10,000 a day from one
address, for non-commercial use. So an answer is kept for a while and shared by every reader at
the same rounded place, and calls are counted. Answers are held by place and counts by account,
in this process's memory alone, and nothing links the two.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent.logging_utils import get_logger
from cloud_agent.providers.weather import WeatherUnavailable, current_weather
from cloud_agent.settings import boolean_setting

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.providers.weather import Place
    from cloud_agent.schemas.weather import Weather

logger = get_logger(__name__)

WEATHER_SETTING = "weather_enabled"

ANSWER_SECONDS = 15 * 60.0
FAILURE_SECONDS = 60.0
MAX_PLACES = 2048

CALLS_PER_MINUTE = 60
CALLS_PER_DAY = 5000
CALLS_PER_ACCOUNT_HOUR = 20


def weather_enabled() -> bool:
    """Whether this deployment offers its readers the weather."""
    return boolean_setting(WEATHER_SETTING)


def rounded_place(latitude: float, longitude: float) -> Place:
    """The place to one decimal, about 11 km; adding zero turns ``-0.0`` into ``0.0``."""
    return round(latitude, 1) + 0.0, round(longitude, 1) + 0.0


class _Window:
    """How many calls each key made in the current fixed window."""

    def __init__(self, limit: int, seconds: float) -> None:
        self._limit = limit
        self._seconds = seconds
        self._ends = -math.inf
        self._calls: Counter[str] = Counter()

    def full(self, key: str, now: float) -> bool:
        if now >= self._ends:
            self._calls.clear()
            self._ends = now + self._seconds
        return self._calls[key] >= self._limit

    def count(self, key: str) -> None:
        self._calls[key] += 1


@dataclass
class _Answer:
    """One place's call, running or done, and when to ask again."""

    call: asyncio.Task[Weather | None]
    until: float = math.inf


class WeatherReader:
    """Answers readers from memory, and calls the weather service within the limits."""

    def __init__(
        self,
        read: Callable[[Place], Awaitable[Weather]] = current_weather,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Ask with ``read``, and keep answers by ``clock``'s seconds."""
        self._read = read
        self._clock = clock
        self._answers: dict[Place, _Answer] = {}
        self._minute = _Window(CALLS_PER_MINUTE, 60)
        self._day = _Window(CALLS_PER_DAY, 24 * 3600)
        self._account_hour = _Window(CALLS_PER_ACCOUNT_HOUR, 3600)

    async def weather(self, place: Place, *, user_id: str) -> Weather | None:
        """The weather at ``place``; none when the service has none or a limit is reached.

        Only a call that leaves this process counts, for the account that caused it.
        """
        answer = self._answers.get(place)
        if answer is None or answer.until <= self._clock():
            if not self._may_call(user_id):
                return None
            answer = self._ask(place)
        # One reader leaving must not end the call for the others.
        return await asyncio.shield(answer.call)

    def _may_call(self, user_id: str) -> bool:
        now = self._clock()
        windows = ((self._minute, ""), (self._day, ""), (self._account_hour, user_id))
        if any(window.full(key, now) for window, key in windows):
            return False
        for window, key in windows:
            window.count(key)
        return True

    def _ask(self, place: Place) -> _Answer:
        self._answers.pop(place, None)
        if len(self._answers) >= MAX_PLACES:
            # The one asked for longest ago: dicts keep insertion order.
            del self._answers[next(iter(self._answers))]
        answer = _Answer(asyncio.create_task(self._call(place)))
        self._answers[place] = answer
        return answer

    async def _call(self, place: Place) -> Weather | None:
        weather = None
        try:
            weather = await self._read(place)
        except Exception as exc:
            category = exc.category if isinstance(exc, WeatherUnavailable) else type(exc).__name__
            # No traceback: what it quotes could name the place.
            logger.info(
                "agent_weather_unread",
                extra={"event": "agent_weather_unread", "category": category},
            )
        kept = FAILURE_SECONDS if weather is None else ANSWER_SECONDS
        self._answers[place].until = self._clock() + kept
        return weather
