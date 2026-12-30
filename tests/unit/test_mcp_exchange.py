"""The one guarded HTTP exchange the MCP OAuth requests share (#803)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import httpx
import pytest
from tests.support.virtual_clock import VirtualClockLoop

from cloud_agent.mcp.transports import MAX_EXCHANGE_BYTES, Reply, TransportError, exchange
from cloud_agent.outbound.addresses import (
    EgressPolicy,
    validate_endpoint,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

_ENDPOINT = validate_endpoint("https://127.0.0.1:9/token", EgressPolicy(allow_private=True))


def _client(response: httpx.Response, sent: list[httpx.Request]) -> httpx.AsyncClient:
    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return response

    return httpx.AsyncClient(transport=httpx.MockTransport(answer))


async def test_a_form_is_posted_to_the_checked_address_and_its_answer_read() -> None:
    sent: list[httpx.Request] = []
    async with _client(httpx.Response(200, content=b'{"access_token": "t"}'), sent) as client:
        reply = await exchange(
            _ENDPOINT,
            "POST",
            timeout=httpx.Timeout(5.0),
            headers={"accept": "application/json"},
            form={"grant_type": "refresh_token"},
            client=client,
        )
    assert reply == Reply(200, b'{"access_token": "t"}')
    assert reply.document() == {"access_token": "t"}
    assert [str(request.url) for request in sent] == [_ENDPOINT.url]
    assert sent[0].content == b"grant_type=refresh_token"


async def test_a_refusal_is_returned_unread_when_asked() -> None:
    sent: list[httpx.Request] = []
    async with _client(httpx.Response(404, content=b"x" * (MAX_EXCHANGE_BYTES + 1)), sent) as c:
        reply = await exchange(
            _ENDPOINT, "GET", timeout=httpx.Timeout(5.0), headers={}, read_refusal=False, client=c
        )
    assert reply == Reply(404, b"")


async def test_an_answer_over_the_cap_is_refused() -> None:
    sent: list[httpx.Request] = []
    async with _client(httpx.Response(404, content=b"x" * (MAX_EXCHANGE_BYTES + 1)), sent) as c:
        with pytest.raises(TransportError, match="more data"):
            await exchange(_ENDPOINT, "GET", timeout=httpx.Timeout(5.0), headers={}, client=c)


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (b"<!doctype html>", "is not JSON"),
        (b"[" * 100_000 + b"]" * 100_000, "is not JSON"),
        (b"[1, 2]", "is not a JSON object"),
        pytest.param(b"[" + b"0," * 250_000, "holds more than 250,000 JSON values", id="values"),
    ],
)
def test_a_body_that_is_not_a_json_object(payload: bytes, reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        Reply(200, payload).document()


def test_an_empty_body_reads_as_an_empty_object() -> None:
    assert Reply(200, b"").document() == {}


def test_a_byte_order_mark_is_not_part_of_the_document() -> None:
    assert Reply(200, b'\xef\xbb\xbf{"issuer": "i"}').document() == {"issuer": "i"}


def test_a_connection_never_made_still_says_that_nothing_was_sent() -> None:
    """The refresh path retries at once only when it knows no token was used."""

    class _Unreachable(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            await asyncio.sleep(request.extensions["timeout"]["connect"])
            raise httpx.ConnectTimeout("no connection", request=request)

    async def ended_after() -> float:
        async with httpx.AsyncClient(transport=_Unreachable()) as client:
            with pytest.raises(httpx.ConnectTimeout):
                await exchange(
                    _ENDPOINT, "GET", timeout=httpx.Timeout(5), headers={}, client=client
                )
        return asyncio.get_running_loop().time()

    # On a virtual clock: a pause of the machine cannot use up the time for the whole exchange.
    with asyncio.Runner(loop_factory=VirtualClockLoop) as runner:
        assert runner.run(ended_after()) == pytest.approx(5)


async def test_an_answer_that_trickles_is_ended_at_the_deadline_and_closed() -> None:
    """Each read of a slow answer is in time; the whole of it is not."""

    class _Trickle(httpx.AsyncByteStream):
        closed = False

        async def __aiter__(self) -> AsyncIterator[bytes]:
            while True:
                await asyncio.sleep(0.01)
                yield b" "

        async def aclose(self) -> None:
            self.closed = True

    trickle = _Trickle()
    async with asyncio.timeout(5), _client(httpx.Response(200, stream=trickle), []) as client:
        with pytest.raises(httpx.ReadTimeout):
            await exchange(_ENDPOINT, "GET", timeout=httpx.Timeout(0.1), headers={}, client=client)
    assert trickle.closed
