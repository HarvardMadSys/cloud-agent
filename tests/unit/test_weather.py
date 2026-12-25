"""The mascot's weather: what Open-Meteo is asked, how often, and what is never logged."""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from cloud_agent import logging_utils
from cloud_agent.application import weather as service
from cloud_agent.application.weather import WeatherReader, rounded_place
from cloud_agent.providers import weather as provider
from cloud_agent.providers.weather import WeatherUnavailable, current_weather
from cloud_agent.schemas.weather import Weather

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

PLACE = (12.3, -45.6)
SUNNY = Weather(sky="clear", heavy=False, is_day=True, temperature_c=20, wind_kmh=5)

#: Every code Open-Meteo documents, with what is shown for it.
CODES = {
    0: ("clear", False),
    1: ("clear", False),
    2: ("partly_cloudy", False),
    3: ("cloudy", False),
    45: ("fog", False),
    48: ("fog", False),
    51: ("drizzle", False),
    53: ("drizzle", False),
    55: ("drizzle", True),
    56: ("drizzle", False),
    57: ("drizzle", True),
    61: ("rain", False),
    63: ("rain", False),
    65: ("rain", True),
    66: ("rain", False),
    67: ("rain", True),
    71: ("snow", False),
    73: ("snow", False),
    75: ("snow", True),
    77: ("snow", False),
    80: ("rain", False),
    81: ("rain", False),
    82: ("rain", True),
    85: ("snow", False),
    86: ("snow", True),
    95: ("thunder", False),
    96: ("thunder", False),
    97: ("thunder", True),
    99: ("thunder", True),
}


def _answer(**changes: Any) -> dict[str, Any]:
    current = {"temperature_2m": 5.3, "weather_code": 3, "is_day": 1, "wind_speed_10m": 18.0}
    return {"latitude": 12.31, "longitude": -45.58, "current": {**current, **changes}}


def _encoded(encoding: str, body: bytes) -> httpx.Response:
    """An answer whose body is still to be read, as from the network."""
    return httpx.Response(
        200, headers={"Content-Encoding": encoding}, stream=httpx.ByteStream(body)
    )


async def _ask(answer: httpx.Response | Exception) -> tuple[Weather, httpx.Request]:
    """What one call makes of ``answer``, and the request it sent."""
    sent: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    # A client that would follow redirects, which the call must override.
    transport = httpx.MockTransport(respond)
    async with httpx.AsyncClient(transport=transport, follow_redirects=True) as client:
        weather = await current_weather(PLACE, client=client)
    assert len(sent) == 1
    return weather, sent[0]


async def test_a_call_sends_the_place_and_nothing_about_the_reader() -> None:
    weather, request = await _ask(httpx.Response(200, json=_answer(is_day=0)))

    assert weather == Weather(
        sky="cloudy", heavy=False, is_day=False, temperature_c=5.3, wind_kmh=18.0
    )
    assert (request.method, request.url.host, request.url.path) == (
        "GET",
        "api.open-meteo.com",
        "/v1/forecast",
    )
    assert request.url.scheme == "https"
    assert dict(request.url.params) == {
        "latitude": "12.3",
        "longitude": "-45.6",
        "current": "temperature_2m,weather_code,is_day,wind_speed_10m",
    }
    assert not {"authorization", "cookie", "referer", "x-forwarded-for"} & set(request.headers)


@pytest.mark.parametrize(("code", "shown"), CODES.items())
async def test_each_code_has_its_sky(code: int, shown: tuple[str, bool]) -> None:
    weather, _ = await _ask(httpx.Response(200, json=_answer(weather_code=code)))
    assert (weather.sky, weather.heavy) == shown


async def test_an_answer_that_names_no_compression_is_read() -> None:
    weather, request = await _ask(_encoded("identity", json.dumps(_answer()).encode()))
    assert weather.sky == "cloudy"
    assert request.headers["accept-encoding"] == "identity"


