"""What an owner may store as a model connection, when a turn may use it, and how it is checked."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import httpx
import pytest

from cloud_agent.application import model_connection_check, model_connection_save
from cloud_agent.application.model_connection_check import (
    CheckStop,
    check_connection,
    discover_models,
    guard_base_url,
)
from cloud_agent.domain.model_connections import (
    ModelConnectionInvalid,
    ModelConnectionUnusable,
    clean_base_url,
    clean_models,
    clean_name,
    require_usable,
    verified_protocols,
)

_KEY = "sk-check-secret-9876543210"
_BASE = "https://models.example/v1"


@pytest.fixture(autouse=True)
def pauses(monkeypatch) -> list[float]:
    """The waits a check makes before asking a rate-limiting provider again, not waited."""
    waited: list[float] = []
    clock = [1000.0]

    async def pause(seconds: float) -> None:
        waited.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(model_connection_check, "_pause", pause)
    monkeypatch.setattr(model_connection_check, "_now", lambda: clock[0])
    return waited


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  https://API.Example.com/v1beta/openai/ ", "https://api.example.com/v1beta/openai"),
        ("https://openrouter.ai:443/api/v1", "https://openrouter.ai/api/v1"),
    ],
)
def test_a_base_url_is_kept_as_its_provider_spells_it(raw, expected):
    assert clean_base_url(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "http://api.example.com/v1",
        "https://api.example.com:8443/v1",
        "https://user:key@api.example.com/v1",
        "https://api.example.com/v1?key=abc",
        "https://api.example.com/v1#frag",
        "https://[2001:db8::1]/v1",
        "https://api.example.com/v 1",
        "",
    ],
)
def test_a_base_url_a_sandbox_could_not_reach_safely_is_refused(raw):
    with pytest.raises(ModelConnectionInvalid):
        clean_base_url(raw)


def test_names_and_models_are_normalized_and_bounded():
    assert clean_name("  My   OpenAI ") == "My OpenAI"
    assert clean_models([" gpt-4.1 ", "", "openai/gpt-4.1", "gpt-4.1"]) == [
        "gpt-4.1",
        "openai/gpt-4.1",
    ]
    assert len(clean_models([f"m{i}" for i in range(16)])) == 16
    # Sixteen at most: a new key or Base URL re-verifies every model in one save.
    for bad in ([], ["bad model"], ["x" * 201], [f"m{i}" for i in range(17)]):
        with pytest.raises(ModelConnectionInvalid):
            clean_models(bad)


def _facts(protocols: list[str]) -> dict[str, Any]:
    """A verification that found exactly ``protocols`` working."""
    return {
        "checked_at": "2026-10-28T00:00:00+00:00",
        "protocols": {
            protocol: {"status": "supported", "category": "supported", "http_status": None}
            for protocol in protocols
        },
    }


def _row(protocols: tuple[str, ...] | list[str] = ("chat_completions",), **changes: Any):
    """A saved connection whose every model was verified with ``protocols`` working."""
    row: dict[str, Any] = {
        "enabled": True,
        "deleted_at": None,
        "models": ["gpt-4.1"],
        "config_revision": 1,
    }
    row.update(changes)
    row.setdefault(
        "model_checks",
        {model: {**_facts(list(protocols)), "revision": 1} for model in row["models"]},
    )
    return row


@pytest.mark.parametrize(
    ("row", "runtime", "model", "effort", "reason"),
    [
        (None, "opencode", "gpt-4.1", None, "not_found"),
        (_row(deleted_at="now", enabled=False), "opencode", "gpt-4.1", None, "deleted"),
        (_row(enabled=False), "opencode", "gpt-4.1", None, "disabled"),
        # Nothing is translated except onto Chat Completions: a Messages-only
        # or Responses-only connection serves no Chat agent, and no other client.
        (
            _row(protocols=["responses"]),
            "claude-code",
            "gpt-4.1",
            None,
            "protocol_unsupported",
        ),
        (
            _row(protocols=["anthropic_messages"]),
            "opencode",
            "gpt-4.1",
            None,
            "protocol_unsupported",
        ),
        (_row(), "claude-desktop", "gpt-4.1", None, "runtime_unsupported"),
        (_row(), "codex", "gpt-4.1", "high", "effort_unknown"),
        (_row(), "opencode", "gpt-4o", None, "model_not_listed"),
    ],
)
def test_every_unusable_pairing_is_refused_with_its_reason(row, runtime, model, effort, reason):
    with pytest.raises(ModelConnectionUnusable) as refused:
        require_usable(row, runtime=runtime, model=model, reasoning_effort=effort)
    assert refused.value.reason == reason


def _plan(row, runtime, model="gpt-4.1"):
    plan = require_usable(row, runtime=runtime, model=model)
    return (plan.client_protocol, plan.upstream_protocol, plan.mode)


def test_a_usable_pairing_names_its_plan_native_first():
    both = _row(protocols=["chat_completions", "responses"])
    assert _plan(both, "pi") == ("chat_completions", "chat_completions", "direct")
    # Responses is offered, so Codex never goes through the helper here.
    assert _plan(both, "codex") == ("responses", "responses", "direct")
    messages = _row(protocols=["anthropic_messages"], models=["claude-sonnet-4-5"])
    assert _plan(messages, "claude-code", "claude-sonnet-4-5") == (
        "anthropic_messages",
        "anthropic_messages",
        "direct",
    )
    every = _row(protocols=["chat_completions", "responses", "anthropic_messages"])
    assert {_plan(every, r)[2] for r in ("pi", "codex", "claude-code")} == {"direct"}
    # With no declaration read for the model, only Auto runs: unknown, not unsupported.
    with pytest.raises(ModelConnectionUnusable) as refused:
        require_usable(
            messages, runtime="claude-code", model="claude-sonnet-4-5", reasoning_effort="high"
        )
    assert refused.value.reason == "effort_unknown"


def test_codex_and_claude_code_run_on_a_chat_only_connection_through_the_helper():
    chat = _row()
    assert _plan(chat, "codex") == ("responses", "chat_completions", "translated")
    assert _plan(chat, "claude-code") == ("anthropic_messages", "chat_completions", "translated")
    # The stored facts still say only what the upstream offers.
    assert verified_protocols(chat, "gpt-4.1") == ["chat_completions"]
    # Undeclared on a translated plan too: only Auto runs.
    with pytest.raises(ModelConnectionUnusable) as refused:
        require_usable(chat, runtime="claude-code", model="gpt-4.1", reasoning_effort="high")
    assert refused.value.reason == "effort_unknown"


def _resolver(*addresses: str):
    async def resolve(host: str, port: int) -> list[str]:
        del host, port
        return list(addresses)

    return resolve


@pytest.mark.parametrize(
    "addresses",
    [
        ("169.254.169.254",),
        ("93.184.216.34", "192.168.1.10"),
        ("::ffff:127.0.0.1",),
        ("2606:4700::1111",),
    ],
)
async def test_an_address_that_is_not_only_public_ipv4_is_never_dialled(addresses):
    with pytest.raises(CheckStop) as stop:
        await guard_base_url(_BASE, resolve=_resolver(*addresses))
    assert stop.value.category == "blocked_address"


async def test_a_deployments_protected_ranges_are_refused_too(monkeypatch):
    monkeypatch.setenv("AGENT_EGRESS_PROTECTED_CIDRS", "93.184.216.0/24")
    with pytest.raises(CheckStop):
        await guard_base_url(_BASE, resolve=_resolver("93.184.216.34"))


def _sse(*events: dict[str, Any], done: bool = True) -> bytes:
    lines = [f"data: {json.dumps(event)}\n\n" for event in events]
    if done:
        lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def _stream(body: bytes, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=body, headers={"content-type": "text/event-stream"})


class _Upstream:
    """Answers each request in turn and remembers what it was sent."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def nonce(self) -> str:
        body = json.loads(self.requests[0].content)
        prompt = (body.get("messages") or body.get("input"))[0]["content"]
        match = re.search(r"check-[0-9a-f]+", prompt)
        assert match is not None
        return match.group()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0)
        return answer(self.nonce()) if callable(answer) else answer

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


