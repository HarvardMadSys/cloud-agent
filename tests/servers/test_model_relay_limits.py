"""What the model relay holds at once: a turn checked before its body, and bounds on the rest."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import time
from multiprocessing import connection
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from tests.servers.test_model_relay import (
    _app,
    _estimate,
    _OpenStream,
    _placeholder,
    _Provider,
    _secrets,  # noqa: F401  (the fixture: the relay's secrets for every test here)
    _Store,
    _upstream,
)

from cloud_agent.domain.model_request import ModelRequest, read_model_request
from cloud_agent.relays import live_turn
from cloud_agent.relays.limits import RelayBusy, RelayLimits
from cloud_agent.relays.model import relay as model_relay
from cloud_agent.relays.model.limits import ModelLimits, ReadFailed, ReadLane
from cloud_agent.tokens import mint_residency_model_token

if TYPE_CHECKING:
    from fastapi import FastAPI

#: The request every caller here sends, unless it says otherwise.
_BODY = json.dumps({"model": "model-1", "messages": [{"role": "user", "content": "hi"}]}).encode()
#: The residency ``_Store``'s running turn speaks for.
_RESIDENCY = ("athr_1", 2)


def _relay(store: _Store, upstream: httpx.AsyncClient, limits: RelayLimits) -> FastAPI:
    app = _app(store, upstream)
    app.dependency_overrides[model_relay.get_limits] = lambda: limits
    return app


class _Threads(_Store):
    """``_Store``'s running turn, for every thread at residency 2."""

    async def resolve_model_relay_caller(self, *, thread_id, residency_generation):
        caller = await super().resolve_model_relay_caller(
            thread_id="athr_1", residency_generation=residency_generation
        )
        return None if caller is None else {**caller, "thread_id": thread_id}


class _Answers:
    """A provider whose answers begin and then stay open until each is told to end."""

    def __init__(self) -> None:
        self.bodies: list[bytes] = []
        self.open: list[_OpenStream] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.bodies.append(await request.aread())
        stream = _OpenStream()
        self.open.append(stream)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=stream)


