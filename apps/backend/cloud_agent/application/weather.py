"""The weather the mascot shows a reader who turned that on, asked for as rarely as possible.

Open-Meteo's free service allows 600 calls a minute, 5,000 an hour and 10,000 a day from one
address, for non-commercial use. So calls are counted, and each account's last answer is kept for
a while. It is held by account with its rounded place, in this process's memory alone, and is
never given to another account: whoever got it, or got it sooner, would learn that someone had
asked about that place.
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
#: A backstop: the calls a minute allow fewer in the time an answer is kept.
MAX_ANSWERS = 2048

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
    """One account's last call, running or done, and the timer that ends its keeping."""

    place: Place
    call: asyncio.Task[Weather | None]
    expiry: asyncio.TimerHandle | None = None


def _call_later(seconds: float, callback: Callable[[], None]) -> asyncio.TimerHandle:
    return asyncio.get_running_loop().call_later(seconds, callback)


class WeatherReader:
    """Answers each account from its own last answer, or calls the service within the limits."""

    def __init__(
        self,
        read: Callable[[Place], Awaitable[Weather]] = current_weather,
        *,
        clock: Callable[[], float] = time.monotonic,
        later: Callable[[float, Callable[[], None]], asyncio.TimerHandle] = _call_later,
    ) -> None:
        """Ask with ``read``, count by ``clock``'s seconds, and forget answers with ``later``."""
        self._read = read
        self._clock = clock
        self._later = later
        self._answers: dict[str, _Answer] = {}
        self._minute = _Window(CALLS_PER_MINUTE, 60)
        self._day = _Window(CALLS_PER_DAY, 24 * 3600)
        self._account_hour = _Window(CALLS_PER_ACCOUNT_HOUR, 3600)

    async def weather(self, place: Place, *, user_id: str) -> Weather | None:
        """The weather at ``place``; none when the service has none or a limit is reached.

        An account's requests for its last place share one call. Another place replaces it.
        """
        answer = self._answers.get(user_id)
        if answer is None or answer.place != place:
            if not self._may_call(user_id):
                return None
            answer = self._ask(place, user_id)
        # One request ending must not end the call for the account's others.
        return await asyncio.shield(answer.call)

    def _may_call(self, user_id: str) -> bool:
        now = self._clock()
        windows = ((self._minute, ""), (self._day, ""), (self._account_hour, user_id))
        if any(window.full(key, now) for window, key in windows):
            return False
        for window, key in windows:
            window.count(key)
        return True

    def _ask(self, place: Place, user_id: str) -> _Answer:
        self._forget(user_id)
        if len(self._answers) >= MAX_ANSWERS:
            # The one asked for longest ago: dicts keep insertion order.
            self._forget(next(iter(self._answers)))
        answer = _Answer(place, asyncio.create_task(self._call(place)))
        self._answers[user_id] = answer
        answer.call.add_done_callback(lambda _: self._keep(user_id, answer))
        return answer

    def _keep(self, user_id: str, answer: _Answer) -> None:
        """Start the time a finished call's answer is kept, unless it was replaced meanwhile."""
        if self._answers.get(user_id) is not answer:
            return
        failed = answer.call.cancelled() or answer.call.result() is None
        seconds = FAILURE_SECONDS if failed else ANSWER_SECONDS
        answer.expiry = self._later(seconds, lambda: self._forget(user_id))

    def _forget(self, user_id: str) -> None:
        answer = self._answers.pop(user_id, None)
        if answer is not None and answer.expiry is not None:
            answer.expiry.cancel()

    async def _call(self, place: Place) -> Weather | None:
        try:
            return await self._read(place)
        except Exception as exc:
            category = exc.category if isinstance(exc, WeatherUnavailable) else type(exc).__name__
            # No traceback: what it quotes could name the place.
            logger.info(
                "agent_weather_unread",
                extra={"event": "agent_weather_unread", "category": category},
            )
            return None