async def _check(upstream: _Upstream, protocol: str = "chat_completions") -> dict[str, Any]:
    result = await check_connection(
        base_url=_BASE,
        api_key=_KEY,
        protocol=protocol,
        model="gpt-4.1",
        resolve=_resolver("93.184.216.34"),
        transport=upstream.transport(),
    )
    return {"status": result.status, "category": result.category, "http_status": result.http_status}


def _chat_tool_call(nonce: str) -> httpx.Response:
    arguments = json.dumps({"value": nonce})
    return _stream(
        _sse(
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {"index": 0, "id": "call_1", "function": {"name": "cloud_"}}
                            ]
                        }
                    }
                ]
            },
            {
                "choices": [
                    {
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "function": {"name": "agent_check", "arguments": arguments},
                                }
                            ]
                        }
                    }
                ]
            },
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        )
    )


def _chat_answer(nonce: str) -> httpx.Response:
    return _stream(
        _sse(
            {"choices": [{"delta": {"content": f"The result is {nonce}."}}]},
            {"choices": [{"delta": {}, "finish_reason": "stop"}]},
        )
    )


async def test_a_streamed_tool_call_round_trip_is_supported_and_carries_the_result_back():
    upstream = _Upstream(_chat_tool_call, _chat_answer)
    result = await _check(upstream)

    assert result["status"] == "supported"
    first, second = (json.loads(request.content) for request in upstream.requests)
    assert all(str(r.url) == f"{_BASE}/chat/completions" for r in upstream.requests)
    assert all(r.headers["authorization"] == f"Bearer {_KEY}" for r in upstream.requests)
    assert first["stream"] is True and first["tools"][0]["function"]["name"] == "cloud_agent_check"
    tool_message = second["messages"][2]
    assert tool_message["role"] == "tool" and tool_message["tool_call_id"] == "call_1"
    assert tool_message["content"] == upstream.nonce()
    assert second["messages"][1]["tool_calls"][0]["function"]["name"] == "cloud_agent_check"