class _Request:
    """One request to the relay, driven by hand: its body goes in only as the relay asks."""

    def __init__(
        self,
        app: FastAPI,
        body: bytes = _BODY,
        *,
        path: str = "/v1/chat/completions",
        query: bytes = b"",
        placeholder: str | None = None,
        rest: bool = True,
    ) -> None:
        half = len(body) // 2
        self._parts = [
            {"type": "http.request", "body": body[:half], "more_body": True},
            {"type": "http.request", "body": body[half:], "more_body": False},
        ]
        #: How many parts of the body the relay took.
        self.asked = 0
        self.rest = asyncio.Event()
        if rest:
            self.rest.set()
        #: Set once the relay waits for the rest.
        self.waiting = asyncio.Event()
        self.left = asyncio.Event()
        self.heard = asyncio.Event()
        self.sent: list[dict[str, Any]] = []
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": query,
            "root_path": "",
            "server": ("relay", 80),
            "client": ("192.0.2.1", 40000),
            "headers": [
                (b"host", b"relay"),
                (b"authorization", f"Bearer {placeholder or _placeholder()}".encode()),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
        self.call = asyncio.ensure_future(app(scope, self._receive, self._send))

    async def _receive(self) -> dict[str, Any]:
        if self._parts:
            if len(self._parts) == 1 and not self.rest.is_set():
                self.waiting.set()
                await self.rest.wait()
            self.asked += 1
            return self._parts.pop(0)
        await self.left.wait()
        return {"type": "http.disconnect"}

    async def _send(self, message: dict[str, Any]) -> None:
        if self.left.is_set():
            return
        self.sent.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            self.heard.set()

    async def ended(self) -> None:
        """Wait for the relay to finish with this request."""
        await asyncio.wait_for(asyncio.shield(self.call), 5)

    async def response(self) -> tuple[int, dict[str, str], bytes]:
        """The whole answer: its status, headers and body."""
        await self.ended()
        start = self.sent[0]
        headers = {name.decode().lower(): value.decode() for name, value in start["headers"]}
        body = b"".join(message.get("body", b"") for message in self.sent[1:])
        return start["status"], headers, body


async def _post(app: FastAPI, body: bytes, *, placeholder: str | None = None) -> httpx.Response:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://relay") as client:
        return await client.post(
            "/v1/chat/completions",
            content=body,
            headers={
                "authorization": f"Bearer {placeholder or _placeholder()}",
                "content-type": "application/json",
            },
        )


def _nothing_held(limits: RelayLimits) -> bool:
    """Nothing in flight, no body held, and the residency may take its whole share again."""
    if (limits.in_flight, limits.held) != (0, 0):
        return False
    assert limits.per_residency <= limits.total
    share = [limits.admit(_RESIDENCY) for _ in range(limits.per_residency)]
    for slot in share:
        slot.release()
    return True


# -- the turn, before the body -----------------------------------------------------


@pytest.mark.parametrize(
    ("change", "path", "query", "status"),
    [
        pytest.param({"running": False}, "/v1/chat/completions", b"", 409, id="turn-over"),
        pytest.param({"enabled": False}, "/v1/chat/completions", b"", 403, id="disabled"),
        pytest.param({}, "/v1/embeddings", b"", 404, id="unlisted-path"),
        pytest.param({}, "/v1/chat/completions", b"model=model-9", 400, id="unsent-query"),
    ],
)
async def test_a_request_its_turn_or_its_path_refuses_is_refused_before_its_body_is_read(
    change, path, query, status
) -> None:
    """A placeholder never expires: one from a turn that is over costs a lookup, and no more."""
    store, provider, limits = _Store(running=change.get("running", True)), _Answers(), ModelLimits()
    assert store.connection is not None
    store.connection["enabled"] = change.get("enabled", True)
    async with _upstream(provider.handle) as upstream:
        request = _Request(
            _relay(store, upstream, limits),
            path=path,
            query=query,
            placeholder=_placeholder(change.get("generation", 2)),
        )
        answered, _, _ = await request.response()
    assert answered == status
    assert request.asked == 0 and provider.bodies == []
    assert _nothing_held(limits)


@pytest.mark.parametrize(
    ("meanwhile", "status"),
    [
        pytest.param({"running": False}, 409, id="turn-over"),
        pytest.param({"attempt_id": 2}, 409, id="another-turn"),
        pytest.param({"enabled": False}, 403, id="disabled"),
        pytest.param({"credential_revision": 4}, 403, id="changed"),
        pytest.param({"models": ["model-2"]}, 403, id="model-gone"),
        pytest.param({}, 200, id="unchanged"),
    ],
)
async def test_a_body_slow_to_arrive_goes_on_by_what_its_turn_is_by_then(
    meanwhile, status, monkeypatch
) -> None:
    monkeypatch.setattr(live_turn, "TURN_FRESH_S", 0.01)

    class _Reads(_Store):
        reads, attempt_id = 0, 1

        async def resolve_model_relay_caller(self, **residency):
            self.reads += 1
            caller = await super().resolve_model_relay_caller(**residency)
            if caller is None:
                return None
            # As read from a database: what changes later does not change what was read.
            connection = dict(caller["connection"])
            return {**caller, "attempt_id": self.attempt_id, "connection": connection}

    store, provider, limits = _Reads(), _Provider(), ModelLimits()
    async with _upstream(provider.handle) as upstream:
        request = _Request(_relay(store, upstream, limits), rest=False)
        await asyncio.wait_for(request.waiting.wait(), 5)
        await asyncio.sleep(0.05)
        for name, value in meanwhile.items():
            if name in {"running", "attempt_id"}:
                setattr(store, name, value)
            else:
                store.connection[name] = value  # type: ignore[index]
        request.rest.set()
        answered, _, _ = await request.response()
    assert answered == status and store.reads == 2
    assert provider.bodies == ([_BODY] if status == 200 else [])
    assert _nothing_held(limits)


async def test_a_body_that_comes_at_once_costs_one_read_of_its_turn(monkeypatch) -> None:
    monkeypatch.setattr(live_turn, "TURN_FRESH_S", 60.0)
    store, provider = _Store(), _Provider()
    reads: list[str] = []
    resolve = store.resolve_model_relay_caller

    async def counted(**residency):
        reads.append(residency["thread_id"])
        return await resolve(**residency)

    monkeypatch.setattr(store, "resolve_model_relay_caller", counted)
    async with _upstream(provider.handle) as upstream:
        assert (await _post(_relay(store, upstream, ModelLimits()), _BODY)).status_code == 200
    assert reads == ["athr_1"]


# -- requests in flight ------------------------------------------------------------


async def test_a_residency_past_its_requests_in_flight_is_answered_429_before_its_body_is_read():
    store, provider, limits = _Store(), _Answers(), ModelLimits(per_residency=2)
    async with _upstream(provider.handle) as upstream:
        app = _relay(store, upstream, limits)
        held = [_Request(app), _Request(app)]
        for request in held:
            await asyncio.wait_for(request.heard.wait(), 5)
        assert limits.in_flight == 2

        refused = _Request(app, path="/v1/messages")
        status, headers, body = await refused.response()
        assert status == 429 and headers["retry-after"] == "5"
        assert json.loads(body)["error"] == {
            "type": "rate_limit_error",
            "message": "This task already has 2 model requests in flight.",
            "code": "relay_busy",
        }
        assert refused.asked == 0 and len(provider.bodies) == 2

        # One ends, and its place is there to be taken again.
        provider.open[0].go.set()
        ended, _ = await asyncio.wait(
            {request.call for request in held}, timeout=5, return_when=asyncio.FIRST_COMPLETED
        )
        assert len(ended) == 1
        again = _Request(app)
        await asyncio.wait_for(again.heard.wait(), 5)
        assert len(provider.bodies) == 3
        for stream in provider.open[1:]:
            stream.go.set()
        for request in (*held, again):
            await request.ended()
    assert _nothing_held(limits)


async def test_the_relay_past_its_requests_in_flight_refuses_another_residency_at_once():
    store, provider = _Threads(), _Answers()
    limits = ModelLimits(per_residency=2, total=2)
    async with _upstream(provider.handle) as upstream:
        app = _relay(store, upstream, limits)
        held = [_Request(app), _Request(app)]
        for request in held:
            await asyncio.wait_for(request.heard.wait(), 5)

        other = mint_residency_model_token(thread_id="athr_2", residency_generation=2)
        refused = _Request(app, placeholder=other)
        status, headers, body = await refused.response()
        assert status == 429 and headers["retry-after"] == "5"
        assert json.loads(body)["error"]["code"] == "relay_busy"
        assert refused.asked == 0 and len(provider.bodies) == 2
        for stream in provider.open:
            stream.go.set()
        for request in held:
            await request.ended()
        # Served once there is room.
        served = _Request(app, placeholder=other)
        await asyncio.wait_for(served.heard.wait(), 5)
        provider.open[-1].go.set()
        await served.ended()
    assert len(provider.bodies) == 3
    assert _nothing_held(limits)


def test_requests_in_flight_are_counted_per_residency_and_in_all() -> None:
    limits = ModelLimits(per_residency=2, total=3)
    first, second = limits.admit("a"), limits.admit("a")
    with pytest.raises(RelayBusy, match="already has 2"):
        limits.admit("a")
    other = limits.admit("b")
    with pytest.raises(RelayBusy, match="as many requests in flight"):
        limits.admit("c")
    first.release()
    first.release()
    assert limits.in_flight == 2
    # Given back once only: "a" still has one, so there is room for one more of its two.
    again = limits.admit("a")
    with pytest.raises(RelayBusy, match="already has 2"):
        limits.admit("a")
    again.release()
    third = limits.admit("c")
    for slot in (second, other, third):
        slot.release()
    assert limits.in_flight == 0
    share = [limits.admit("a"), limits.admit("a")]
    with pytest.raises(RelayBusy, match="already has 2"):
        limits.admit("a")
    for slot in share:
        slot.release()


# -- bodies held -------------------------------------------------------------------


def test_a_body_is_counted_as_it_arrives_per_residency_and_in_all_until_it_is_sent() -> None:
    limits = ModelLimits(residency_body_bytes=100, body_bytes=150)
    first = limits.admit("a")
    first.hold(60)
    first.hold(80)
    assert limits.held == 80
    second = limits.admit("a")
    with pytest.raises(RelayBusy, match="This task"):
        second.hold(30)
    other = limits.admit("b")
    other.hold(60)
    third = limits.admit("c")
    with pytest.raises(RelayBusy, match="receiving as much"):
        third.hold(20)
    # Handed to the provider: no longer held here.
    first.sent()
    assert limits.held == 60
    second.hold(30)
    third.hold(20)
    for slot in (first, second, other, third):
        slot.release()
    assert limits.held == 0


async def test_a_body_past_what_its_residency_may_hold_is_answered_429() -> None:
    store, provider = _Store(), _Answers()
    limits = ModelLimits(residency_body_bytes=len(_BODY) + 10)
    async with _upstream(provider.handle) as upstream:
        app = _relay(store, upstream, limits)
        first = _Request(app, rest=False)
        await asyncio.wait_for(first.waiting.wait(), 5)

        status, headers, body = await _Request(app).response()
        assert status == 429 and headers["retry-after"] == "5"
        assert json.loads(body)["error"]["code"] == "relay_busy"

        # The first goes on once the rest of its body comes.
        first.rest.set()
        await asyncio.wait_for(first.heard.wait(), 5)
        provider.open[0].go.set()
        await first.ended()
    assert provider.bodies == [_BODY]
    assert _nothing_held(limits)


async def test_a_body_that_does_not_arrive_in_time_is_answered_408(monkeypatch) -> None:
    monkeypatch.setattr(model_relay, "BODY_DEADLINE_S", 0.05)
    store, provider, limits = _Store(), _Answers(), ModelLimits()
    async with _upstream(provider.handle) as upstream:
        request = _Request(_relay(store, upstream, limits), path="/v1/messages", rest=False)
        status, _, body = await request.response()
    assert status == 408
    assert json.loads(body)["error"]["code"] == "request_timeout"
    assert request.asked == 1 and provider.bodies == [] and store.charges == []
    assert _nothing_held(limits)


# -- decoding ----------------------------------------------------------------------


class _Counting(ReadLane):
    """The lane, counting what it is given."""

    def __init__(self) -> None:
        super().__init__()
        self.sizes: list[int] = []

    async def read(self, body: bytes) -> ModelRequest:
        self.sizes.append(len(body))
        return await super().read(body)


@pytest.fixture
def lane():
    lane = _Counting()
    yield lane
    lane.close()


def _worker(lane: ReadLane) -> Any:
    """The lane's one process."""
    [process] = lane._executor._processes.values()  # type: ignore[union-attr]
    return process


async def test_a_large_body_is_decoded_in_the_lane_and_a_small_one_on_the_event_loop(lane):
    store, provider = _Store(), _Provider(body={"id": "answer"})
    small = _BODY
    large = json.dumps({"model": "model-1", "messages": [{"content": "word " * 8_000}]}).encode()
    async with _upstream(provider.handle) as upstream:
        app = _relay(store, upstream, ModelLimits(lane=lane))
        for body in (small, large):
            assert (await _post(app, body)).status_code == 200
    assert lane.sizes == [len(large)]
    # What the lane read is what the request is checked and charged by.
    assert store.charges == [_estimate(small), _estimate(large)]
    assert provider.bodies == [small, large]


async def test_the_lane_decodes_in_a_process_of_its_own_and_starts_again_once_it_ends(lane):
    body = json.dumps({"model": "model-1", "Model": "model-2", "input": "x " * 9_000}).encode()
    assert await lane.read(body) == read_model_request(body)
    first = _worker(lane)
    assert first.pid != os.getpid()
    score = Path(f"/proc/{first.pid}/oom_score_adj")
    if score.exists():
        # The one the kernel ends first, should memory run out, not the relay.
        assert score.read_text().strip() == "1000"

    os.kill(first.pid, signal.SIGKILL)
    with pytest.raises(ReadFailed):
        await lane.read(body)
    assert await lane.read(body) == read_model_request(body)
    assert _worker(lane).pid != first.pid


async def test_a_body_that_ends_the_lane_fails_alone_and_the_next_gets_a_new_process() -> None:
    """Bodies wait their turn outside the process, so its end costs only the one it held."""
    # raise_signal stands in for decoding: SIGKILL ends the process the way
    # running out of memory does, and SIGCONT answers at once.
    lane = ReadLane(reader=signal.raise_signal)  # type: ignore[arg-type]
    try:
        assert await lane.read(signal.SIGCONT) is None  # type: ignore[arg-type]
        first = _worker(lane)
        ending = asyncio.ensure_future(lane.read(signal.SIGKILL))  # type: ignore[arg-type]
        waiting = [
            asyncio.ensure_future(lane.read(signal.SIGCONT))  # type: ignore[arg-type]
            for _ in range(3)
        ]
        with pytest.raises(ReadFailed):
            await ending
        assert await asyncio.wait_for(asyncio.gather(*waiting), 60) == [None, None, None]
        assert _worker(lane).pid != first.pid
    finally:
        lane.close()


async def test_a_body_past_the_deadline_is_refused_and_its_process_ended() -> None:
    """A decode that does not end holds the lane no longer than the deadline."""
    lane = ReadLane(reader=time.sleep)  # type: ignore[arg-type]
    try:
        assert await lane.read(0) is None  # type: ignore[arg-type]
        first = _worker(lane)
        lane._deadline_s = 0.2
        with pytest.raises(ReadFailed):
            await lane.read(600)  # type: ignore[arg-type]
        # Ended, not left sleeping beside the next body's process. Watched by
        # its sentinel, which is ready once the process has exited whoever
        # reaps it: the executor's own thread joins its workers too, and until
        # that thread records the exit status it reaped, `exitcode` here reads
        # None as if the process still ran.
        assert connection.wait([first.sentinel], timeout=10) == [first.sentinel]
        lane._deadline_s = 60.0
        assert await lane.read(0) is None  # type: ignore[arg-type]
        assert _worker(lane).pid != first.pid
    finally:
        lane.close()


class _Gated(ReadLane):
    """The lane, holding every body it is given until told to go."""

    def __init__(self) -> None:
        super().__init__()
        self.reading, self.most = 0, 0
        self.go = asyncio.Event()

    async def read(self, body: bytes) -> ModelRequest:
        self.reading += 1
        self.most = max(self.most, self.reading)
        try:
            await self.go.wait()
            return read_model_request(body)
        finally:
            self.reading -= 1


async def test_a_usual_body_never_waits_for_another_residencys_large_one(lane) -> None:
    large = json.dumps({"model": "model-1", "messages": [{"content": "word " * 100}]}).encode()
    busy = _Gated()
    store, provider = _Threads(), _Provider()
    other = mint_residency_model_token(thread_id="athr_2", residency_generation=2)
    limits = ModelLimits(
        inline_read_bytes=0, large_read_bytes=len(_BODY), lane=lane, large_lane=busy
    )
    async with _upstream(provider.handle) as upstream:
        app = _relay(store, upstream, limits)
        waiting = asyncio.ensure_future(_post(app, large))
        for _ in range(100):
            if busy.reading:
                break
            await asyncio.sleep(0.01)
        assert busy.reading == 1
        usual = await asyncio.wait_for(_post(app, _BODY, placeholder=other), 30)
        assert usual.status_code == 200 and provider.bodies == [_BODY]
        busy.go.set()
        assert (await asyncio.wait_for(waiting, 5)).status_code == 200
    assert lane.sizes == [len(_BODY)] and provider.bodies == [_BODY, large]
    assert _nothing_held(limits)


async def test_a_residency_has_one_body_in_the_lane_at_a_time() -> None:
    """One sandbox cannot queue the lane full ahead of another's."""
    gated = _Gated()
    store, provider = _Threads(), _Provider()
    other = mint_residency_model_token(thread_id="athr_2", residency_generation=2)
    async with _upstream(provider.handle) as upstream:
        app = _relay(store, upstream, ModelLimits(inline_read_bytes=0, lane=gated))
        sending = [
            asyncio.ensure_future(_post(app, _BODY)),
            asyncio.ensure_future(_post(app, _BODY)),
            asyncio.ensure_future(_post(app, _BODY, placeholder=other)),
        ]
        for _ in range(100):
            if gated.reading == 2:
                break
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)
        assert gated.reading == 2
        gated.go.set()
        responses = await asyncio.wait_for(asyncio.gather(*sending), 5)
    assert [response.status_code for response in responses] == [200, 200, 200]
    assert gated.most == 2