@pytest.mark.parametrize(
    ("answer", "category"),
    [
        (httpx.Response(200, json=_answer(weather_code=4)), "unknown_weather_code"),
        (httpx.Response(200, json=_answer(weather_code="3")), "invalid_answer"),
        (httpx.Response(200, json=_answer(weather_code=True)), "invalid_answer"),
        (httpx.Response(200, json=_answer(is_day=2)), "invalid_answer"),
        (httpx.Response(200, json=_answer(is_day=None)), "invalid_answer"),
        (httpx.Response(200, json=_answer(temperature_2m=9000)), "invalid_answer"),
        (httpx.Response(200, json=_answer(wind_speed_10m=-1)), "invalid_answer"),
        (
            httpx.Response(200, text=json.dumps(_answer(temperature_2m=float("nan")))),
            "invalid_answer",
        ),
        (httpx.Response(200, json={"current": {}}), "invalid_answer"),
        (httpx.Response(200, json=[]), "invalid_answer"),
        (httpx.Response(200, text="<html>"), "invalid_answer"),
        (httpx.Response(200, text="[" * 16_000), "invalid_answer"),
        (httpx.Response(200, content=b" " * (provider.MAX_RESPONSE_BYTES + 1)), "answer_too_large"),
        (_encoded("gzip", gzip.compress(json.dumps(_answer()).encode())), "compressed_answer"),
        (_encoded("identity, gzip", gzip.compress(b" " * 5_000_000)), "compressed_answer"),
        (_encoded("br", b"x"), "compressed_answer"),
        (httpx.Response(302, headers={"Location": "https://elsewhere.example/"}), "http_302"),
        (httpx.Response(429, json={"error": True}), "http_429"),
        (httpx.Response(503), "http_503"),
        (httpx.ConnectError("refused"), "network_error"),
        (httpx.ReadTimeout("slow"), "timeout"),
    ],
)
async def test_an_unusable_answer_is_unavailable(answer: Any, category: str) -> None:
    with pytest.raises(WeatherUnavailable) as raised:
        await _ask(answer)
    assert raised.value.category == category


@asynccontextmanager
async def _server(monkeypatch: pytest.MonkeyPatch, pieces: list[bytes]) -> AsyncIterator[None]:
    """A local weather service that sends ``pieces``, a pause before each one after the first."""

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.readuntil(b"\r\n\r\n")
        for position, piece in enumerate(pieces):
            if position:
                await asyncio.sleep(0.05)
            writer.write(piece)
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(provider, "OPEN_METEO_URL", f"http://127.0.0.1:{port}/v1/forecast")
    try:
        yield
    finally:
        server.close()


async def test_an_answer_that_trickles_in_is_cut_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each piece arrives soon after the last, so only a bound on the whole call ends it."""
    monkeypatch.setattr(provider, "REQUEST_TIMEOUT_S", 0.4)
    async with _server(monkeypatch, [b"HTTP/1.1 200 OK\r\n\r\n", *[b" "] * 100]):
        with pytest.raises(WeatherUnavailable) as raised:
            await current_weather(PLACE)
    assert raised.value.category == "timeout"


@pytest.mark.parametrize("status", [b"200 OK", b"503 Unavailable"])
async def test_no_log_line_names_the_place(
    status: bytes, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """HTTPX logs each URL at INFO; the control plane's own filter cuts it to the host."""
    monkeypatch.setattr(logging.getLogger("httpx"), "filters", [])
    logging_utils.configure_process_logging()
    caplog.set_level(logging.DEBUG)
    body = json.dumps(_answer()).encode()
    async with _server(monkeypatch, [b"HTTP/1.1 " + status + b"\r\n\r\n" + body]):
        shown = await WeatherReader().weather(PLACE, user_id="owner-1")

    assert (shown is None) == (status != b"200 OK")
    # All a formatter could print, less the times, which can hold any digits.
    times = {"created", "msecs", "relativeCreated"}
    lines = [
        f"{record.getMessage()} { {k: v for k, v in vars(record).items() if k not in times} }"
        for record in caplog.records
    ]
    assert any("HTTP Request: GET http://127.0.0.1" in line for line in lines)
    assert any("agent_weather_unread" in line for line in lines) == (shown is None)
    for line in lines:
        assert "12.3" not in line
        assert "45.6" not in line
        assert "latitude" not in line


