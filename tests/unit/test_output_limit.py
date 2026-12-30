"""A provider that refuses the longest answer Claude Code, OpenCode, Kilo or pi asks for.

What the pinned CLIs make of it is in ``tests/external/test_output_limit_cli.py``.
"""

from __future__ import annotations

import gzip
import http.client
import json
import os
import shutil
import subprocess
import sys
import threading
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from tests.support.provider_shapes import provider_shapes
from tests.unit.test_model_passthrough import _post, meter, provider, records, written  # noqa: F401
from tests.unit.test_protocol_translator import (
    _TOKEN,
    _binding,
    _body,
    _call,
    _chunk,
    _path,
    _serve,
    _sse,
    upstream,  # noqa: F401
)

from cloud_agent_host.loopback import model_passthrough
from cloud_agent_host.loopback.model_request_log import decoded_start
from cloud_agent_host.member_setup import mcp_helpers
from cloud_agent_shared.protocol_compat import refusals

_ROOT = Path(__file__).resolve().parents[2]
_SCRIPT = _ROOT / "deploy/sandbox/provider-refusals.ts"
_NAME = (
    "Unsupported parameter: 'max_tokens' is not supported with this model. "
    "Use 'max_completion_tokens' instead."
)
_ANTHROPIC = "max_tokens: 32000 > 8192, which is the maximum allowed number of output tokens for m"
_TOO_LONG = [
    "max_tokens is too large: 32000. This model supports at most 8192 completion tokens, "
    "whereas you provided 32000.",
    "max_completion_tokens is too large: 32000. This model supports at most 8192 completion "
    "tokens, whereas you provided 32000.",
    _ANTHROPIC,
    "Invalid max_tokens value, the valid range of max_tokens is [1, 8192]",
    "<400> InternalError.Algo.InvalidParameter: Range of max_tokens should be [1, 8192]",
    "`max_tokens` must be less than or equal to `8192`, the maximum value for `max_tokens` is "
    "less than the `context_window` for this model",
]
_OTHER = [
    "max_tokens is too small: 0. The minimum is 1.",
    "max_tokens must be greater than thinking.budget_tokens",
    "Range of max_tokens should be [1, 65536]",
    "Unsupported parameter: 'temperature' is not supported with this model.",
    "Rate limit reached: 8192 tokens per minute",
]
_IN_ANTHROPICS_WORDS = _ANTHROPIC.removesuffix("for m") + "for this model"


def _asked(body: dict[str, Any]) -> int:
    return body.get("max_completion_tokens") or body.get("max_tokens") or 0