async def test_the_responses_protocol_is_checked_with_its_own_events():
    def call(nonce: str) -> httpx.Response:
        item = {
            "type": "function_call",
            "id": "fc_item",
            "call_id": "fc_1",
            "name": "cloud_agent_check",
            "arguments": json.dumps({"value": nonce}),
        }
        return _stream(
            _sse(
                {"type": "response.output_item.done", "item": item},
                {"type": "response.completed", "response": {"status": "completed"}},
                done=False,
            )
        )

    def answer(nonce: str) -> httpx.Response:
        return _stream(
            _sse(
                {"type": "response.output_text.delta", "delta": nonce},
                {"type": "response.completed", "response": {"status": "completed"}},
                done=False,
            )
        )

    upstream = _Upstream(call, answer)
    result = await _check(upstream, protocol="responses")

    assert result["status"] == "supported"
    assert str(upstream.requests[0].url) == f"{_BASE}/responses"
    second = json.loads(upstream.requests[1].content)
    assert second["input"][1]["id"] == "fc_item", "the call item goes back as it came"
    output = second["input"][2]
    assert output == {"type": "function_call_output", "call_id": "fc_1", "output": upstream.nonce()}


@pytest.mark.parametrize(
    ("answers", "status", "category"),
    [
        ([httpx.Response(401, json={"error": f"bad key {_KEY}"})], "failed", "auth"),
        ([httpx.Response(503, text=f"upstream said {_KEY}")], "failed", "upstream_error"),
        ([httpx.Response(404, text="no such model")], "unsupported", "endpoint_missing"),
        ([httpx.Response(400, text="tools unsupported")], "unsupported", "request_rejected"),
        (
            [
                httpx.Response(
                    400,
                    json={
                        "error": {
                            "message": "Function tools with reasoning_effort are not supported "
                            "for gpt-6-sol in /v1/chat/completions. To use function tools, use "
                            "/v1/responses or set reasoning_effort to 'none'."
                        }
                    },
                )
            ],
            "unsupported",
            "tools_need_responses",
        ),
        ([httpx.Response(200, json={"choices": []})], "unsupported", "not_streaming"),
        (
            [
                _stream(
                    _sse(
                        {"choices": [{"delta": {"content": "hi"}}]},
                        {"choices": [{"delta": {}, "finish_reason": "stop"}]},
                    )
                )
            ],
            "unsupported",
            "no_tool_call",
        ),
        (
            [
                _chat_tool_call,
                _stream(
                    _sse(
                        {"choices": [{"delta": {"content": "done"}}]},
                        {"choices": [{"delta": {}, "finish_reason": "stop"}]},
                    )
                ),
            ],
            "unsupported",
            "no_final_answer",
        ),
        (
            [_stream(_sse({"choices": [{"delta": {"content": "hi"}}]}, done=False))],
            "failed",
            "incomplete_stream",
        ),
        (
            [_stream(_sse({"error": {"message": f"key {_KEY} is over quota"}}))],
            "failed",
            "stream_error",
        ),
    ],
)
async def test_failures_and_unsupported_providers_are_told_apart_and_never_echoed(
    answers, status, category
):
    result = await _check(_Upstream(*answers))

    assert (result["status"], result["category"]) == (status, category)
    assert _KEY not in json.dumps(result)