class _Timer:
    """One pending expiry on the test's clock."""

    def __init__(self, due: float, callback: Callable[[], None]) -> None:
        self.due = due
        self.callback = callback
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class _Service:
    """A weather service that counts its calls, on a clock the test moves."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.asked: list[tuple[float, float]] = []
        self.failure: Exception | None = None
        self.gate = asyncio.Event()
        self.gate.set()
        self.timers: list[_Timer] = []
        self.reader = WeatherReader(self._read, clock=lambda: self.now, later=self._later)

    async def _read(self, place: tuple[float, float]) -> Weather:
        self.asked.append(place)
        await self.gate.wait()
        if self.failure is not None:
            raise self.failure
        return SUNNY

    def _later(self, seconds: float, callback: Callable[[], None]) -> Any:
        self.timers.append(_Timer(self.now + seconds, callback))
        return self.timers[-1]

    @property
    def pending(self) -> list[_Timer]:
        return [timer for timer in self.timers if not timer.cancelled]

    async def advance(self, seconds: float) -> None:
        """Move the clock, and run what came due."""
        await asyncio.sleep(0)
        self.now += seconds
        due = [timer for timer in self.pending if timer.due <= self.now]
        self.timers = [timer for timer in self.pending if timer not in due]
        for timer in due:
            timer.callback()


async def test_an_account_keeps_its_answer_for_fifteen_minutes() -> None:
    service_ = _Service()
    assert await service_.reader.weather(PLACE, user_id="a") == SUNNY
    await service_.advance(service.ANSWER_SECONDS - 1)
    assert await service_.reader.weather(PLACE, user_id="a") == SUNNY
    assert service_.asked == [PLACE]

    await service_.advance(1)
    # Gone though nobody asked again.
    assert service_.reader._answers == {}
    assert await service_.reader.weather(PLACE, user_id="a") == SUNNY
    assert service_.asked == [PLACE, PLACE]


async def test_the_loop_itself_removes_an_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """The same with the running loop's own timer, and no request after the first."""
    monkeypatch.setattr(service, "ANSWER_SECONDS", 0.01)
    reader = WeatherReader(_Service()._read)
    assert await reader.weather(PLACE, user_id="a") == SUNNY
    async with asyncio.timeout(10):
        while reader._answers:
            await asyncio.sleep(0.005)


@pytest.mark.parametrize("failure", [WeatherUnavailable("timeout"), RuntimeError("unforeseen")])
async def test_a_failure_is_no_weather_and_is_kept_for_a_minute(failure: Exception) -> None:
    service_ = _Service()
    service_.failure = failure
    assert await service_.reader.weather(PLACE, user_id="a") is None
    service_.failure = None
    await service_.advance(service.FAILURE_SECONDS - 1)
    assert await service_.reader.weather(PLACE, user_id="a") is None
    assert len(service_.asked) == 1

    await service_.advance(1)
    assert await service_.reader.weather(PLACE, user_id="a") == SUNNY


async def test_an_account_learns_nothing_about_a_place_another_asked_for() -> None:
    """With calls left it makes its own; with none left it gets none, whoever asked before."""
    service_ = _Service()
    assert await service_.reader.weather(PLACE, user_id="a") == SUNNY
    assert await service_.reader.weather(PLACE, user_id="b") == SUNNY
    assert service_.asked == [PLACE, PLACE]

    for north in range(service.CALLS_PER_ACCOUNT_HOUR - 1):
        await service_.reader.weather((float(north), 0.0), user_id="b")
    asked = len(service_.asked)
    unasked = (80.0, 0.0)
    assert [await service_.reader.weather(p, user_id="b") for p in (PLACE, unasked)] == [None, None]
    assert len(service_.asked) == asked


async def test_an_account_learns_nothing_from_a_call_another_has_running() -> None:
    service_ = _Service()
    service_.gate.clear()
    both = [asyncio.create_task(service_.reader.weather(PLACE, user_id=name)) for name in "ab"]
    await asyncio.sleep(0.01)
    assert service_.asked == [PLACE, PLACE]
    service_.gate.set()
    assert await asyncio.gather(*both) == [SUNNY, SUNNY]


async def test_one_accounts_requests_at_once_share_a_call_that_outlives_the_first() -> None:
    service_ = _Service()
    service_.gate.clear()
    first, *others = [
        asyncio.create_task(service_.reader.weather(PLACE, user_id="a")) for _ in range(3)
    ]
    await asyncio.sleep(0.01)
    first.cancel()
    await asyncio.sleep(0)
    service_.gate.set()

    assert await asyncio.gather(*others) == [SUNNY, SUNNY]
    assert first.cancelled()
    assert service_.asked == [PLACE]


