"""A tool that takes long: how long it is waited for, how it is stopped, and its broken streams."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.unit.test_mcp_upstream_sessions import SessionServer, _open

from cloud_agent.mcp import transports
from cloud_agent.mcp.host import HostError
from cloud_agent.mcp.transports import TransportError
from cloud_agent.settings import number_setting

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

pytestmark = pytest.mark.asyncio

_SILENCE_S = 0.2
_PING = {"jsonrpc": "2.0", "id": "p", "method": "ping"}
_MAY_HAVE_RUN = "may have run: check before calling it again"


class _Body(httpx.AsyncByteStream):
    def __init__(self, chunks: AsyncIterator[bytes]) -> None:
        self._chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        async for chunk in self._chunks:
            yield chunk


def _event(message: Any, event_id: str = "", retry: int | None = None) -> bytes:
    lines = [f"id: {event_id}"] if event_id else []
    lines += [] if retry is None else [f"retry: {retry}"]
    data = "" if message is None else json.dumps(message)
    return "\n".join([*lines, f"data: {data}", "", ""]).encode()


def _progress(body: dict[str, Any]) -> dict[str, Any]:
    params = {"progressToken": body["params"]["_meta"]["progressToken"], "progress": 1}
    return {"jsonrpc": "2.0", "method": "notifications/progress", "params": params}


def _answer(body: dict[str, Any]) -> dict[str, Any]:
    result = {"content": [{"type": "text", "text": "finished"}]}
    return {"jsonrpc": "2.0", "id": body["id"], "result": result}


class LongServer(SessionServer):
    """Streams each answer as ``stream`` writes it, and the rest of it as ``rest`` does."""

    def __init__(self) -> None:
        super().__init__()
        self.cancelled: list[str] = []
        self.takes_cancellations = True
        #: The last event id and the credential of each request for the rest of a stream.
        self.resumed: list[tuple[str, str | None]] = []
        self.stream: Callable[[dict[str, Any]], AsyncIterator[bytes]] | None = None
        self.rest: Callable[[dict[str, Any]], httpx.Response] | None = None
        self.call: dict[str, Any] = {}
        self.on_call = self._stream

    def _stream(self, body: dict[str, Any]) -> httpx.Response:
        self.call = body
        assert self.stream is not None
        return streamed(self.stream(body))

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.headers["mcp-session-id"] in self.live
            headers = request.headers
            self.resumed.append((headers["last-event-id"], headers.get("authorization")))
            assert self.rest is not None
            return self.rest(self.call)
        if request.method == "POST":
            body = json.loads(request.content)
            if body.get("method") == "notifications/cancelled":
                assert request.headers["mcp-session-id"] in self.live
                self.cancelled.append(body["params"]["requestId"])
                if not self.takes_cancellations:
                    return httpx.Response(503)
            if "method" not in body:
                assert body == {"jsonrpc": "2.0", "id": "p", "result": {}}
                return httpx.Response(202)
        return await super().__call__(request)


def streamed(chunks: AsyncIterator[bytes]) -> httpx.Response:
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, stream=_Body(chunks))


@pytest.fixture(autouse=True)
def _short_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        transports,
        "number_setting",
        lambda name: _SILENCE_S if name == "mcp_request_timeout_s" else number_setting(name),
    )
    monkeypatch.setattr(transports, "_RESUME_DELAY_S", 0.01)


async def test_a_tool_that_reports_progress_may_take_longer_than_the_silence_limit(monkeypatch):
    server = LongServer()

    async def stream(body: dict[str, Any]) -> AsyncIterator[bytes]:
        for _ in range(8):
            await asyncio.sleep(_SILENCE_S / 4)
            yield _event(_progress(body))
        yield _event(_answer(body))

    server.stream = stream
    built, session = await _open(monkeypatch, server)
    outcome = await built.call_tool(session, name="t")
    assert outcome.content[0].text == "finished"
    assert not server.cancelled
    await built.aclose()


@pytest.mark.parametrize("sent", ["pings", "comments", "nothing"])
async def test_a_server_that_reports_no_work_is_given_up_and_told(monkeypatch, sent):
    server = LongServer()

    async def stream(_body: dict[str, Any]) -> AsyncIterator[bytes]:
        while True:
            await asyncio.sleep(_SILENCE_S / 8)
            if sent != "nothing":
                yield _event(_PING) if sent == "pings" else b": alive\n\n"

    server.stream = stream
    built, session = await _open(monkeypatch, server)
    asked: list[str] = []
    for _ in range(2):
        async with asyncio.timeout(5):
            with pytest.raises(HostError, match=_MAY_HAVE_RUN):
                await built.call_tool(session, name="t")
        asked.append(server.call["id"])
    assert server.cancelled == asked
    assert session.reusable, "the server took each cancellation in its session, which goes on"
    await built.aclose()


async def test_a_server_that_does_not_take_the_cancellation_gets_a_new_session(monkeypatch):
    server = LongServer()

    async def stream(_body: dict[str, Any]) -> AsyncIterator[bytes]:
        await asyncio.sleep(_SILENCE_S / 2)
        server.takes_cancellations = False
        await asyncio.Event().wait()
        yield b""

    server.stream = stream
    built, session = await _open(monkeypatch, server)
    with pytest.raises(HostError, match=_MAY_HAVE_RUN):
        await built.call_tool(session, name="t")
    assert not session.reusable
    await built.aclose()


async def test_progress_without_end_is_given_up_after_the_longest_call(monkeypatch):
    monkeypatch.setattr(transports, "MAX_TOOL_CALL_S", 2 * _SILENCE_S)
    server = LongServer()

    async def stream(body: dict[str, Any]) -> AsyncIterator[bytes]:
        while True:
            await asyncio.sleep(_SILENCE_S / 8)
            yield _event(_progress(body))

    server.stream = stream
    built, session = await _open(monkeypatch, server)
    async with asyncio.timeout(5):
        with pytest.raises(HostError, match="still running this tool") as raised:
            await built.call_tool(session, name="t")
    assert _MAY_HAVE_RUN in str(raised.value)
    assert server.cancelled == [server.call["id"]]
    await built.aclose()


async def test_the_rounds_of_a_call_that_asks_for_input_share_its_time(monkeypatch):
    server = LongServer()
    asks = {"resultType": "input_required", "inputRequests": {"q": {"method": "roots/list"}}}

    async def stream(body: dict[str, Any]) -> AsyncIterator[bytes]:
        for _ in range(5):
            await asyncio.sleep(0.4)
            yield _event(_progress(body))
        yield _event({**_answer(body), "result": asks})

    server.stream = stream
    built, session = await _open(monkeypatch, server)
    # A round takes 2 s of the 3 s, so the second one is cut; neither is ever silent for 2.5 s.
    monkeypatch.setattr(transports, "MAX_TOOL_CALL_S", 3.0)
    number_setting = transports.number_setting
    monkeypatch.setattr(
        transports,
        "number_setting",
        lambda name: 2.5 if name == "mcp_request_timeout_s" else number_setting(name),
    )
    with pytest.raises(HostError, match="still running this tool"):
        await built.call_tool(session, name="t")
    assert len(server.ran) == 2, "each round may last under the limit, and all of them may not"
    await built.aclose()


async def test_reports_without_end_stop_the_tool_however_many_streams_carry_them(monkeypatch):
    """They say nothing about the answer, so the agent is not told that the tool ran."""
    monkeypatch.setattr(transports, "MAX_RESPONSE_BYTES", 2048)
    server = LongServer()

    async def reports(body: dict[str, Any]) -> AsyncIterator[bytes]:
        for _ in range(8):
            yield _event(_progress(body), "e1")

    server.stream, server.rest = reports, lambda body: streamed(reports(body))
    built, session = await _open(monkeypatch, server)
    async with asyncio.timeout(5):
        with pytest.raises(HostError, match="sent more data than") as raised:
            await built.call_tool(session, name="t")
    assert _MAY_HAVE_RUN in str(raised.value)
    assert 1 < len(server.resumed) < 6
    assert server.cancelled == [server.call["id"]]
    await built.aclose()


async def test_a_server_that_cannot_be_connected_to_ran_nothing(monkeypatch):
    server = LongServer()
    built, session = await _open(monkeypatch, server)

    async def hang(*_args: Any, **_kwargs: Any) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr("httpcore._backends.auto.AutoBackend.connect_tcp", hang)
    session.transport._client = httpx.AsyncClient(trust_env=False)
    with pytest.raises(HostError) as raised:
        await built.call_tool(session, name="t")
    assert "may have run" not in str(raised.value)
    await built.aclose()


async def test_a_caller_that_leaves_stops_the_tool_and_keeps_the_session(monkeypatch):
    server = LongServer()
    started = asyncio.Event()

    async def stream(_body: dict[str, Any]) -> AsyncIterator[bytes]:
        started.set()
        await asyncio.Event().wait()
        yield b""

    server.stream = stream
    built, session = await _open(monkeypatch, server)
    calling = asyncio.create_task(built.call_tool(session, name="t"))
    await started.wait()
    calling.cancel()
    with pytest.raises(asyncio.CancelledError):
        await calling
    assert server.cancelled == [server.call["id"]]
    assert session.reusable
    await built.aclose()


@pytest.mark.parametrize("ending", ["closed", "broken"])
async def test_an_answer_goes_on_after_its_stream_ends(monkeypatch, ending):
    """The server numbers its events, and answers on the stream that asks for what follows."""
    server = LongServer()

    async def stream(body: dict[str, Any]) -> AsyncIterator[bytes]:
        yield _event(None, "e1", retry=5)
        yield _event(_progress(body), "e2")
        if ending == "broken":
            raise httpx.ReadError("reset")

    async def nothing_yet() -> AsyncIterator[bytes]:
        yield b": wait\n\n"

    async def rest(body: dict[str, Any]) -> AsyncIterator[bytes]:
        yield _event(_answer(body), "e3")

    def resumed(body: dict[str, Any]) -> httpx.Response:
        match len(server.resumed):
            case 1:
                return httpx.Response(503)
            case 2:
                return streamed(nothing_yet())
        return streamed(rest(body))

    server.stream, server.rest = stream, resumed
    built, session = await _open(monkeypatch, server)
    outcome = await built.call_tool(session, name="t")
    assert outcome.content[0].text == "finished"
    assert [event for event, _ in server.resumed] == ["e2"] * 3
    assert server.ran == ["s1"]
    assert not server.cancelled
    await built.aclose()


async def _numbered_then_closed(_body: dict[str, Any]) -> AsyncIterator[bytes]:
    yield _event(None, "e1")


@pytest.mark.parametrize("status", [401, 404, 405, 503])
async def test_a_refused_stream_never_sends_the_call_again(monkeypatch, status):
    server = LongServer()
    server.stream, server.rest = _numbered_then_closed, lambda _body: httpx.Response(status)
    built, session = await _open(monkeypatch, server)
    with pytest.raises(HostError, match=_MAY_HAVE_RUN) as raised:
        await built.call_tool(session, name="t")
    # The relay renews a token, and sends the call again, after a refusal that has this status.
    assert getattr(raised.value.__cause__, "status", None) != 401
    assert server.ran == ["s1"]
    assert len(server.resumed) == (3 if status == 503 else 1)
    assert server.cancelled == [server.call["id"]]
    await built.aclose()


async def test_the_rest_of_an_answer_is_asked_for_with_the_credential_in_force(monkeypatch):
    server = LongServer()

    async def rest(body: dict[str, Any]) -> AsyncIterator[bytes]:
        yield _event(_answer(body))

    server.stream, server.rest = _numbered_then_closed, lambda body: streamed(rest(body))
    built, session = await _open(monkeypatch, server)
    auth = transports.AuthProfile(kind=transports.AuthKind.STATIC)
    session.transport._config = transports.replace(session.transport._config, auth=auth, secret="a")

    async def renewed() -> str:
        return "b"

    await built.call_tool(session, name="t", secret_in_force=renewed)
    assert server.resumed == [("e1", "Bearer b")]

    async def ended() -> str:
        raise TransportError("the right to use this connection ended during the call")

    with pytest.raises(HostError, match="right to use this connection ended"):
        await built.call_tool(session, name="t", secret_in_force=ended)
    assert len(server.resumed) == 1, "nothing is asked of a server that may not be used any more"
    await built.aclose()


@pytest.mark.parametrize(
    ("failure", "may_have_run"),
    [
        (httpx.ConnectError("refused"), False),
        (httpx.RemoteProtocolError("closed without an answer"), True),
        (httpx.Response(500), False),
        (httpx.Response(504), True),
    ],
)
async def test_only_a_call_that_may_have_run_is_said_to(monkeypatch, failure, may_have_run):
    server = LongServer()

    def fail(body: dict[str, Any]) -> httpx.Response:
        server.call = body
        if isinstance(failure, httpx.Response):
            return failure
        raise failure

    built, session = await _open(monkeypatch, server)
    server.on_call = fail
    with pytest.raises(HostError) as raised:
        await built.call_tool(session, name="t")
    assert (_MAY_HAVE_RUN in str(raised.value)) is may_have_run
    assert server.cancelled == ([server.call["id"]] if may_have_run else [])
    await built.aclose()
