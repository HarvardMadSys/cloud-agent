"""Verifying a save's models at a provider that serves few requests at once, or refuses for longer.

The provider is a stand-in with its own clock: what it serves counts as paid for, what it answers
with 429 does not. Every wait is the product's own, in virtual time.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.virtual_clock import VirtualClockLoop

from cloud_agent.application import (
    model_connection_check as checks,
    model_connection_save as saving,
)
from cloud_agent.application.model_connection_efforts import EffortRead
from cloud_agent.application.model_connection_save import SAVE_TIMEOUT_S

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

_BASE = "https://models.example/v1"
#: Two requests on each of three APIs.
_REQUESTS = 6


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
    #: A refusal of its own for a model, or ``None`` to serve it.
    refuses: Callable[[str], httpx.Response | None] = lambda _model: None
    busy: int = 0
    served: list[str] = field(default_factory=list)
    refused: list[tuple[float, str]] = field(default_factory=list)

    async def answer(self, request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        model = json.loads(body)["model"]
        refusal = self.refuses(model)
        if refusal is None and self.busy >= self.places:
            refusal = httpx.Response(429, json={"error": {"message": "too many requests"}})
        if refusal is not None:
            self.refused.append((_now(), model))
            # Long enough that all the requests sent together are on their way by then.
            await asyncio.sleep(0.1)
            return refusal
        self.busy += 1
        self.served.append(model)
        events = _events(request.url.path, body)
        if self.silent:
            try:
                await asyncio.sleep(self.seconds)
            except asyncio.CancelledError:
                self.busy -= 1
                raise

        async def stream() -> AsyncIterator[bytes]:
            try:
                if not self.silent:
                    await asyncio.sleep(self.seconds)
            finally:
                self.busy -= 1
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
            checks, "pinned_transport", lambda **_: httpx.MockTransport(provider.answer)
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
    # Little time is lost to finding the limit, and next to no call is paid for twice.
    assert saved.seconds < count * _REQUESTS * seconds / places * 1.35 + 20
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
    assert saved.seconds < 45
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
def recheck(monkeypatch) -> Callable[[_Provider], tuple[dict[str, Any], float]]:
    """Verify one model as a plain request does; what it found, and the seconds it took."""

    async def resolve(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    async def efforts(**_kwargs: Any) -> EffortRead:
        return EffortRead(facts={"m0": {}})

    def run(provider: _Provider) -> tuple[dict[str, Any], float]:
        monkeypatch.setattr(checks, "_system_resolve", resolve)
        monkeypatch.setattr(saving, "read_effort_facts", efforts)
        monkeypatch.setattr(
            checks, "pinned_transport", lambda **_: httpx.MockTransport(provider.answer)
        )

        async def ask() -> tuple[dict[str, Any], float]:
            facts: dict[str, Any] = {}
            try:
                results, _ = await saving._verify_and_read(
                    base_url=_BASE, api_key="k", models=["m0"]
                )
                facts = results["m0"]["protocols"]
            except saving.VerificationTimedOut:
                facts = {"timed_out": True}
            return facts, _now()

        with asyncio.Runner(loop_factory=VirtualClockLoop) as runner:
            return runner.run(ask())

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


def test_a_plain_request_to_a_slow_provider_ends_in_time(recheck):
    facts, seconds = recheck(_Provider(seconds=50.0))
    assert facts == {"timed_out": True}
    assert seconds == pytest.approx(saving.SILENT_TIMEOUT_S, abs=1)
