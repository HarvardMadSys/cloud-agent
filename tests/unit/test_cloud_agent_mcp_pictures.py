"""The sandbox's gateway passes on no picture that would end a chat for its size."""

from __future__ import annotations

import asyncio
import http.server
import json
import threading
from typing import TYPE_CHECKING, Any

import pytest
from tests.unit.test_cloud_agent_mcp import TOKEN, _admission, _server, gateway, paths as paths

from cloud_agent.mcp import pictures, sandbox_pictures
from cloud_agent.relays.mcp.relay import MAX_RELAY_BODY_BYTES

if TYPE_CHECKING:
    from collections.abc import Iterator

_LARGE = "A" * (gateway.MAX_PICTURE + 4)
_TOO_LARGE_TO_KEEP = "A" * (gateway.MAX_LARGE_PICTURE + 4)
_TOO_LARGE_TO_SEND = "A" * (gateway.MAX_SENT_PICTURE + 4)
_SMALLER = {"data": "c21hbGw=", "mimeType": "image/jpeg", "note": ""}


_NO_HTTP, _CUT_OFF = 1, 2


class _Relay(http.server.HTTPServer):
    """Answers each request with ``answer``: a result, an HTTP status, or a broken reply."""

    def __init__(self) -> None:
        self.answer: dict[str, Any] | int = {"picture": _SMALLER}
        self.asked: list[dict[str, Any]] = []
        super().__init__(("127.0.0.1", 0), _Handler)


class _Handler(http.server.BaseHTTPRequestHandler):
    server: _Relay

    def do_POST(self) -> None:
        assert self.headers["Authorization"] == f"Bearer {TOKEN}"
        self.server.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        answer = self.server.answer
        status = answer if isinstance(answer, int) else 200
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": answer}).encode()
        if answer == _NO_HTTP:
            self.wfile.write(b"no HTTP\r\n\r\n")
            return
        if answer == _CUT_OFF:
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            return
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: Any) -> None:
        pass


@pytest.fixture()
def relay() -> Iterator[_Relay]:
    built = _Relay()
    threading.Thread(
        target=built.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    ).start()
    yield built
    built.shutdown()
    built.server_close()


def _image(data: str) -> dict[str, Any]:
    return {"type": "image", "data": data, "mimeType": "image/png"}


def _call(paths: Any, relay: _Relay | None, monkeypatch: pytest.MonkeyPatch, *content: Any) -> Any:
    """What the CLI reads of a tool's result with this ``content``."""

    async def ran(_paths: Any, _slot: int, request: dict[str, Any], _timeout: float) -> Any:
        assert request["op"] == "call"
        return {"result": {"content": list(content), "isError": False}}

    monkeypatch.setattr(gateway, "ask_runner", ran)
    document = _admission(_server("browser"))
    if relay is not None:
        document["report_url"] = f"http://127.0.0.1:{relay.server_address[1]}/v1/agent/mcp"
    message = {"id": 5, "method": "tools/call", "params": {"name": "browser__screenshot"}}
    admission = gateway.parse_admission(0, document)
    reply = asyncio.run(gateway.Gateway(paths).dispatch(admission, message, TOKEN))
    assert reply["result"]["isError"] is False
    return reply["result"]["content"]


def test_the_gateway_and_the_relay_agree() -> None:
    assert gateway.PICTURE_METHOD == sandbox_pictures.METHOD
    assert gateway.MAX_PICTURE == pictures.MAX_PICTURE_BYTES
    assert gateway.PICTURE_TIMEOUT_S > pictures._ANSWER_DEADLINE_S
    request = {"jsonrpc": "2.0", "id": 1, "method": gateway.PICTURE_METHOD, "params": {"data": ""}}
    assert gateway.MAX_SENT_PICTURE + len(json.dumps(request)) <= MAX_RELAY_BODY_BYTES
    # Every CLI waits 26 minutes for a tool.
    assert gateway.CALL_TIMEOUT_S + gateway.PICTURES_TIMEOUT_S < 26 * 60


def test_a_large_picture_is_made_smaller_by_the_relay(paths, relay, monkeypatch) -> None:
    text = {"type": "text", "text": "x" * len(_LARGE)}
    small = _image("AAAA")
    relay.answer = {"picture": {**_SMALLER, "note": "This picture was reduced."}}
    assert _call(paths, relay, monkeypatch, text, _image(_LARGE), small) == [
        text,
        {"type": "image", "data": _SMALLER["data"], "mimeType": "image/jpeg"},
        {"type": "text", "text": "This picture was reduced."},
        small,
    ]
    (asked,) = relay.asked
    assert (asked["method"], asked["params"]) == (gateway.PICTURE_METHOD, {"data": _LARGE})


@pytest.mark.parametrize(
    "answer", [{"picture": None}, {"picture": {"data": 1}}, {}, 429, 404, _NO_HTTP, _CUT_OFF]
)
def test_a_picture_the_relay_cannot_make_smaller_is_kept_only_up_to_a_size(
    paths, relay, monkeypatch, answer
) -> None:
    relay.answer = answer
    kept, left_out = _call(paths, relay, monkeypatch, _image(_LARGE), _image(_TOO_LARGE_TO_KEEP))
    assert kept == _image(_LARGE)
    assert left_out == {"type": "text", "text": gateway.PICTURE_LEFT_OUT}


def test_a_picture_the_relay_would_not_read_is_not_sent(paths, relay, monkeypatch) -> None:
    (left_out,) = _call(paths, relay, monkeypatch, _image(_TOO_LARGE_TO_SEND))
    assert left_out == {"type": "text", "text": gateway.PICTURE_LEFT_OUT}
    assert not relay.asked


@pytest.mark.parametrize("size", [100_000, gateway.MAX_PICTURE, gateway.MAX_PICTURE + 4])
def test_the_pictures_of_one_result_have_a_limit_together(paths, relay, monkeypatch, size) -> None:
    """Many small pictures end a chat as a few large ones do."""
    relay.answer = {"picture": {**_SMALLER, "data": "B" * gateway.MAX_PICTURE}}
    text = {"type": "text", "text": "done"}
    pictures_sent = [_image("A" * size)] * 60
    parts = _call(paths, relay, monkeypatch, *pictures_sent, text)
    kept = [part for part in parts if part["type"] == "image"]
    fit = gateway.MAX_PICTURES // min(size, gateway.MAX_PICTURE)
    assert parts[: len(kept)] == kept and len(kept) == fit
    left_out = {"type": "text", "text": gateway.TOO_MANY_PICTURES}
    assert parts[len(kept) :] == [left_out] * (60 - fit) + [text]
    assert len(relay.asked) == (fit if size > gateway.MAX_PICTURE else 0)


def test_without_a_relay_only_the_size_decides(paths, monkeypatch) -> None:
    kept, left_out = _call(paths, None, monkeypatch, _image(_LARGE), _image(_TOO_LARGE_TO_KEEP))
    assert kept == _image(_LARGE)
    assert left_out["type"] == "text"


def test_the_pictures_of_one_result_share_a_time(paths, relay, monkeypatch) -> None:
    """A CLI waits for a tool only so long, and has the rest of the result at once."""
    monkeypatch.setattr(gateway, "PICTURES_TIMEOUT_S", 0)
    assert _call(paths, relay, monkeypatch, _image(_LARGE)) == [_image(_LARGE)]
    assert not relay.asked
