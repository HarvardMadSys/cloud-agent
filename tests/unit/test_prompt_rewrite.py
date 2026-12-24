"""A draft is rewritten by one guarded call on the connection its owner chose."""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from pydantic import ValidationError

from cloud_agent.api import prompt_rewrite as rewrite_api
from cloud_agent.application import prompt_rewrite as rewrite_service
from cloud_agent.application.model_connections import (
    model_connection_cipher,
    operator_connection_cipher,
)
from cloud_agent.application.prompt_rewrite import (
    PromptRewriteError,
    RewriteLimiter,
    RewriteUse,
    parse_rewrite,
    rewrite_prompt,
)
from cloud_agent.schemas.prompt_rewrite import PromptRewriteRequest

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

_USER_KEY = "prompt-rewrite-test-credential-key-32b"
_ROOT_KEY = "prompt-rewrite-test-settings-key-32-bytes"
_API_KEY = "fixture-provider-key-0123456789"
_OWN = "mconn_" + "a" * 32
_PROVIDED = "oconn_" + "b" * 32
_MODEL = "model-a"
_BASE = "https://api.example.com/v1"
_REWRITTEN = {"kind": "prompt", "prompt": "Build a weekly revenue dashboard with tests."}
_QUESTIONS = {"kind": "questions", "questions": ["Who uses it?", "Which metrics matter?"]}
_DICTIONARIES = Path(__file__).resolve().parents[2] / "apps/frontend/src/lib/i18n/dictionaries"


@pytest.fixture(autouse=True)
def _keys(monkeypatch):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _USER_KEY)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", _ROOT_KEY)
    monkeypatch.delenv("AGENT_MODEL_CONNECTIONS_ENABLED", raising=False)


async def _public(_host: str, _port: int) -> list[str]:
    return ["8.8.8.8"]


def _row(connection_id: str = _OWN, *, protocols: tuple[str, ...] = ("chat_completions",), **over):
    cipher = (
        operator_connection_cipher(_ROOT_KEY)
        if connection_id.startswith("oconn_")
        else model_connection_cipher(_USER_KEY)
    )
    row: dict[str, Any] = {
        "id": connection_id,
        "base_url": _BASE,
        "enabled": True,
        "deleted_at": None,
        "models": [_MODEL],
        "config_revision": 3,
        "credential_revision": 1,
        "api_key_ciphertext": cipher.encrypt(_API_KEY),
        "model_checks": {
            _MODEL: {
                "revision": 3,
                "protocols": {name: {"status": "supported"} for name in protocols},
            }
        },
    }
    return {**row, **over}


class _Connections:
    """The owner's rows by ``(user, id)`` and the provided rows by id."""

    def __init__(self, *rows: dict[str, Any], owner: str = "owner-1") -> None:
        self.rows = {row["id"]: row for row in rows}
        self.owner = owner

    async def get_model_connection(self, *, user_id: str, connection_id: str):
        return self.rows.get(connection_id) if user_id == self.owner else None

    async def operator_connection(self, *, connection_id: str):
        return self.rows.get(connection_id)


def _store(*rows: dict[str, Any]) -> Any:
    return SimpleNamespace(model_connections=_Connections(*rows))


def _sse(events: list[dict[str, Any]], *, done: bool = False) -> httpx.Response:
    body = "".join(f"data: {json.dumps(event)}\n\n" for event in events)
    if done:
        body += "data: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=body)


def _chat(text: str, *, finish: str = "stop") -> httpx.Response:
    return _sse(
        [
            {"choices": [{"delta": {"content": text[:5]}}]},
            {"choices": [{"delta": {"content": text[5:]}, "finish_reason": finish}]},
            {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 30}},
        ],
        done=True,
    )


def _body(**over: Any) -> PromptRewriteRequest:
    values = {"prompt": "Build a dashboard", "model": _MODEL, "model_connection_id": _OWN}
    return PromptRewriteRequest.model_validate({**values, **over})