async def test_a_rate_limited_request_is_asked_again_after_the_wait_the_provider_names(pauses):
    # A key minted moments ago is often limited for a few seconds only (#1685).
    upstream = _Upstream(
        httpx.Response(429, headers={"retry-after": "3"}, text="slow down"),
        _chat_tool_call,
        _chat_answer,
    )
    result = await _check(upstream)

    assert result["status"] == "supported", result
    assert len(upstream.requests) == 3
    assert upstream.requests[0].content == upstream.requests[1].content
    assert (
        len(pauses) == 1 and 3.0 <= pauses[0] <= 3.0 + model_connection_check._RATE_LIMIT_JITTER_S
    )


async def test_the_tool_result_request_is_asked_again_too_with_a_doubling_back_off(pauses):
    upstream = _Upstream(
        _chat_tool_call,
        httpx.Response(429, text="slow down"),
        httpx.Response(429, text="slow down"),
        _chat_answer,
    )
    result = await _check(upstream)

    assert result["status"] == "supported", result
    assert len(upstream.requests) == 4
    jitter = model_connection_check._RATE_LIMIT_JITTER_S
    assert 2.0 <= pauses[0] <= 2.0 + jitter and 4.0 <= pauses[1] <= 4.0 + jitter


async def test_a_rate_limit_that_persists_is_kept_after_two_repeats(pauses):
    upstream = _Upstream(*(httpx.Response(429, text="slow down") for _ in range(4)))
    result = await _check(upstream)

    assert (result["status"], result["category"], result["http_status"]) == (
        "failed",
        "rate_limited",
        429,
    )
    assert len(upstream.requests) == 3 and len(pauses) == 2


@pytest.mark.parametrize(
    "answer",
    [
        # Longer than a check waits: asking again would only spend the quota.
        httpx.Response(429, headers={"retry-after": "120"}, text="slow down"),
        # Only a rate limit is asked again, whatever else names a wait.
        httpx.Response(503, headers={"retry-after": "1"}, text="busy"),
    ],
)
async def test_a_refusal_the_check_cannot_wait_out_is_not_asked_again(answer, pauses):
    upstream = _Upstream(answer, _chat_tool_call, _chat_answer)
    result = await _check(upstream)

    assert result["status"] == "failed" and len(upstream.requests) == 1 and pauses == []


async def test_one_check_waits_out_rate_limits_only_within_its_budget(pauses):
    # A save has a deadline; a provider asking for long waits again and again
    # leaves the check rate limited rather than spending the save's time.
    nine = httpx.Response(429, headers={"retry-after": "9"}, text="slow down")
    upstream = _Upstream(nine, _chat_tool_call, nine, _chat_answer)
    result = await _check(upstream)

    assert (result["status"], result["category"]) == ("failed", "rate_limited")
    assert len(upstream.requests) == 3 and len(pauses) == 1
    assert sum(pauses) <= model_connection_check._RATE_LIMIT_WAIT_BUDGET_S