def _limits(requests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What each request said of the length of its answer."""
    bodies = [r["body"] if isinstance(r["body"], dict) else json.loads(r["body"]) for r in requests]
    fields = ("max_tokens", "max_completion_tokens")
    return [{field: body[field] for field in fields if field in body} for body in bodies]


def _send_error(handler: BaseHTTPRequestHandler, message: Any, status: int = 400) -> None:
    """Refuse with ``message``, or with a whole error answer."""
    error = {"error": {"message": message}} if isinstance(message, str) else message
    data = json.dumps(error).encode()
    handler.send_response(status)
    handler.send_header("content-length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)


# -- What a refusal says ------------------------------------------------------------------


def test_the_longest_answer_is_read_from_each_providers_words() -> None:
    read = {}
    for message in _TOO_LONG:
        answer = json.dumps({"error": {"message": message}}).encode()
        limits = [refusals.longest_answer(answer, asked) for asked in (32000, 8192)]
        read[message] = (*limits, refusals.takes_completion_tokens(answer))
    assert read == dict.fromkeys(_TOO_LONG, (_IN_ANTHROPICS_WORDS, None, False))


def test_another_refusal_names_no_longest_answer() -> None:
    read = {}
    for message in _OTHER:
        answer = json.dumps({"error": {"message": message}}).encode()
        limit = refusals.longest_answer(answer, 32000)
        read[message] = (limit, refusals.takes_completion_tokens(answer))
    assert read == dict.fromkeys(_OTHER, (None, False))


# -- Claude Code on a Chat Completions connection -----------------------------------------


@pytest.fixture
def claude(upstream):  # noqa: F811
    binding = _binding("anthropic_messages")
    server, port = _serve(binding)

    def ask(**changes: Any) -> tuple[int, str]:
        body = _body(binding, **{"max_tokens": 32000, **changes})
        return _call(port, _path(binding), token=_TOKEN, body=body)

    yield ask
    server.shutdown()
    server.server_close()


def _refuse_when(upstream, refusal) -> None:  # noqa: F811
    def respond(handler, body):
        message = refusal(body)
        if message is None:
            upstream.stream(handler, _sse(_chunk("hi"), _chunk(None, "stop")))
        else:
            _send_error(handler, message)

    upstream.respond = respond


def test_a_model_that_takes_only_the_newer_name_answers(upstream, claude) -> None:  # noqa: F811
    _refuse_when(upstream, lambda body: _NAME if "max_tokens" in body else None)
    for _ in range(2):
        status, text = claude()
        assert status == 200 and text.count('"hi"') == 1
    newer = {"max_completion_tokens": 32000}
    # The second message does not ask by the old name again.
    assert _limits(upstream.requests) == [{"max_tokens": 32000}, newer, newer]


def test_claude_code_hears_the_longest_answer_in_its_own_words(upstream, claude) -> None:  # noqa: F811
    _refuse_when(upstream, lambda body: _TOO_LONG[0] if _asked(body) > 8192 else None)
    status, text = claude()
    assert status == 400
    assert json.loads(text)["error"]["message"] == _IN_ANTHROPICS_WORDS
    assert claude(max_tokens=8192)[0] == 200
    assert len(upstream.requests) == 2


def test_a_model_can_refuse_the_name_and_then_the_length(upstream, claude) -> None:  # noqa: F811
    def refusal(body: dict[str, Any]) -> str | None:
        return _NAME if "max_tokens" in body else _TOO_LONG[1] if _asked(body) > 8192 else None

    _refuse_when(upstream, refusal)
    status, text = claude()
    assert status == 400 and "32000 > 8192" in text
    assert claude(max_tokens=8192)[0] == 200


def test_the_newer_name_is_not_kept_when_it_did_not_help(upstream, claude) -> None:  # noqa: F811
    problem = [_NAME]
    _refuse_when(upstream, lambda _body: problem[0] if problem else None)
    assert claude()[0] == 400
    assert len(upstream.requests) == 2
    problem.clear()
    assert claude()[0] == 200
    assert _limits(upstream.requests)[-1] == {"max_tokens": 32000}


def test_another_refusal_is_not_sent_again(upstream, claude) -> None:  # noqa: F811
    _refuse_when(upstream, lambda _body: _OTHER[4])
    status, text = claude()
    assert status == 400 and "answered HTTP 400" in text
    assert _limits(upstream.requests) == [{"max_tokens": 32000}]


def test_a_provider_that_answers_sees_the_same_requests_as_before(upstream, claude) -> None:  # noqa: F811
    expected = {
        "model": "m",
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 32000,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    seen = {}
    for shape, payloads in provider_shapes("Bash").items():
        answer = _sse(*payloads)
        upstream.respond = lambda handler, _body, answer=answer: upstream.stream(handler, answer)
        statuses = [claude()[0] for _ in range(3)]
        seen[shape] = (statuses, [request["body"] for request in upstream.requests])
        upstream.requests.clear()
    assert seen == dict.fromkeys(seen, ([200] * 3, [expected] * 3))


# -- Claude Code on a Messages connection -------------------------------------------------

_MESSAGES = "/provider.example/v1/messages"


def _direct(meter: int, body: bytes = b'{"max_tokens": 32000}', **headers: str):  # noqa: F811
    connection = http.client.HTTPConnection("127.0.0.1", meter, timeout=10)
    return _post(connection, _MESSAGES, body, **headers)


def test_a_direct_refusal_is_reworded_and_nothing_sent_again(meter, provider) -> None:  # noqa: F811
    provider.respond = lambda handler: _send_error(handler, _TOO_LONG[0])
    response, data = _direct(meter)
    assert response.status == 400
    assert json.loads(data)["error"]["message"] == _IN_ANTHROPICS_WORDS
    assert len(provider.requests) == 1


@pytest.mark.parametrize("size", [0, 200_000])
def test_another_direct_refusal_passes_unchanged(meter, provider, size) -> None:  # noqa: F811
    message = _OTHER[3] + "." * size
    provider.respond = lambda handler: _send_error(handler, message, 422)
    response, data = _direct(meter)
    assert response.status == 422
    assert json.loads(data) == {"error": {"message": message}}
    assert len(provider.requests) == 1


def test_a_chunked_direct_refusal_passes_unchanged(meter, provider) -> None:  # noqa: F811
    def respond(handler):
        handler.send_response(400)
        handler.send_header("transfer-encoding", "chunked")
        handler.end_headers()
        for piece in (b'{"error": ', b'"no"}'):
            handler.wfile.write(b"%x\r\n%s\r\n" % (len(piece), piece))
        handler.wfile.write(b"0\r\n\r\n")

    provider.respond = respond
    response, data = _direct(meter)
    assert response.status == 400 and data == b'{"error": "no"}'


def test_a_refusal_that_cannot_be_read_is_asked_for_once_more(meter, provider) -> None:  # noqa: F811
    def respond(handler):
        if handler.headers["accept-encoding"] == "identity":
            _send_error(handler, _TOO_LONG[0])
            return
        handler.send_response(400)
        handler.send_header("content-encoding", "br")
        handler.send_header("content-length", "3")
        handler.end_headers()
        handler.wfile.write(b"\x0b\x01\x80")

    provider.respond = respond
    _, data = _direct(meter, **{"accept-encoding": "gzip, deflate, br, zstd"})
    assert json.loads(data)["error"]["message"] == _IN_ANTHROPICS_WORDS
    assert [r["headers"]["accept-encoding"] for r in provider.requests] == [
        "gzip, deflate, br, zstd",
        "identity",
    ]
    assert provider.requests[0]["body"] == provider.requests[1]["body"]


@pytest.mark.parametrize(
    ("encoding", "wbits", "message"), [("gzip", 31, _TOO_LONG[0]), ("deflate", 15, _OTHER[0])]
)
def test_a_compressed_refusal_is_read_and_not_asked_for_again(
    meter,  # noqa: F811
    provider,  # noqa: F811
    encoding,
    wbits,
    message,
) -> None:
    packer = zlib.compressobj(wbits=wbits)
    data = packer.compress(json.dumps({"error": {"message": message}}).encode()) + packer.flush()

    def respond(handler):
        handler.send_response(400)
        handler.send_header("content-encoding", encoding)
        handler.send_header("content-length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    provider.respond = respond
    response, got = _direct(meter)
    assert len(provider.requests) == 1
    if message in _TOO_LONG:
        assert json.loads(got)["error"]["message"] == _IN_ANTHROPICS_WORDS
    else:
        assert got == data and response.getheader("content-encoding") == encoding


def test_a_refusal_that_unpacks_to_very_much_is_read_only_in_part() -> None:
    data = gzip.compress(b" " * 50_000_000 + json.dumps(_TOO_LONG[0]).encode())
    limit = model_passthrough.MAX_REFUSAL_BYTES
    assert len(decoded_start(data, "gzip", limit)) == limit


# -- OpenCode, Kilo and pi: the script their wrappers load ---------------------------------

_RUN = ["node", "--no-warnings", "--experimental-transform-types", "--input-type=module"]
_HARNESS = """
await import(process.argv[1]);
const [url, bodies] = JSON.parse(process.argv[2]);
const answers = [];
for (const body of bodies) {
  const response = await fetch(url, { method: "POST", body: JSON.stringify(body) });
  answers.push([response.status, await response.text()]);
}
console.log(JSON.stringify(answers));
"""


def _node_reads_typescript() -> bool:
    if shutil.which("node") is None:
        return False
    return subprocess.run([*_RUN, "-e", ""], capture_output=True, timeout=30).returncode == 0


needs_node = pytest.mark.skipif(
    not _node_reads_typescript(), reason="needs a Node.js that reads TypeScript"
)


def _script(
    refusal,
    *bodies: dict[str, Any],
    path: str = "/v1/chat/completions",
    env: dict[str, str] | None = None,
    answer: bytes | list[bytes] = b"ok",
):
    """The answers to ``bodies`` with the script loaded, and what the provider received.

    Of several ``answer`` the last is given again and again.
    """
    streams = [answer] if isinstance(answer, bytes) else list(answer)
    received: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:
            del args

        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            received.append(body)
            if message := refusal(body):
                _send_error(self, message)
                return
            self.send_response(200)
            answer = streams.pop(0) if len(streams) > 1 else streams[0]
            self.send_header("content-length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    try:
        given = json.dumps([f"http://127.0.0.1:{server.server_port}{path}", bodies])
        ran = subprocess.run(
            [*_RUN, "-e", _HARNESS, _SCRIPT.as_uri(), given],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
            env={"PATH": os.environ["PATH"], **(env or {})},
        )
    finally:
        server.shutdown()
        server.server_close()
    return json.loads(ran.stdout), received


_LEVEL = (
    "Function tools with reasoning_effort are not supported for gpt-5.6-sol in "
    "/v1/chat/completions. To use function tools, use /v1/responses or set reasoning_effort "
    "to 'none'."
)
_BY_BUN = {"BUN_INSPECT_PRELOAD": "/provider-refusals.ts"}
_WITH_LEVEL = {"model": "gpt-5.6-sol", "tools": [{"type": "function"}], "reasoning_effort": "low"}


def _refuses_a_level(body: dict[str, Any]) -> str | None:
    return _LEVEL if body.get("tools") and body.get("reasoning_effort") else None


@needs_node
def test_a_level_nobody_chose_is_left_out_beside_tools_once_refused() -> None:
    title = {"model": "gpt-5.6-sol", "reasoning_effort": "low"}
    answers, received = _script(_refuses_a_level, _WITH_LEVEL, _WITH_LEVEL, title, env=_BY_BUN)
    assert answers == [[200, "ok"]] * 3
    without = {name: _WITH_LEVEL[name] for name in ("model", "tools")}
    assert received == [_WITH_LEVEL, without, without, title]


@needs_node
def test_a_model_may_refuse_the_name_and_the_level_and_the_length_in_turn() -> None:
    def refusal(body: dict[str, Any]) -> str | None:
        if "max_tokens" in body:
            return _NAME
        return _refuses_a_level(body) or (_TOO_LONG[1] if _asked(body) > 8192 else None)

    asked = {**_WITH_LEVEL, "max_tokens": 32000}
    answers, received = _script(refusal, asked, asked, env=_BY_BUN)
    assert answers == [[200, "ok"]] * 2
    assert len(received) == 5 and received[-1] == received[-2]


@needs_node
@pytest.mark.parametrize(
    "env",
    [
        {**_BY_BUN, "OPENCODE_GATEWAY_REASONING_EFFORT": "low"},
        {**_BY_BUN, "KILO_GATEWAY_REASONING_EFFORT": "low"},
        {},  # pi, which sends only a level that was chosen
    ],
)
def test_a_chosen_level_stays_refused_with_the_providers_reason(env) -> None:
    [[status, text]], received = _script(_refuses_a_level, _WITH_LEVEL, env=env)
    assert status == 400 and _LEVEL in json.loads(text)["error"]["message"]
    assert received == [_WITH_LEVEL]


@needs_node
def test_a_model_that_never_takes_tools_here_is_refused_with_the_providers_reason() -> None:
    [[status, text]], received = _script(lambda _body: _LEVEL, _WITH_LEVEL, env=_BY_BUN)
    assert status == 400 and _LEVEL in json.loads(text)["error"]["message"]
    assert [body.get("reasoning_effort") for body in received] == ["low", None]


@needs_node
def test_a_shorter_answer_is_asked_for_and_kept_for_the_model() -> None:
    messages = dict(enumerate(_TOO_LONG * 2))
    bodies, expected = [], []
    for at in messages:
        field = "max_tokens" if at < len(_TOO_LONG) else "max_completion_tokens"
        body = {"model": f"{at}", "messages": [], field: 32000}
        shorter = {**body, field: 8192}
        # Another model is still asked for the longer answer.
        other = {**body, "model": "n"}
        bodies += [body, body, other]
        expected += [body, shorter, shorter, other]
    answers, received = _script(
        lambda sent: (
            messages[int(sent["model"])] if sent["model"] != "n" and _asked(sent) > 8192 else None
        ),
        *bodies,
    )
    assert received == expected
    assert answers == [[200, "ok"]] * len(bodies)


@needs_node
def test_the_newer_name_and_a_shorter_answer_can_both_be_needed() -> None:
    def refusal(body: dict[str, Any]) -> str | None:
        return _NAME if "max_tokens" in body else _TOO_LONG[1] if _asked(body) > 8192 else None

    body = {"model": "m", "max_tokens": 32000}
    answers, received = _script(refusal, body, body)
    assert answers == [[200, "ok"]] * 2
    settled = {"model": "m", "max_completion_tokens": 8192}
    assert received == [body, {"model": "m", "max_completion_tokens": 32000}, settled, settled]


@needs_node
def test_the_script_leaves_another_refusal_alone() -> None:
    bodies = [{"model": f"{at}", "max_tokens": 32000} for at in range(len(_OTHER))]
    answers, received = _script(lambda sent: _OTHER[int(sent["model"])], *bodies)
    assert received == bodies
    assert [(status, json.loads(text)["error"]["message"]) for status, text in answers] == [
        (400, message) for message in _OTHER
    ]


@needs_node
def test_a_limit_that_falls_with_every_refusal_ends_the_requests() -> None:
    def refusal(body: dict[str, Any]) -> str:
        return _TOO_LONG[0].replace("8192", str(_asked(body) - 1))

    answers, received = _script(refusal, {"model": "m", "max_tokens": 32000})
    assert answers[0][0] == 400
    assert [_asked(body) for body in received] == [32000, 31999, 31998, 31997]


@needs_node
def test_a_refusal_that_repeats_the_conversation_changes_nothing() -> None:
    errors = [
        {"error": {"message": "Invalid value", "input": _TOO_LONG[0]}},
        {"detail": [{"msg": "Field required", "input": {"content": _TOO_LONG[0]}}]},
        {"error": {"message": f"2 validation errors for Request: {_TOO_LONG[0]}"}},
    ]
    bodies = [{"model": f"{at}", "max_tokens": 32000} for at in range(len(errors))]
    answers, received = _script(lambda sent: errors[int(sent["model"])], *bodies)
    assert received == bodies
    assert [status for status, _text in answers] == [400] * len(errors)
    limits = [refusals.longest_answer(json.dumps(error).encode(), 32000) for error in errors]
    assert limits == [None] * len(errors)


@needs_node
def test_the_reason_is_found_where_providers_and_gateways_put_it() -> None:
    raw = json.dumps({"error": {"message": _TOO_LONG[0]}})
    errors = [
        [{"error": {"message": _TOO_LONG[0]}}],
        {"error": _TOO_LONG[0]},
        {"detail": _TOO_LONG[0]},
        {"error": {"message": "Provider returned error", "metadata": {"raw": _TOO_LONG[0]}}},
        {"error": {"message": "Provider returned error", "metadata": {"raw": raw}}},
    ]
    bodies = [{"model": f"{at}", "max_tokens": 32000} for at in range(len(errors))]
    answers, received = _script(
        lambda sent: errors[int(sent["model"])] if _asked(sent) > 8192 else None, *bodies
    )
    assert received == [sent for body in bodies for sent in (body, {**body, "max_tokens": 8192})]
    assert answers == [[200, "ok"]] * len(errors)
    limits = [refusals.longest_answer(json.dumps(error).encode(), 32000) for error in errors]
    assert limits == [_IN_ANTHROPICS_WORDS] * len(errors)


@needs_node
def test_a_refusal_that_never_ends_ends_the_requests() -> None:
    answers, received = _script(lambda _sent: _NAME, {"model": "m", "max_tokens": 32000})
    assert answers[0][0] == 400 and len(received) == 2


@needs_node
def test_the_script_changes_nothing_that_is_answered_or_no_chat_request() -> None:
    body = {"model": "m", "messages": [], "max_tokens": 32000}
    assert _script(lambda _sent: None, body, body)[1] == [body, body]
    [[status, _]], received = _script(lambda _sent: _NAME, body, path="/v1/other")
    assert status == 400 and received == [body]


@pytest.mark.parametrize("runtime", ["pi", "opencode", "kilo"])
def test_each_wrapper_loads_the_script_where_the_image_has_it(
    runtime, tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(sys, "dont_write_bytecode", True)
    path = _ROOT / f"deploy/sandbox/{runtime}-freeinference"
    module = ModuleType(f"{runtime}_wrapper")
    SourceFileLoader(module.__name__, str(path)).exec_module(module)
    [target] = [h.target for h in mcp_helpers._helpers(runtime) if h.target.endswith(_SCRIPT.name)]
    assert str(module.PROVIDER_REFUSALS) == target
    dockerfile = (_ROOT / "deploy/sandbox/Dockerfile.agent-sandbox").read_text()
    assert f"COPY deploy/sandbox/{_SCRIPT.name} {target}" in dockerfile

    prefix = runtime.upper()
    values = {
        "HOME": str(tmp_path),
        "PATH": "/nowhere",
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "OPENAI_BASE_URL": "http://gateway/v1",
        "OPENAI_API_KEY": "placeholder",
        f"{prefix}_GATEWAY_MODEL": "model",
        f"{prefix}_FREEINFERENCE_CONFIG_DIR": str(tmp_path / "activation"),
        "PI_CODING_AGENT_DIR": str(tmp_path / "pi"),
    }
    ran: list[list[str]] = []
    monkeypatch.setattr(os, "execvp", lambda _file, argv: ran.append(argv))
    monkeypatch.setattr(sys, "argv", ["wrapper"])

    def loads(script: Path) -> bool:
        monkeypatch.setattr(os, "environ", dict(values))
        monkeypatch.setattr(module, "PROVIDER_REFUSALS", type(module.PROVIDER_REFUSALS)(script))
        module.main()
        return str(script) in (*ran[-1], os.environ.get("BUN_INSPECT_PRELOAD"))

    assert loads(_SCRIPT)
    assert not loads(tmp_path / "missing.ts")
    assert "BUN_INSPECT_PRELOAD" not in os.environ and "-e" not in ran[-1]