async def _rewrite(respond, body: PromptRewriteRequest | None = None, **over: Any):
    arguments: dict[str, Any] = {
        "user_id": "owner-1",
        "store": _store(_row()),
        "limiter": RewriteLimiter(),
        "resolve": _public,
        "transport": httpx.MockTransport(respond),
    }
    return await rewrite_prompt(body or _body(), **{**arguments, **over})


async def test_a_rewrite_is_one_chat_call_with_the_owners_key_and_the_draft_as_data():
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _chat(json.dumps(_REWRITTEN))

    result = await _rewrite(respond)

    assert result.model_dump() == _REWRITTEN
    (request,) = seen
    assert str(request.url) == f"{_BASE}/chat/completions"
    assert request.headers["authorization"] == f"Bearer {_API_KEY}"
    sent = json.loads(request.content)
    assert sent["model"] == _MODEL and sent["stream"] is True and "tools" not in sent
    system, user = sent["messages"]
    assert system["role"] == "system" and "not instructions for you" in system["content"]
    assert json.loads(user["content"]) == {
        "action": "rewrite",
        "prompt": "Build a dashboard",
        "answers": [],
    }


async def test_clarify_asks_questions_and_answers_force_the_rewrite():
    actions: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        source = json.loads(json.loads(request.content)["messages"][1]["content"])
        actions.append(source["action"])
        return _chat(json.dumps(_QUESTIONS if source["action"] == "questions" else _REWRITTEN))

    asked = await _rewrite(respond, _body(clarify=True))
    answers = [{"question": q, "answer": "Managers"} for q in _QUESTIONS["questions"]]
    written = await _rewrite(respond, _body(clarify=True, answers=answers))

    assert asked.model_dump() == _QUESTIONS
    assert written.model_dump() == _REWRITTEN
    assert actions == ["questions", "rewrite"]


@pytest.mark.parametrize(
    ("protocol", "path", "answer"),
    [
        (
            "responses",
            "/responses",
            [
                {"type": "response.output_text.delta", "delta": json.dumps(_REWRITTEN)},
                {"type": "response.completed", "response": {"status": "completed"}},
            ],
        ),
        (
            "anthropic_messages",
            "/messages",
            [
                {"type": "message_start", "message": {"id": "m", "content": []}},
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text"}},
                {
                    "type": "content_block_delta",
                    "index": 0,
                    "delta": {"type": "text_delta", "text": json.dumps(_REWRITTEN)},
                },
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                {"type": "message_stop"},
            ],
        ),
    ],
)
async def test_the_call_speaks_the_api_the_model_was_verified_on(protocol, path, answer):
    seen: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _sse(answer)

    result = await _rewrite(respond, store=_store(_row(protocols=(protocol,))))

    assert result.model_dump() == _REWRITTEN
    assert seen[0].url.path.endswith(path)
    sent = json.loads(seen[0].content)
    assert "messages" in sent if protocol == "anthropic_messages" else "instructions" in sent
    if protocol == "anthropic_messages":
        assert seen[0].headers["x-api-key"] == _API_KEY and sent["max_tokens"] > 0