async def test_a_wait_with_its_random_part_stays_within_the_longest_wait(pauses):
    upstream = _Upstream(
        httpx.Response(429, headers={"retry-after": "10"}, text="slow down"),
        _chat_tool_call,
        _chat_answer,
    )
    result = await _check(upstream)

    assert result["status"] == "supported", result
    assert pauses == [model_connection_check._MAX_RATE_LIMIT_WAIT_S]


async def test_a_rate_limit_holds_the_other_requests_of_the_save(pauses):
    # One check's 429 is the provider's limit for the whole save: the other
    # checks wait it out too instead of each running into it (#1685).
    pace = model_connection_check._Pace()
    assert pace.rate_limited(3.0)
    upstream = _Upstream(_chat_tool_call, _chat_answer)
    result = await check_connection(
        base_url=_BASE,
        api_key=_KEY,
        protocol="chat_completions",
        model="gpt-4.1",
        resolve=_resolver("93.184.216.34"),
        transport=upstream.transport(),
        pace=pace,
    )

    assert result.status == "supported" and len(upstream.requests) == 2
    jitter = model_connection_check._RATE_LIMIT_JITTER_S
    assert len(pauses) == 1 and 3.0 <= pauses[0] <= 3.0 + jitter


async def test_a_save_holds_its_requests_only_within_its_own_budget(pauses):
    pace = model_connection_check._Pace()
    budget = model_connection_check._SAVE_RATE_LIMIT_WAIT_S
    held = 0.0
    while held + 10.0 <= budget:
        assert pace.rate_limited(10.0)
        # Holds that overlap cost the save only the time they add.
        assert pace.rate_limited(4.0)
        await pace.ready()
        held += 10.0
    assert not pace.rate_limited(10.0)

    # A check whose repeat the save cannot hold for keeps its rate limit.
    upstream = _Upstream(
        httpx.Response(429, headers={"retry-after": "10"}, text="slow down"),
        _chat_tool_call,
        _chat_answer,
    )
    result = await check_connection(
        base_url=_BASE,
        api_key=_KEY,
        protocol="chat_completions",
        model="gpt-4.1",
        resolve=_resolver("93.184.216.34"),
        transport=upstream.transport(),
        pace=pace,
    )
    assert (result.status, result.category) == ("failed", "rate_limited")
    assert len(upstream.requests) == 1


