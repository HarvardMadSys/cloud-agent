"""Verifying a save's models at a provider that serves few requests at once, or refuses for longer.

The provider is a stand-in with its own clock: what it serves counts as paid for, what it answers
with 429 does not. Every wait is the product's own, in virtual time.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import random
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.virtual_clock import VirtualClockLoop

from cloud_agent.application.models import (
    model_connection_check as checks,
    model_connection_save as saving,
)
from cloud_agent.application.models.model_connection_efforts import EffortRead
from cloud_agent.application.models.model_connection_save import SAVE_TIMEOUT_S

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

_BASE = "https://models.example/v1"
#: Two requests on each of three APIs.
_REQUESTS = 6
#: What the second request of a check holds, on one API or another.
_SECOND = ('"role": "tool"', "function_call_output", "tool_result")
_PATHS = ("chat/completions", "responses", "messages")


def _now() -> float:
    return asyncio.get_running_loop().time()


def _events(path: str, body: str) -> list[dict[str, Any]]:
    """A finished answer to a check's first or second request, on the API at ``path``."""
    [nonce, *_] = re.findall(r"check-[0-9a-f]{8}", body)
    call = json.dumps({"value": nonce})
    name = "cloud_agent_check"
    if path.endswith("/chat/completions"):
        second = '"role": "tool"' in body
        asked = {"index": 0, "id": "c1", "function": {"name": name, "arguments": call}}
        delta = {"content": nonce} if second else {"tool_calls": [asked]}
        return [
            {"choices": [{"delta": delta, "finish_reason": "stop" if second else "tool_calls"}]}
        ]
    if path.endswith("/responses"):
        if "function_call_output" in body:
            told = {"type": "response.output_text.delta", "delta": nonce}
            return [told, {"type": "response.completed", "response": {"status": "completed"}}]
        item = {"type": "function_call", "call_id": "c1", "name": name, "arguments": call}
        return [{"type": "response.completed", "response": {"output": [item]}}]
    second = "tool_result" in body
    block = {"type": "tool_use", "id": "c1", "name": name, "input": {}}
    delta = {"type": "input_json_delta", "partial_json": call}
    if second:
        block, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": nonce}
    return [
        {"type": "message_start", "message": {}},
        {"type": "content_block_start", "index": 0, "content_block": block},
        {"type": "content_block_delta", "index": 0, "delta": delta},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn" if second else "tool_use"}},
        {"type": "message_stop"},
    ]


@dataclass
class _Provider:
    """A provider that serves ``places`` requests at once, each for ``seconds``."""

    places: int = 1000
    seconds: float = 1.0
    #: It says nothing at all until the whole answer is ready.
    silent: bool = False
    #: How long it takes for a model's first or second answer on the API at a path, if they differ.
    takes: Callable[[str, str, bool], float] | None = None
    #: A request beyond ``places`` waits in line instead of being refused.
    queues: bool = False
    #: The model it never answers, or with ``-messages`` only on Anthropic Messages.
    hangs: str = ""
    #: A refusal of its own for a model, or ``None`` to serve it.
    refuses: Callable[[str], httpx.Response | None] = lambda _model: None
    busy: int = 0
    _line: asyncio.Semaphore | None = None
    served: list[str] = field(default_factory=list)
    refused: list[tuple[float, str]] = field(default_factory=list)

    def _free(self) -> None:
        self.busy -= 1
        if self._line is not None:
            self._line.release()

    async def answer(self, request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        model = json.loads(body)["model"]
        refusal = self.refuses(model)
        if self.hangs in (model, f"{model}-{request.url.path.rsplit('/', 1)[-1]}"):
            await asyncio.sleep(3600)
        if self.queues:
            self._line = self._line or asyncio.Semaphore(self.places)
            await self._line.acquire()
        elif refusal is None and self.busy >= self.places:
            refusal = httpx.Response(429, json={"error": {"message": "too many requests"}})
        if refusal is not None:
            self.refused.append((_now(), model))
            # Long enough that all the requests sent together are on their way by then.
            await asyncio.sleep(0.1)
            return refusal
        self.busy += 1
        self.served.append(model)
        events = _events(request.url.path, body)
        seconds = self.seconds
        if self.takes is not None:
            second = any(kind in body for kind in _SECOND)
            seconds = self.takes(model, request.url.path, second)
        if self.silent:
            try:
                await asyncio.sleep(seconds)
            except asyncio.CancelledError:
                self._free()
                raise

        async def stream() -> AsyncIterator[bytes]:
            try:
                if not self.silent:
                    await asyncio.sleep(seconds)
            finally:
                self._free()
            for event in events:
                yield f"data: {json.dumps(event)}\n\n".encode()

        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=stream())