async def test_a_body_the_lane_could_not_decode_is_answered_503_and_never_sent(caplog) -> None:
    class _Failing(ReadLane):
        async def read(self, body: bytes) -> ModelRequest:
            raise ReadFailed

    store, provider = _Store(), _Provider()
    limits = ModelLimits(inline_read_bytes=0, lane=_Failing())
    with caplog.at_level(logging.WARNING, logger="cloud_agent.model_relay"):
        async with _upstream(provider.handle) as upstream:
            response = await _post(_relay(store, upstream, limits), _BODY)
    assert response.status_code == 503 and response.headers["retry-after"] == "5"
    assert response.json()["error"]["code"] == "relay_unavailable"
    assert provider.requests == [] and store.charges == []
    assert [r for r in caplog.records if r.getMessage() == "agent_model_relay_read_failed"]
    assert _nothing_held(limits)


# -- every request gives its place back ---------------------------------------------


@pytest.mark.parametrize(
    ("answer", "body", "status"),
    [
        pytest.param({}, _BODY, 200, id="served"),
        pytest.param({"fail": True}, _BODY, 502, id="unreachable"),
        pytest.param({}, b'{"model": "model-9"}', 403, id="unlisted-model"),
        pytest.param({}, b"x" * 101, 413, id="too-large"),
    ],
)
async def test_every_request_gives_its_place_back(answer, body, status, monkeypatch) -> None:
    monkeypatch.setattr(model_relay, "MAX_BODY_BYTES", 100)
    store, provider, limits = _Store(), _Provider(**answer), ModelLimits()
    async with _upstream(provider.handle) as upstream:
        response = await _post(_relay(store, upstream, limits), body)
    assert response.status_code == status
    assert _nothing_held(limits)


async def test_a_caller_that_leaves_gives_its_place_back() -> None:
    store, limits = _Store(), ModelLimits()
    reached = asyncio.Event()

    async def silent(request: httpx.Request) -> httpx.Response:
        reached.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async with _upstream(silent) as upstream:
        request = _Request(_relay(store, upstream, limits))
        await asyncio.wait_for(reached.wait(), 5)
        assert limits.in_flight == 1
        request.left.set()
        await request.ended()
    assert _nothing_held(limits)