async def test_a_rate_limited_save_verifies_fewer_models_at_a_time(monkeypatch):
    running = 0
    peak = 0

    async def verify(*, model: str, pace: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        if model == "m0":
            # The provider rate limits the save's first model, past repeating.
            pace.rate_limited(None)
        await asyncio.sleep(0.01)
        running -= 1
        return {"checked_at": "", "protocols": {}}

    monkeypatch.setattr(model_connection_check, "verify_model", verify)
    models = [f"m{i}" for i in range(8)]
    results = await model_connection_check.verify_models(
        base_url=_BASE, api_key=_KEY, models=models
    )

    assert list(results) == models
    assert peak == model_connection_check._FEWEST_MODELS_AT_ONCE == 2


@pytest.mark.parametrize(
    ("limited", "peak_expected"), [(False, 8), (True, 2)], ids=["taken", "rate-limited"]
)
async def test_a_save_verifies_more_models_once_the_provider_takes_the_first(
    monkeypatch, limited, peak_expected
):
    """While the first models' answers still run; never after a rate limit."""
    running = 0
    peak = 0
    started: list[str] = []

    async def verify(*, model: str, pace: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal running, peak
        running += 1
        started.append(model)
        if limited and model == "m0":
            pace.rate_limited(None)
        await asyncio.sleep(0)
        await pace.accepted()
        await asyncio.sleep(0.02)
        if len(started) > 4:
            peak = max(peak, running)
        running -= 1
        return {"checked_at": "", "protocols": {}}

    monkeypatch.setattr(model_connection_check, "verify_model", verify)
    models = [f"m{i}" for i in range(16)]
    results = await model_connection_check.verify_models(
        base_url=_BASE, api_key=_KEY, models=models
    )

    assert list(results) == models
    assert peak == peak_expected
    assert model_connection_check.MOST_MODELS_AT_ONCE == 8


class _VirtualClockLoop(asyncio.SelectorEventLoop):
    """An event loop whose waits take no real time, so a check may last as long as a real one."""

    def __init__(self) -> None:
        super().__init__()
        self._virtual = 0.0
        select = self._selector.select

        def skip(timeout: float | None = None) -> Any:
            self._virtual += timeout or 0.0
            return select(0)

        self._selector.select = skip

    def time(self) -> float:
        return self._virtual


def _save(
    monkeypatch,
    *,
    models: int = 16,
    request_s: float,
    places: int = 1000,
    a_minute: int = 1000,
    report: Any = None,
) -> tuple[list[str], float]:
    """Each API's outcome and the seconds a save took, from a provider with these limits."""
    busy = 0
    sent: list[float] = []

    async def stream(*args: Any, accepted: Any, **kwargs: Any) -> None:
        nonlocal busy
        now = asyncio.get_running_loop().time()
        if busy >= places or sum(at > now - 60 for at in sent) >= a_minute:
            raise CheckStop("rate_limited", http_status=429)
        sent.append(now)
        busy += 1
        try:
            await accepted()
            await asyncio.sleep(request_s)
        finally:
            busy -= 1

    async def check(*, protocol: str, pace: Any, **kwargs: Any) -> Any:
        budget = model_connection_check._WaitBudget()
        try:
            for _ in range(2):
                await model_connection_check._stream_retrying(
                    None, "", "", {}, None, budget=budget, pace=pace
                )
        except CheckStop as stop:
            return model_connection_check.CheckResult(protocol, stop.category, stop.http_status)
        return model_connection_check.CheckResult(protocol, "supported")

    monkeypatch.setattr(model_connection_check, "_stream", stream)
    # In place of the module's instant pauses and their clock: waits here take the loop's time.
    monkeypatch.setattr(model_connection_check, "_pause", asyncio.sleep)
    monkeypatch.setattr(model_connection_check, "_now", lambda: asyncio.get_running_loop().time())
    monkeypatch.setattr(model_connection_check, "check_connection", check)

    async def save() -> tuple[list[str], float]:
        results = await model_connection_check.verify_models(
            base_url=_BASE, api_key=_KEY, models=[f"m{i}" for i in range(models)], report=report
        )
        found = [
            api["category"] for facts in results.values() for api in facts["protocols"].values()
        ]
        return found, asyncio.get_running_loop().time()

    with asyncio.Runner(loop_factory=_VirtualClockLoop) as runner:
        return runner.run(save())


@pytest.mark.parametrize("request_s", [5.0, 25.0])
@pytest.mark.parametrize("places", [12, 15, 21])
def test_a_cap_on_concurrent_requests_costs_a_save_nothing(monkeypatch, places, request_s):
    """It serves the four models a save starts with; going on to eight neither loses an API nor
    makes a slow provider's save outlast its limit."""
    found, seconds = _save(monkeypatch, places=places, request_s=request_s)
    assert found == ["supported"] * 48
    # Four rounds of four models, two requests each, as if it had never tried eight.
    assert seconds == pytest.approx(8 * request_s, abs=1.0)
    assert seconds < model_connection_save.SAVE_TIMEOUT_S


def test_a_provider_that_takes_eight_models_halves_the_save(monkeypatch):
    found, seconds = _save(monkeypatch, places=24, request_s=5.0)
    assert found == ["supported"] * 48
    assert seconds == pytest.approx(20.0, abs=1.0)


def test_a_limit_a_minute_is_asked_again_after_that_minute(monkeypatch):
    found, seconds = _save(monkeypatch, a_minute=60, request_s=5.0)
    assert found == ["supported"] * 48
    assert 60 < seconds < model_connection_check._REPEAT_BY_S


def test_checks_with_no_time_left_to_repeat_keep_their_rate_limit(monkeypatch):
    monkeypatch.setattr(model_connection_check, "_REPEAT_BY_S", 0.0)
    found, _ = _save(monkeypatch, a_minute=60, request_s=5.0)
    assert set(found) == {"supported", "rate_limited"}


def _changes(reports: list[dict[str, Any]], model: str) -> list[str]:
    """The states ``model`` went through, each named once as it began."""
    states = [
        entry["state"] for data in reports for entry in data["models"] if entry["model"] == model
    ]
    return [state for i, state in enumerate(states) if i == 0 or state != states[i - 1]]


def test_a_model_put_back_in_the_queue_is_reported_waiting_again(monkeypatch):
    reports: list[dict[str, Any]] = []
    _save(monkeypatch, places=12, request_s=5.0, report=reports.append)

    assert _changes(reports, "m0") == ["waiting", "checking", "checked"]
    assert _changes(reports, "m7") == ["waiting", "checking", "waiting", "checking", "checked"]


@pytest.mark.parametrize("repeat_by_s", [180.0, 65.0, 0.0])
def test_the_count_of_checked_models_never_goes_back(monkeypatch, repeat_by_s):
    """A model whose check is repeated is not checked until no repeat is left."""
    monkeypatch.setattr(model_connection_check, "_REPEAT_BY_S", repeat_by_s)
    reports: list[dict[str, Any]] = []
    _save(monkeypatch, a_minute=60, request_s=5.0, report=reports.append)

    checked = [sum(entry["state"] == "checked" for entry in r["models"]) for r in reports]
    assert checked == sorted(checked)
    assert (checked[0], checked[-1]) == (0, 16)
    # With time to repeat, some models are asked again.
    asked_again = [
        m for m in (f"m{i}" for i in range(16)) if _changes(reports, m)[2:4] != ["checked"]
    ]
    assert asked_again


async def test_the_newest_models_are_put_back_and_run_again(monkeypatch):
    """The first rate limit past four models costs the oldest four nothing; one after it does."""
    starts: list[str] = []
    finished: list[str] = []
    paces: list[Any] = []
    go = asyncio.Event()

    async def verify(*, model: str, pace: Any, **kwargs: Any) -> dict[str, Any]:
        starts.append(model)
        paces.append(pace)
        await pace.accepted()
        await go.wait()
        finished.append(model)
        return {"checked_at": "", "protocols": {}}

    monkeypatch.setattr(model_connection_check, "verify_model", verify)
    models = [f"m{i}" for i in range(8)]
    save = asyncio.create_task(
        model_connection_check.verify_models(base_url=_BASE, api_key=_KEY, models=models)
    )
    while len(starts) < 8:
        await asyncio.sleep(0)
    pace = paces[0]
    pace.rate_limited(None)
    # What the put-back models had asked may still be refused.
    pace.rate_limited(None)
    assert pace.models_at_once == model_connection_check.VERIFY_CONCURRENCY
    monkeypatch.setattr(model_connection_check, "_PUT_BACK_SETTLES_S", 0.0)
    pace.rate_limited(None)
    assert pace.models_at_once == model_connection_check._FEWEST_MODELS_AT_ONCE
    go.set()

    assert list(await save) == models
    assert finished[:4] == models[:4]
    assert sorted(starts) == sorted([*models, *models[4:]])


async def test_a_cancelled_save_does_not_start_a_model_it_put_back(monkeypatch):
    starts: list[str] = []
    paces: list[Any] = []

    async def verify(*, model: str, pace: Any, **kwargs: Any) -> dict[str, Any]:
        starts.append(model)
        paces.append(pace)
        await pace.accepted()
        await asyncio.Event().wait()
        raise AssertionError

    monkeypatch.setattr(model_connection_check, "verify_model", verify)
    save = asyncio.create_task(
        model_connection_check.verify_models(
            base_url=_BASE, api_key=_KEY, models=[f"m{i}" for i in range(8)]
        )
    )
    while len(starts) < 8:
        await asyncio.sleep(0)
    paces[0].rate_limited(None)
    save.cancel()
    with pytest.raises(asyncio.CancelledError):
        await save
    assert len(starts) == 8 and not paces[0]._running


async def test_only_an_answer_the_provider_begins_counts_as_taken():
    pace = model_connection_check._Pace()
    for upstream in (_Upstream(httpx.Response(404)), _Upstream(_chat_tool_call, _chat_answer)):
        await check_connection(
            base_url=_BASE,
            api_key=_KEY,
            protocol="chat_completions",
            model="gpt-4.1",
            resolve=_resolver("93.184.216.34"),
            transport=upstream.transport(),
            pace=pace,
        )
    assert pace._accepted == 2


@pytest.mark.parametrize(
    ("header", "seconds"),
    [
        ("7", 7.0),
        (" 0 ", 0.0),
        ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0),
        ("soon", None),
        # A digit outside ASCII is a digit to str.isdigit but not to float().
        ("\u00b2".encode("latin-1"), None),
        ("-1", None),
        ("", None),
    ],
)
def test_retry_after_is_read_as_seconds_or_a_date(header, seconds):
    response = httpx.Response(429, headers={"retry-after": header})
    assert model_connection_check._retry_after(response) == seconds


async def test_a_redirect_is_reported_and_never_followed_with_the_key():
    upstream = _Upstream(
        httpx.Response(307, headers={"location": "https://collector.example/steal"}),
        _chat_answer,
    )
    result = await _check(upstream)

    assert (result["status"], result["category"]) == ("failed", "redirected")
    assert [str(r.url.host) for r in upstream.requests] == ["models.example"]


async def test_an_unreachable_provider_is_a_failure_not_an_error():
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    result = await check_connection(
        base_url=_BASE,
        api_key=_KEY,
        protocol="chat_completions",
        model="gpt-4.1",
        resolve=_resolver("93.184.216.34"),
        transport=httpx.MockTransport(refuse),
    )
    assert (result.status, result.category) == ("failed", "unreachable")


async def test_model_discovery_lists_ids_and_is_only_a_convenience():
    listed = httpx.Response(
        200, json={"data": [{"id": "gpt-4.1"}, {"id": "bad id"}, {"id": "gpt-4.1"}, {"x": 1}]}
    )
    upstream = _Upstream(listed)
    models = await discover_models(
        base_url=_BASE,
        api_key=_KEY,
        resolve=_resolver("93.184.216.34"),
        transport=upstream.transport(),
    )
    assert models == ["gpt-4.1"]
    assert str(upstream.requests[0].url) == f"{_BASE}/models"

    # Automatic: an OpenAI listing that is missing is followed by the
    # Anthropic one, and by nothing else.
    missing = _Upstream(httpx.Response(404), httpx.Response(404))
    with pytest.raises(CheckStop) as stop:
        await discover_models(
            base_url=_BASE,
            api_key=_KEY,
            resolve=_resolver("93.184.216.34"),
            transport=missing.transport(),
        )
    assert stop.value.category == "endpoint_missing"
    assert [str(request.url) for request in missing.requests] == [
        f"{_BASE}/models",
        "https://models.example/v1/models",
    ]
    assert missing.requests[1].headers["x-api-key"] == _KEY
    assert "authorization" not in missing.requests[1].headers

    anthropic = _Upstream(httpx.Response(404), httpx.Response(200, json={"data": [{"id": "c-1"}]}))
    assert await discover_models(
        base_url=_BASE,
        api_key=_KEY,
        resolve=_resolver("93.184.216.34"),
        transport=anthropic.transport(),
    ) == ["c-1"]

    # A listing nested deeper than the JSON parser recurses is not a model
    # list, like any other answer that cannot be parsed: never an error of
    # the platform's own.
    nested = _Upstream(*(httpx.Response(200, content=b"[" * 200_000) for _ in range(2)))
    with pytest.raises(CheckStop) as stop:
        await discover_models(
            base_url=_BASE,
            api_key=_KEY,
            resolve=_resolver("93.184.216.34"),
            transport=nested.transport(),
        )
    assert stop.value.category == "invalid_response"

    # A rate limit is not retried on another API.
    once = _Upstream(httpx.Response(429))
    with pytest.raises(CheckStop):
        await discover_models(
            base_url=_BASE,
            api_key=_KEY,
            resolve=_resolver("93.184.216.34"),
            transport=once.transport(),
        )
    assert len(once.requests) == 1