@dataclass
class _Saved:
    limited: list[str]
    #: Each model and the APIs that worked.
    working: dict[str, int]
    seconds: float
    #: When a model first had an API that works.
    usable_at: float | None
    states: list[dict[str, str]]


@pytest.fixture
def verify(monkeypatch) -> Callable[..., _Saved]:
    async def resolve(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    def run(provider: _Provider, count: int) -> _Saved:
        monkeypatch.setattr(checks, "_system_resolve", resolve)
        monkeypatch.setattr(
            "cloud_agent.outbound.clients.pinned_transport",
            lambda **_: httpx.MockTransport(provider.answer),
        )
        states: list[dict[str, str]] = []
        usable: list[float] = []

        def found(_model: str, facts: dict[str, Any]) -> None:
            if any(api["status"] == "supported" for api in facts["protocols"].values()):
                usable.append(_now())

        async def save() -> _Saved:
            async with asyncio.timeout(SAVE_TIMEOUT_S):
                results = await checks.verify_models(
                    base_url=_BASE,
                    api_key="k",
                    models=[f"m{n}" for n in range(count)],
                    report=lambda told: states.append(
                        {entry["model"]: entry["state"] for entry in told["models"]}
                    ),
                    found=found,
                )
            by_category = {
                model: Counter(api["category"] for api in facts["protocols"].values())
                for model, facts in results.items()
            }
            assert {c for found_ in by_category.values() for c in found_} <= {
                "supported",
                "rate_limited",
            }
            return _Saved(
                limited=[m for m, found_ in by_category.items() if found_["rate_limited"]],
                working={m: found_["supported"] for m, found_ in by_category.items()},
                seconds=_now(),
                usable_at=min(usable, default=None),
                states=states,
            )

        with asyncio.Runner(loop_factory=VirtualClockLoop) as runner:
            saved = runner.run(save())
        assert set(saved.states[-1].values()) == {"checked"}
        for before, after in zip(saved.states, saved.states[1:], strict=False):
            assert not [m for m in before if before[m] == "checked" != after[m]]
        return saved

    return run


_LIMITED = {"error": {"message": "too many requests", "code": "rate_limit_exceeded"}}


@pytest.mark.parametrize("silent", [False, True], ids=["streams", "silent-until-done"])
@pytest.mark.parametrize(
    ("places", "count", "seconds"),
    [
        (places, count, seconds)
        for places in (1, 2, 3, 4, 6)
        for count in (1, 6, 12, 30)
        for seconds in (0.3, 1.0, 3.0)
        # No more work than a save has time for.
        if count * _REQUESTS * seconds / places <= 135
    ],
)
def test_every_model_is_verified_however_few_requests_are_served_at_once(
    verify, places, count, seconds, silent
):
    provider = _Provider(places=places, seconds=seconds, silent=silent)
    saved = verify(provider, count)
    assert saved.limited == []
    # Little time is lost to finding the limit, and next to no call is paid for twice. The waits
    # are partly random, and a rare save asks for the last checks once more after a minute.
    assert saved.seconds < count * _REQUESTS * seconds / places * 1.35 + 65
    assert len(provider.served) <= count * _REQUESTS + 2


@pytest.mark.parametrize("places", [1, 2, 4])
def test_the_first_model_can_be_used_long_before_the_last_is_checked(verify, places):
    saved = verify(_Provider(places=places), 30)
    # What the places were already serving when the limit was met, then the oldest model.
    assert saved.usable_at <= 12
    assert saved.usable_at < saved.seconds / 4


def test_a_save_with_too_much_work_ends_in_time_with_what_it_found(verify):
    """One request at a time, three seconds each, for thirty models: nine minutes of work."""
    provider = _Provider(places=1, seconds=3.0)
    saved = verify(provider, 30)
    assert saved.seconds <= checks._REPEAT_BY_S + provider.seconds
    # The time went to finishing the first models, not to beginning all of them.
    done = [model for model, working in saved.working.items() if working == 3]
    assert len(done) >= 8
    assert len(provider.served) <= len(done) * _REQUESTS + 3 * 4


def test_a_key_that_is_always_rate_limited_is_told_so_soon(verify):
    provider = _Provider(refuses=lambda _model: httpx.Response(429, json=_LIMITED))
    saved = verify(provider, 30)
    assert len(saved.limited) == 30 and provider.served == []
    # Each wait is partly random: 400 of these saves took from 40 to 45.4 seconds.
    assert saved.seconds < 50
    assert len(provider.refused) <= 30 * 3 + 30


@pytest.mark.parametrize("code", ["insufficient_quota", "exceeded_current_quota_error"])
def test_a_quota_that_is_used_up_is_not_asked_about_again(verify, code):
    """No wait ends it, whatever the answer's header says."""
    provider = _Provider(
        refuses=lambda _model: httpx.Response(
            429, headers={"retry-after": "1"}, json={"error": {"code": code, "message": "x"}}
        )
    )
    saved = verify(provider, 30)
    assert len(saved.limited) == 30
    assert len(provider.refused) == 30 * 3 and saved.seconds < 1


def test_a_model_whose_quota_is_used_up_slows_no_other(verify):
    spent = httpx.codes.TOO_MANY_REQUESTS

    def refuses(model: str) -> httpx.Response | None:
        body = {"error": {"type": "insufficient_quota"}}
        return httpx.Response(spent, json=body) if model == "m0" else None

    provider = _Provider(refuses=refuses)
    saved = verify(provider, 8)
    assert saved.limited == ["m0"] and len(provider.refused) == 3
    assert saved.seconds <= 4 and len(provider.served) == 7 * _REQUESTS


def test_a_model_that_is_always_rate_limited_keeps_no_other_from_its_check(verify):
    provider = _Provider(
        refuses=lambda model: httpx.Response(429, json=_LIMITED) if model == "m1" else None
    )
    saved = verify(provider, 6)
    assert saved.limited == ["m1"]
    assert {model for model, working in saved.working.items() if working == 3} == {
        "m0",
        "m2",
        "m3",
        "m4",
        "m5",
    }
    # The save had gone on to more than four models, and put the last two back once.
    assert len(provider.served) <= 5 * _REQUESTS + 2 * 3


def test_models_are_asked_again_when_the_provider_said_they_may_be(verify):
    """A wait longer than one request's: the save waits for it, and asks nothing before."""

    def refuses(_model: str) -> httpx.Response | None:
        if _now() >= 40:
            return None
        return httpx.Response(429, headers={"retry-after": str(40 - int(_now()))}, json=_LIMITED)

    provider = _Provider(refuses=refuses)
    saved = verify(provider, 4)
    assert saved.limited == []
    assert not [at for at, _model in provider.refused if 1 < at < 40]
    assert saved.seconds < 60 and len(provider.served) == 4 * _REQUESTS


@pytest.mark.parametrize("wait", ["90", "3600"])
def test_models_the_provider_puts_off_for_long_are_not_waited_for(verify, wait):
    provider = _Provider(
        refuses=lambda _model: httpx.Response(429, headers={"retry-after": wait}, json=_LIMITED)
    )
    saved = verify(provider, 4)
    assert len(saved.limited) == 4
    assert saved.seconds < 1 and len(provider.refused) == 4 * 3


def test_a_key_that_works_only_after_some_seconds_does_not_slow_the_whole_save(verify):
    """Every request of a new key may be refused at first. That is no limit on requests at once."""
    provider = _Provider(
        refuses=lambda _model: httpx.Response(429, json=_LIMITED) if _now() < 1.5 else None
    )
    saved = verify(provider, 12)
    assert saved.limited == []
    # One request at a time would take 72 seconds.
    assert saved.seconds < 25


@pytest.mark.parametrize(("seconds", "count"), [(7.0, 4), (30.0, 6)])
def test_waiting_behind_other_requests_is_no_time_the_provider_took(verify, seconds, count):
    """The last of the models waits longer than a whole check may take."""
    provider = _Provider(places=1, seconds=seconds)
    saved = verify(provider, count)
    # ``verify`` refuses any outcome but "supported" and "rate_limited".
    assert saved.seconds > checks._CHECK_TIMEOUT_S
    assert (saved.limited == []) == (count * _REQUESTS * seconds < checks._REPEAT_BY_S)


@pytest.fixture
def plain(monkeypatch) -> Callable[..., tuple[list[dict[str, Any]], float]]:
    """Verify models as a plain request does; each one's facts, and the seconds it took."""

    async def resolve(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    async def efforts(*, models: list[str], **_kwargs: Any) -> EffortRead:
        return EffortRead(facts={model: {} for model in models})

    def run(
        provider: _Provider, count: int = 1, *, every: bool | None = None
    ) -> tuple[list[dict[str, Any]], float]:
        monkeypatch.setattr(checks, "_system_resolve", resolve)
        monkeypatch.setattr(saving, "read_effort_facts", efforts)
        monkeypatch.setattr(
            "cloud_agent.outbound.clients.pinned_transport",
            lambda **_: httpx.MockTransport(provider.answer),
        )
        asked: dict[str, Any] = {
            "base_url": _BASE,
            "api_key": "k",
            "models": [f"m{n}" for n in range(count)],
        }

        async def ask() -> tuple[list[dict[str, Any]], float]:
            if every is None:
                results, _ = await saving._verify_and_read(**asked)
            else:
                results = await saving.verify_endpoint(**asked, every=every)
            return [facts["protocols"] for facts in results.values()], _now()

        with asyncio.Runner(loop_factory=VirtualClockLoop) as runner:
            return runner.run(ask())

    return run


@pytest.fixture
def recheck(plain) -> Callable[[_Provider], tuple[dict[str, Any], float]]:
    def run(provider: _Provider) -> tuple[dict[str, Any], float]:
        [facts], seconds = plain(provider)
        return facts, seconds

    return run


@pytest.mark.parametrize("wait", ["10", "30", "44", "60"])
def test_a_plain_request_is_answered_before_a_proxy_gives_up_on_it(recheck, wait):
    """The provider serves the first request and then refuses, naming the same wait each time."""
    provider = _Provider()
    provider.refuses = lambda _model: (
        httpx.Response(429, headers={"retry-after": wait}, json=_LIMITED)
        if provider.served
        else None
    )
    facts, seconds = recheck(provider)
    assert {api["category"] for api in facts.values()} == {"rate_limited"}
    assert seconds <= saving.SILENT_TIMEOUT_S < 90


def test_a_plain_request_still_waits_for_a_short_limit(recheck):
    provider = _Provider(
        refuses=lambda _model: (
            httpx.Response(429, headers={"retry-after": "20"}, json=_LIMITED)
            if _now() < 20
            else None
        )
    )
    facts, seconds = recheck(provider)
    assert {api["category"] for api in facts.values()} == {"supported"}
    assert seconds < 35


def _working(facts: dict[str, Any]) -> int:
    return [api["category"] for api in facts.values()].count("supported")


_SILENT = pytest.mark.parametrize("silent", [False, True], ids=["streams", "silent-until-done"])


@_SILENT
@pytest.mark.parametrize(
    ("seconds", "count", "whole"),
    [
        *((13.0, 1, 1), (13.0, 8, 8), (13.0, 16, 16)),
        *((19.0, 1, 1), (19.0, 8, 8), (19.0, 16, 8)),
        # Two answers one after the other take longer than there is.
        *((38.0, 1, 0), (38.0, 8, 0), (38.0, 16, 0)),
    ],
)
def test_a_plain_request_ends_in_time_with_the_models_it_finished(
    plain, seconds, count, whole, silent
):
    models, took = plain(_Provider(seconds=seconds, silent=silent), count)
    assert took <= saving.SILENT_TIMEOUT_S + 0.1
    assert [_working(facts) for facts in models] == [3] * whole + [0] * (count - whole)
    unfinished = {api["category"] for facts in models[whole:] for api in facts.values()}
    assert unfinished == ({"too_slow"} if whole < count else set())


@_SILENT
def test_one_model_is_usable_where_its_requests_wait_in_line(plain, silent):
    """There is no time for all three APIs, but for one that an agent can use."""
    [facts], took = plain(_Provider(places=1, queues=True, seconds=13.0, silent=silent))
    assert took <= saving.SILENT_TIMEOUT_S + 0.1
    assert _working(facts) >= 1


def _schedule(provider: _Provider, count: int) -> list[float]:
    """When each model ends at a provider that limits nothing: four at once, then eight.

    That many from the fourth answer that began, which is when it ends for a silent provider.
    """
    assert provider.takes is not None
    took = [
        [[provider.takes(f"m{n}", path, second) for second in (False, True)] for path in _PATHS]
        for n in range(count)
    ]
    ends = [first for model in took[:4] for first, _ in model]
    ends += [first + second for model in took[:4] for first, second in model]
    wider = sorted(ends)[3] if provider.silent else 0.0
    places, done = [0.0] * 4 + [wider] * 4, []
    for model in took:
        start = min(places)
        done.append(start + max(first + second for first, second in model))
        places[places.index(start)] = done[-1]
    return done


def _keeps_the_schedule(plain, provider: _Provider, count: int) -> None:
    done = _schedule(provider, count)
    models, took = plain(provider, count)
    late = [end >= saving.SILENT_TIMEOUT_S for end in done]
    assert [_working(facts) < 3 for facts in models] == late
    assert took == pytest.approx(min(max(done), saving.SILENT_TIMEOUT_S), abs=0.2)


@_SILENT
@pytest.mark.parametrize("count", [1, 8, 16])
@pytest.mark.parametrize(
    "speeds",
    [order for speeds in ((1, 3, 5), (1, 4, 8)) for order in itertools.permutations(speeds)],
    ids=lambda speeds: "-".join(map(str, speeds)),
)
def test_apis_that_differ_in_speed_slow_no_plain_request(plain, speeds, count, silent):
    by_path = dict(zip(_PATHS, speeds, strict=True))

    def takes(_model: str, path: str, _second: bool) -> float:
        return next(float(s) for end, s in by_path.items() if path.endswith(end))

    _keeps_the_schedule(plain, _Provider(takes=takes, silent=silent), count)


@_SILENT
@pytest.mark.parametrize("seed", range(40))
def test_answers_that_vary_at_random_slow_no_plain_request(plain, seed, silent):
    def takes(model: str, path: str, second: bool) -> float:
        [end] = [end for end in _PATHS if path.endswith(end)]
        return 2.0 * random.Random(f"{seed} {model} {end} {second}").lognormvariate(0, 1.0)

    _keeps_the_schedule(plain, _Provider(takes=takes, silent=silent), 16)


@pytest.mark.parametrize("hangs", ["m0", "m0-messages"])
def test_a_first_model_that_hangs_keeps_no_other_from_its_check(plain, hangs):
    provider = _Provider(seconds=3.0, hangs=hangs)
    models, _ = plain(provider, 8)
    assert [_working(facts) for facts in models[1:]] == [3] * 7


def test_an_administrator_saves_what_was_finished_and_an_owner_is_told_why_not(plain):
    provider = _Provider(seconds=19.0)
    models, _ = plain(provider, 16, every=False)
    assert [_working(facts) for facts in models].count(3) == 8

    with pytest.raises(saving.VerificationRefused) as refused:
        plain(provider, 16, every=True)
    unfinished = [status for status in refused.value.statuses if not status["runtimes"]]
    assert len(unfinished) == 8
    assert {(status["status"], status["category"]) for status in unfinished} == {
        ("failed", "too_slow")
    }
    assert "too slow" in unfinished[0]["message"]


def test_checking_the_unfinished_models_again_gets_through_a_slow_provider(plain):
    """Eight of sixteen models fit into one plain request."""
    provider = _Provider(seconds=19.0)
    names = [f"m{n}" for n in range(16)]

    def row(models: list[dict[str, Any]]) -> dict[str, Any]:
        facts = {m: {"protocols": f, "revision": 1} for m, f in zip(names, models, strict=True)}
        return {"models": names, "model_checks": facts, "config_revision": 1}

    models, _ = plain(provider, 16)
    left = saving.unfinished_models(row(models))
    assert left == names[8:]
    finished, _ = plain(provider, len(left))
    assert saving.unfinished_models(row([*models[:8], *finished])) == []