async def test_another_place_replaces_an_answer_and_its_timer() -> None:
    service_ = _Service()
    other = (1.0, 2.0)
    for place in (PLACE, other, PLACE):
        assert await service_.reader.weather(place, user_id="a") == SUNNY
        await service_.advance(1)
        assert [answer.place for answer in service_.reader._answers.values()] == [place]
        # A timer left behind would remove the newer answer early.
        assert len(service_.pending) == 1
    assert service_.asked == [PLACE, other, PLACE]


async def test_another_place_replaces_a_call_that_still_runs() -> None:
    """The first request still gets its answer, which is kept no longer than that."""
    service_ = _Service()
    service_.gate.clear()
    other = (1.0, 2.0)
    first = asyncio.create_task(service_.reader.weather(PLACE, user_id="a"))
    await asyncio.sleep(0.01)
    second = asyncio.create_task(service_.reader.weather(other, user_id="a"))
    await asyncio.sleep(0.01)
    service_.gate.set()

    assert await asyncio.gather(first, second) == [SUNNY, SUNNY]
    await asyncio.sleep(0)
    assert service_.asked == [PLACE, other]
    assert [answer.place for answer in service_.reader._answers.values()] == [other]
    assert len(service_.pending) == 1


async def test_an_answer_dropped_for_room_while_its_call_runs_logs_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(service, "MAX_ANSWERS", 1)
    caplog.set_level(logging.DEBUG)
    service_ = _Service()
    service_.gate.clear()
    first = asyncio.create_task(service_.reader.weather(PLACE, user_id="a"))
    await asyncio.sleep(0.01)
    second = asyncio.create_task(service_.reader.weather((1.0, 2.0), user_id="b"))
    await asyncio.sleep(0.01)
    assert list(service_.reader._answers) == ["b"]
    service_.gate.set()

    assert await asyncio.gather(first, second) == [SUNNY, SUNNY]
    await asyncio.sleep(0)
    assert list(service_.reader._answers) == ["b"]
    assert len(service_.pending) == 1
    assert not [r for r in caplog.records if r.name != "asyncio"]
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


async def test_one_account_can_cause_only_so_many_calls_an_hour() -> None:
    service_ = _Service()
    places = [(float(north), 0.0) for north in range(service.CALLS_PER_ACCOUNT_HOUR + 1)]
    shown = [await service_.reader.weather(place, user_id="a") for place in places]
    assert shown == [SUNNY] * service.CALLS_PER_ACCOUNT_HOUR + [None]

    # The account's last answer costs nothing, and another account has calls of its own.
    assert await service_.reader.weather(places[-2], user_id="a") == SUNNY
    assert await service_.reader.weather(places[-1], user_id="b") == SUNNY
    await service_.advance(3600)
    assert await service_.reader.weather((80.0, 0.0), user_id="a") == SUNNY


@pytest.mark.parametrize(
    ("limit", "seconds"), [("CALLS_PER_MINUTE", 60), ("CALLS_PER_DAY", 24 * 3600)]
)
async def test_the_process_makes_only_so_many_calls(
    limit: str, seconds: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, limit, 3)
    service_ = _Service()

    async def ask(count: int) -> list[Weather | None]:
        place = (0.0, service_.now % 100)
        return [
            await service_.reader.weather(place, user_id=f"owner-{number}")
            for number in range(count)
        ]

    assert await ask(4) == [SUNNY] * 3 + [None]
    await service_.advance(seconds - 1)
    assert await ask(1) == [None]
    await service_.advance(1)
    assert await ask(4) == [SUNNY] * 3 + [None]
    assert len(service_.asked) == 6


def test_the_limits_stay_well_under_the_free_service() -> None:
    assert service.CALLS_PER_MINUTE <= 600 / 2
    assert service.CALLS_PER_MINUTE * 60 < 5000
    assert service.CALLS_PER_DAY <= 10_000 / 2


@pytest.mark.parametrize(
    ("exact", "rounded"),
    [
        ((42.3601, -71.0589), (42.4, -71.1)),
        ((-0.04, 0.04), (0.0, 0.0)),
        ((90, -180), (90.0, -180.0)),
    ],
)
def test_a_place_is_rounded_to_one_decimal(
    exact: tuple[float, float], rounded: tuple[float, float]
) -> None:
    # Compared as text: ``-0.0`` equals ``0.0``.
    assert str(rounded_place(*exact)) == str(rounded)
