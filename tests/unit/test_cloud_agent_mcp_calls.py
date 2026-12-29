"""Tool calls at the gateway of the servers in the sandbox: long ones, and ones given up."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
import time
from pathlib import Path

import pytest
from tests.unit.test_cloud_agent_mcp import (
    TOKEN,
    _admit,
    _rpc,
    _runners,
    _server,
    gateway,
    paths as paths,
    served as served,
)

#: Works on one call at a time, and stops one that is cancelled, as the SDKs' servers do.
_SERVER = r"""
import json, os, select, sys, time
open(os.environ["HOME"] + "/starts", "a").write("x")
time.sleep(float(os.environ.get("INSTALL_S", 0)))
buffer = b""
def next_message(wait):
    global buffer
    while b"\n" not in buffer:
        if not select.select([0], [], [], wait)[0]:
            return None
        data = os.read(0, 65536)
        if not data:
            sys.exit()
        buffer += data
    line, buffer = buffer.split(b"\n", 1)
    return json.loads(line)
def send(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)
def changed():
    if "added" not in tools:
        tools.append("added")
        send(method="notifications/tools/list_changed")
tools, waiting = ["slow", "quick"], []
while True:
    message = waiting.pop(0) if waiting else next_message(None)
    method, answer = message.get("method"), None
    if method == "initialize":
        answer = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {}}
    elif method == "tools/list":
        answer = {"tools": [{"name": n, "inputSchema": {"type": "object"}} for n in tools]}
        if os.environ.get("CHANGES_WHILE_LISTING"):
            changed()
    elif method == "tools/call":
        name, given_up = message["params"]["name"], ""
        until = time.monotonic() + (message["params"]["arguments"].get("s", 20) if name == "slow" else 0)
        while not given_up and (left := until - time.monotonic()) > 0:
            other = next_message(left)
            if other and other.get("method") == "notifications/cancelled":
                assert other["params"]["requestId"] == message["id"]
                given_up = other["params"]["reason"]
                open(os.environ["HOME"] + "/given-up", "w").write(given_up)
            elif other:
                waiting.append(other)
        if name == "quick":
            changed()
        if not given_up:
            answer = {"content": [{"type": "text", "text": name + " is done"}]}
    if answer is not None:
        send(id=message["id"], result=answer)
"""


@pytest.fixture()
def one_at_a_time(served):
    Path(gateway.SANDBOX_PATH, "npx").write_text(f"#!{sys.executable}\n{_SERVER}")
    return served


@pytest.fixture()
def quick_clock(monkeypatch):
    monkeypatch.setattr(gateway, "KEEP_ALIVE_S", 0.2)
    monkeypatch.setattr(gateway, "LEFT_KEEP_ALIVE_S", 0.05)


def _request(
    method: str, params: dict[str, object], *, message_id: int | None = 1, **headers: str
) -> bytes:
    message = {"jsonrpc": "2.0", "method": method, "params": params}
    if message_id is not None:
        message["id"] = message_id
    body = json.dumps(message)
    fields = {
        "Host": f"127.0.0.1:{gateway.PORT}",
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/json, text/event-stream",
        "Content-Length": str(len(body)),
        **{name.replace("_", "-"): value for name, value in headers.items()},
    }
    head = "".join(f"{name}: {value}\r\n" for name, value in fields.items())
    return f"POST /mcp HTTP/1.1\r\n{head}\r\n{body}".encode()


def _call(name: str, *, message_id: int = 1, s: float = 20, **headers: str) -> bytes:
    params = {"name": f"files__{name}", "arguments": {"s": s}}
    return _request("tools/call", params, message_id=message_id, **headers)


@contextlib.asynccontextmanager
async def _gateway(paths, monkeypatch):
    """The gateway on a port of its own, before one server that has started."""
    async with _runners(paths, monkeypatch, 0):
        gw = gateway.Gateway(paths)
        server = await asyncio.start_server(gw._serve_connection, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            yield gw, lambda: asyncio.open_connection("127.0.0.1", port)
        finally:
            server.close()


async def _ask(connect, request: bytes) -> bytes:
    reader, writer = await connect()
    writer.write(request)
    try:
        return await asyncio.wait_for(reader.read(), 15)
    finally:
        writer.close()


def _message(answer: bytes) -> dict[str, object]:
    """The one JSON-RPC message of an event stream."""
    head, _, body = answer.partition(b"\r\n\r\n")
    assert b"text/event-stream" in head
    [data] = [line for line in body.split(b"\n") if line.startswith(b"data: ")]
    return json.loads(data[6:])


@pytest.mark.parametrize("how", ["closes", "says-so"])
def test_a_call_that_is_given_up_does_not_hold_the_next(
    one_at_a_time, monkeypatch, tmp_path, quick_clock, how
):
    """Stop ends the CLI's request, or, in some CLIs, only says so and leaves it open."""
    _admit(one_at_a_time, 0, _server("files", "pkg@1.0.0"))

    async def scenario() -> None:
        async with _gateway(one_at_a_time, monkeypatch) as (gw, connect):
            await _rpc(gw, "tools/list")
            reader, writer = await connect()
            writer.write(_call("slow", message_id=7, Mcp_Session_Id="one"))
            assert await reader.readuntil(b"running\n\n")
            if how == "closes":
                writer.close()
            else:
                for session, request_id in (("two", 7), ("one", 8), ("one", 7)):
                    assert not (tmp_path / "given-up").exists()
                    cancel = _request(
                        "notifications/cancelled",
                        {"requestId": request_id},
                        message_id=None,
                        Mcp_Session_Id=session,
                    )
                    assert (await _ask(connect, cancel)).startswith(b"HTTP/1.1 202 ")
                    await asyncio.sleep(0.2)
                assert b"data:" not in await asyncio.wait_for(reader.read(), 5)
            began = time.monotonic()
            assert b"quick is done" in await _ask(connect, _call("quick"))
            assert time.monotonic() - began < 5
            assert gw.calls == {}

    asyncio.run(scenario())
    assert (tmp_path / "given-up").read_text() == "the caller left"