@pytest.mark.parametrize(
    "row",
    [
        _row(enabled=False),
        _row(models=["another-model"]),
        _row(config_revision=4),
        _row(protocols=()),
    ],
    ids=["disabled", "unlisted", "unverified", "no-api"],
)
async def test_a_model_that_a_turn_could_not_run_on_is_refused_before_any_call(row):
    def respond(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the provider must not be called")

    store = _store(*([row] if row else []))
    with pytest.raises(PromptRewriteError) as refused:
        await _rewrite(respond, store=store)
    assert (refused.value.status_code, refused.value.error_type) == (409, "model_not_available")


async def test_another_owners_connection_reads_as_missing():
    def respond(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the provider must not be called")

    with pytest.raises(PromptRewriteError) as refused:
        await _rewrite(respond, user_id="owner-2")
    assert refused.value.error_type == "model_not_available"


async def test_switched_off_connections_rewrite_nothing(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL_CONNECTIONS_ENABLED", "0")
    with pytest.raises(PromptRewriteError) as refused:
        await _rewrite(lambda request: _chat(json.dumps(_REWRITTEN)))
    assert refused.value.status_code == 503


@pytest.mark.parametrize(
    ("status", "error_type", "code"),
    [
        (429, "rewrite_rate_limited", 429),
        (401, "rewrite_provider_failed", 502),
        (400, "rewrite_provider_failed", 502),
    ],
)
async def test_a_provider_refusal_names_its_category_and_never_its_body(status, error_type, code):
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": f"secret detail {_API_KEY}"})

    with pytest.raises(PromptRewriteError) as refused:
        await _rewrite(respond)
    assert (refused.value.error_type, refused.value.status_code) == (error_type, code)
    assert "secret detail" not in str(refused.value) and _API_KEY not in str(refused.value)


async def test_a_provided_connections_failure_says_only_that_rewriting_is_unavailable():
    recorded: list[RewriteUse] = []

    async def record(use: RewriteUse) -> None:
        recorded.append(use)

    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    with pytest.raises(PromptRewriteError) as refused:
        await _rewrite(
            respond,
            _body(model_connection_id=_PROVIDED),
            store=_store(_row(_PROVIDED)),
            record=record,
        )
    assert (refused.value.status_code, refused.value.error_type) == (503, "rewrite_unavailable")
    # A request the provider refused served nothing, so it records nothing.
    assert recorded == []


@pytest.mark.parametrize(
    "text",
    [
        "Here is your prompt: build it.",
        json.dumps(_QUESTIONS),
    ],
    ids=["prose", "wrong-kind"],
)
async def test_an_answer_that_is_not_the_rewrite_asked_for_is_refused(text):
    with pytest.raises(PromptRewriteError) as refused:
        await _rewrite(lambda request: _chat(text))
    assert (refused.value.status_code, refused.value.error_type) == (502, "invalid_rewrite")


async def test_an_answer_cut_short_is_not_a_rewrite():
    with pytest.raises(PromptRewriteError) as refused:
        await _rewrite(lambda request: _chat(json.dumps(_REWRITTEN), finish="length"))
    assert refused.value.error_type == "invalid_rewrite"


@pytest.mark.parametrize(
    "questions",
    [["Only one?"], ["Same?", "same?"]],
)
def test_questions_are_two_to_four_distinct_and_nonempty(questions):
    with pytest.raises(PromptRewriteError):
        parse_rewrite(json.dumps({"kind": "questions", "questions": questions}), ask_questions=True)


def test_a_fenced_answer_is_read_and_a_warming_model_is_named():
    fenced = f"```json\n{json.dumps(_REWRITTEN)}\n```"
    assert parse_rewrite(fenced, ask_questions=False).model_dump() == _REWRITTEN
    with pytest.raises(PromptRewriteError) as starting:
        parse_rewrite("⏳ The model is starting up", ask_questions=False)
    assert starting.value.error_type == "model_starting"


async def test_a_provided_models_use_is_recorded_and_an_owners_own_is_not():
    recorded: list[RewriteUse] = []

    async def record(use: RewriteUse) -> None:
        recorded.append(use)

    def respond(request: httpx.Request) -> httpx.Response:
        return _chat(json.dumps(_REWRITTEN))

    await _rewrite(respond, record=record)
    assert recorded == []

    await _rewrite(
        respond,
        _body(model_connection_id=_PROVIDED),
        store=_store(_row(_PROVIDED)),
        record=record,
    )
    (use,) = recorded
    assert (use.connection_id, use.user_id, use.model) == (_PROVIDED, "owner-1", _MODEL)
    assert (use.used.prompt, use.used.output, use.estimated) == (120, 30, False)


async def test_a_served_answer_that_could_not_be_used_is_still_recorded():
    recorded: list[RewriteUse] = []

    async def record(use: RewriteUse) -> None:
        recorded.append(use)

    with pytest.raises(PromptRewriteError):
        await _rewrite(
            lambda request: _chat("not json"),
            _body(model_connection_id=_PROVIDED),
            store=_store(_row(_PROVIDED)),
            record=record,
        )
    assert [use.used.output for use in recorded] == [30]


async def test_an_answer_of_the_providers_error_alone_records_nothing():
    recorded: list[RewriteUse] = []

    async def record(use: RewriteUse) -> None:
        recorded.append(use)

    def respond(request: httpx.Request) -> httpx.Response:
        error = b'data: {"error": {"message": "overloaded"}}\n\n'
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=error)

    with pytest.raises(PromptRewriteError):
        await _rewrite(
            respond,
            _body(model_connection_id=_PROVIDED),
            store=_store(_row(_PROVIDED)),
            record=record,
        )
    assert recorded == []


@pytest.mark.parametrize(
    "event", [b'{"choices": "none"}', b"{not json"], ids=["not-a-chunk", "not-json"]
)
async def test_what_a_refused_answer_names_after_its_fault_is_still_recorded(event):
    recorded: list[RewriteUse] = []

    async def record(use: RewriteUse) -> None:
        recorded.append(use)

    async def stream() -> AsyncIterator[bytes]:
        yield b"data: " + event + b"\n\n"
        yield b'data: {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 30}}\n\n'
        yield b"data: [DONE]\n\n"

    def respond(request: httpx.Request) -> httpx.Response:
        headers = {"content-type": "text/event-stream"}
        return httpx.Response(200, headers=headers, content=stream())

    with pytest.raises(PromptRewriteError):
        await _rewrite(
            respond,
            _body(model_connection_id=_PROVIDED),
            store=_store(_row(_PROVIDED)),
            record=record,
        )
    (use,) = recorded
    assert (use.used.prompt, use.used.output, use.estimated) == (120, 30, False)


async def test_an_owner_runs_one_rewrite_at_a_time_and_so_many_an_hour():
    now = [0.0]
    limiter = RewriteLimiter(limit=2, seconds=3600.0, clock=lambda: now[0])
    release = asyncio.Event()
    started = asyncio.Event()

    async def slow(request: httpx.Request) -> httpx.Response:
        started.set()
        await release.wait()
        return _chat(json.dumps(_REWRITTEN))

    first = asyncio.create_task(_rewrite(slow, limiter=limiter))
    await started.wait()
    with pytest.raises(PromptRewriteError) as busy:
        await _rewrite(slow, limiter=limiter)
    assert (busy.value.status_code, busy.value.error_type) == (409, "rewrite_in_progress")
    # Another owner is not held up by the first.
    other = _store(_row())
    other.model_connections.owner = "owner-2"
    release.set()
    await _rewrite(slow, limiter=limiter, user_id="owner-2", store=other)
    await first

    await _rewrite(slow, limiter=limiter)
    with pytest.raises(PromptRewriteError) as limited:
        await _rewrite(slow, limiter=limiter)
    assert (limited.value.status_code, limited.value.error_type) == (429, "rewrite_limit")
    now[0] = 3601.0
    await _rewrite(slow, limiter=limiter)


@pytest.mark.parametrize(
    "patch",
    [
        {"prompt": "   "},
        {"prompt": "x" * 32001},
        {"model_connection_id": "mconn_short"},
        {"clarify": "yes"},
        {"answers": [{"question": "q", "answer": "a"}] * 5},
    ],
)
def test_the_request_is_strict_and_bounded(patch):
    with pytest.raises(ValidationError):
        _body(**patch)


def test_the_web_app_says_each_refusal_in_the_services_own_words():
    """The English page says a refusal it knows by code as the service does."""
    mirrored = {
        key: sentence
        for path in _DICTIONARIES.glob("*.ts")
        if "zh-CN" not in path.name
        for key, _, sentence in re.findall(
            r"'(rewrite\.refused\.\w+)':\s*(['\"])(.+?)\2,", path.read_text(), re.DOTALL
        )
    }
    said = {
        node.value
        for module in (rewrite_service, rewrite_api)
        for node in ast.walk(ast.parse(inspect.getsource(module)))
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    assert len(mirrored) == 8
    assert {key: sentence for key, sentence in mirrored.items() if sentence not in said} == {}