@pytest.mark.parametrize("session", ["one", ""])
def test_a_call_given_up_before_its_answer_began_has_no_answer(one_at_a_time, monkeypatch, session):
    """Without a session the message may be about another CLI's call, so it ends none."""
    _admit(one_at_a_time, 0, _server("files", "pkg@1.0.0"))

    async def scenario() -> bytes:
        async with _gateway(one_at_a_time, monkeypatch) as (gw, connect):
            await _rpc(gw, "tools/list")
            request = _call("slow", message_id=7, s=2, Mcp_Session_Id=session)
            call = asyncio.create_task(_ask(connect, request))
            await asyncio.sleep(0.5)
            cancel = _request(
                "notifications/cancelled",
                {"requestId": 7},
                message_id=None,
                Mcp_Session_Id=session,
            )
            await _ask(connect, cancel)
            return await call

    answer = asyncio.run(scenario())
    if session:
        assert answer.startswith(b"HTTP/1.1 202 ")
        assert answer.endswith(b"\r\n\r\n")
    else:
        assert b"slow is done" in answer


def test_a_call_given_up_while_its_server_starts_leaves_the_start_alone(one_at_a_time, tmp_path):
    """An install that ended with its first caller would begin again for the next."""
    _admit(one_at_a_time, 0, _server("files", "pkg@1.0.0", env={"INSTALL_S": "2"}))

    async def scenario() -> None:
        runner = gateway.Runner(one_at_a_time, 0, idle_s=60)
        [spec] = runner.specs()
        backend = runner.backend(spec)
        try:
            call = asyncio.create_task(backend.call_tool("slow", {}))
            await asyncio.sleep(0.5)
            call.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await call
            result = await backend.call_tool("quick", {})
            assert result["content"][0]["text"] == "quick is done"
        finally:
            backend.stop()

    asyncio.run(scenario())
    assert (tmp_path / "starts").read_text() == "x"


def test_a_long_call_is_sent_as_a_stream_that_is_never_silent(
    one_at_a_time, monkeypatch, quick_clock
):
    """OpenCode ends a request that has received nothing for five minutes."""
    _admit(one_at_a_time, 0, _server("files", "pkg@1.0.0"))

    async def scenario() -> tuple[bytes, bytes, bytes]:
        async with _gateway(one_at_a_time, monkeypatch) as (gw, connect):
            await _rpc(gw, "tools/list")
            long = await _ask(connect, _call("slow", s=1))
            plain = await _ask(connect, _call("slow", s=1, Accept="application/json"))
            quick = await _ask(connect, _call("quick"))
            return long, plain, quick

    long, plain, quick = asyncio.run(scenario())
    assert long.count(b": the tool is still running\n\n") >= 3
    assert _message(long)["result"]["content"][0]["text"] == "slow is done"
    # A caller that takes no stream, and a call that is soon done, get one JSON document.
    for answer in (plain, quick):
        head, _, body = answer.partition(b"\r\n\r\n")
        assert b"Content-Type: application/json" in head
        assert "result" in json.loads(body)


def test_a_caller_that_only_ends_its_sending_side_gets_its_answer(
    one_at_a_time, monkeypatch, quick_clock
):
    _admit(one_at_a_time, 0, _server("files", "pkg@1.0.0"))

    async def scenario(accept: str) -> bytes:
        async with _gateway(one_at_a_time, monkeypatch) as (gw, connect):
            await _rpc(gw, "tools/list")
            reader, writer = await connect()
            writer.write(_call("slow", s=1, Accept=accept))
            writer.write_eof()
            try:
                return await asyncio.wait_for(reader.read(), 10)
            finally:
                writer.close()

    for accept in ("application/json, text/event-stream", "application/json"):
        assert b"slow is done" in asyncio.run(scenario(accept))


@pytest.mark.parametrize("when", ["after", "while-listing"])
def test_a_tool_the_server_adds_is_listed(one_at_a_time, monkeypatch, when):
    """The server says that its tools changed, also while it is being asked for them."""
    env = {"CHANGES_WHILE_LISTING": "1"} if when == "while-listing" else {}
    _admit(one_at_a_time, 0, _server("files", "pkg@1.0.0", env=env))

    async def scenario() -> tuple[set[str], set[str]]:
        async with _runners(one_at_a_time, monkeypatch, 0):
            gw = gateway.Gateway(one_at_a_time)
            _, first = await _rpc(gw, "tools/list")
            if when == "after":
                await _rpc(gw, "tools/call", {"name": "files__quick", "arguments": {}})
            await asyncio.sleep(0.2)
            _, second = await _rpc(gw, "tools/list")
            before, after = (
                {tool["name"] for tool in reply["result"]["tools"]} for reply in (first, second)
            )
            return before, after

    before, after = asyncio.run(scenario())
    assert after - before == {"files__added"}
