"""Saving a model connection as an event stream: each model's state, then the plain answer."""

from __future__ import annotations

import asyncio
import json
import logging
from itertools import pairwise
from typing import Any

import asyncpg
import pytest
from fastapi import Request
from fastapi.responses import StreamingResponse
from tests.servers.test_model_connections_api import (  # noqa: F401 - shared pytest fixtures
    _CREATE,
    _KEY,
    _UNUSABLE,
    PATH,
    _client,
    _create,
    _encryption,
    _settings_app,
    _Store,
    provider,
)

from cloud_agent.api import _progress_answer as progress, model_connections as api
from cloud_agent.application import detached_work
from cloud_agent.application.models import (
    model_connection_check as check,
    model_connection_save as save,
)
from cloud_agent.domain.errors import Unavailable
from cloud_agent.domain.model_connections import ModelConnectionAccessEnded

_STREAM = {"Accept": "text/event-stream"}


def _events(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for frame in text.split("\n\n"):
        lines = frame.split("\n")
        if len(lines) == 2:
            events.append(
                (lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: ")))
            )
    return events


def _states(events: list[tuple[str, dict[str, Any]]]) -> list[list[str]]:
    return [
        [model["state"] for model in data["models"]] for event, data in events if event != "answer"
    ]


async def _post(store: _Store, headers: dict[str, str] = _STREAM, **changes: Any):
    async with await _client(_settings_app(store)) as client:
        return await client.post(PATH, json={**_CREATE, **changes}, headers=headers)


async def test_a_create_names_each_model_with_its_state_and_then_answers():
    store = _Store()
    response = await _post(store)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-store, no-transform"
    events = _events(response.text)
    assert [event for event, _ in events] == ["progress"] * 5 + ["answer"]
    for _, data in events[:-1]:
        assert [set(model) for model in data["models"]] == [{"model", "state"}] * 2
        assert [model["model"] for model in data["models"]] == ["gpt-4.1", "openai/gpt-4.1"]
    states = _states(events)
    assert states[0] == ["waiting", "waiting"]
    assert states[-1] == ["checked", "checked"]
    assert {state for step in states for state in step} == {"waiting", "checking", "checked"}

    async with await _client(_settings_app(store)) as client:
        listed = (await client.get(PATH)).json()["connections"]
    assert events[-1][1] == {"status": 201, "body": listed[0]}
    assert _KEY not in response.text


async def test_a_client_that_asks_for_no_stream_gets_the_plain_answer():
    for headers in ({}, {"Accept": "application/json"}, {"Accept": "text/event-stream;q=0"}):
        response = await _post(_Store(), headers)
        assert response.status_code == 201
        assert response.headers["content-type"] == "application/json"
        assert response.headers["cache-control"] == "no-store"


async def test_an_edit_names_only_the_models_it_checks():
    store = _Store()
    view = await _create(store)
    async with await _client(_settings_app(store)) as client:
        added = await client.patch(
            f"{PATH}/{view['id']}", json={"models": ["gpt-4.1", "gpt-5"]}, headers=_STREAM
        )
        renamed = await client.patch(
            f"{PATH}/{view['id']}", json={"name": "Renamed"}, headers=_STREAM
        )

    events = _events(added.text)
    assert events[0] == ("progress", {"models": [{"model": "gpt-5", "state": "waiting"}]})
    assert events[-1][1]["status"] == 200
    assert events[-1][1]["body"]["models"] == ["gpt-4.1", "gpt-5"]
    # It checks nothing, so there is no progress to stream.
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Renamed"


async def test_a_refusal_before_any_check_is_answered_plainly(provider):  # noqa: F811
    store = _Store()
    await _create(store)
    provider.calls.clear()
    taken = await _post(store)
    store.model_connections.checks = ["owner-1"] * check.CHECKS_PER_HOUR
    limited = await _post(store, name="Second", models=["gpt-5"])

    assert (taken.status_code, taken.json()["detail"]["error"]["type"]) == (
        409,
        "model_connection_name_taken",
    )
    assert (limited.status_code, limited.json()["detail"]["error"]["type"]) == (
        429,
        "model_connection_check_limit",
    )
    assert provider.calls == []


def _refused(provider, store, monkeypatch):  # noqa: F811
    provider.answers["openai/gpt-4.1"] = _UNUSABLE


def _timed_out(provider, store, monkeypatch):  # noqa: F811
    monkeypatch.setattr(save, "SAVE_TIMEOUT_S", 0.01)

    async def hang(kwargs):
        await asyncio.sleep(1)

    provider.during = hang


def _access_ended(provider, store, monkeypatch):  # noqa: F811
    async def ended(**kwargs):
        raise ModelConnectionAccessEnded

    monkeypatch.setattr(store.model_connections, "create_model_connection", ended)


@pytest.mark.parametrize(
    ("break_it", "status"),
    [(_refused, 422), (_timed_out, 504), (_access_ended, 403)],
    ids=["refused", "timed-out", "access-ended"],
)
async def test_a_refusal_after_the_checks_began_is_the_plain_one(
    provider,  # noqa: F811
    monkeypatch,
    break_it,
    status,
):
    store = _Store()
    break_it(provider, store, monkeypatch)
    plain = await _post(store, {})
    streamed = await _post(store)

    assert plain.status_code == status
    assert streamed.status_code == 200
    assert _events(streamed.text)[-1] == ("answer", {"status": status, "body": plain.json()})
    assert store.model_connections.rows == {}


async def test_an_unexpected_failure_says_nothing_of_its_cause(provider):  # noqa: F811
    async def fail(kwargs):
        raise RuntimeError(f"the provider said {_KEY}")

    provider.during = fail
    streamed = await _post(_Store())

    assert _events(streamed.text)[-1] == (
        "answer",
        {"status": 500, "body": {"detail": "Internal Server Error"}},
    )
    assert _KEY not in streamed.text


def _request() -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": PATH,
            "headers": [(b"accept", b"text/event-stream")],
        }
    )


async def _streamed(store: _Store) -> StreamingResponse:
    response = await api.create_connection(
        api.ModelConnectionCreate(**_CREATE), _request(), {"user_id": "owner-1"}, store
    )
    assert isinstance(response, StreamingResponse)
    return response


async def test_a_client_that_leaves_does_not_stop_the_save(provider):  # noqa: F811
    go_on = asyncio.Event()

    async def wait(kwargs):
        await go_on.wait()

    provider.during = wait
    store = _Store()
    response = await _streamed(store)
    frames = response.body_iterator
    assert "waiting" in await anext(frames)
    await frames.aclose()
    assert store.model_connections.rows == {}
    under_way = list(detached_work.under_way)
    go_on.set()
    await asyncio.gather(*under_way)

    assert [row["name"] for row in store.model_connections.rows.values()] == ["My provider"]
    assert not detached_work.under_way


async def test_a_quiet_save_keeps_its_stream_alive(provider, monkeypatch):  # noqa: F811
    monkeypatch.setattr(progress, "_KEEPALIVE_S", 0.01)
    go_on = asyncio.Event()

    async def wait(kwargs):
        await go_on.wait()

    provider.during = wait
    frames = []
    async for frame in (await _streamed(_Store())).body_iterator:
        frames.append(frame)
        if frame.startswith(":"):
            go_on.set()

    assert ": keepalive\n\n" in frames
    assert frames[-1].startswith("event: answer\n")


async def test_models_beyond_those_checked_at_once_wait(monkeypatch):
    async def verify(**kwargs: Any) -> dict[str, Any]:
        await asyncio.sleep(0)
        return {"checked_at": "", "protocols": {}}

    monkeypatch.setattr(check, "verify_model", verify)
    seen: list[list[str]] = []
    await check.verify_models(
        base_url="https://models.example/v1",
        api_key=_KEY,
        models=[f"m{i}" for i in range(6)],
        report=lambda update: seen.append([model["state"] for model in update["models"]]),
    )

    assert seen[0] == ["waiting"] * 6
    assert seen[4] == ["checking"] * check.VERIFY_CONCURRENCY + ["waiting"] * 2
    assert seen[-1] == ["checked"] * 6
    order = ["waiting", "checking", "checked"]
    for before, after in pairwise(seen):
        moved = [(a, b) for a, b in zip(before, after, strict=True) if a != b]
        assert [order.index(b) - order.index(a) for a, b in moved] == [1]


async def test_a_database_out_of_reach_is_said_so(monkeypatch):
    store = _Store()

    async def gone(**kwargs):
        raise asyncpg.ConnectionDoesNotExistError("connection was closed")

    monkeypatch.setattr(store.model_connections, "create_model_connection", gone)
    event, answer = _events((await _post(store)).text)[-1]

    assert (event, answer["status"]) == ("answer", 503)
    assert answer["body"]["detail"]["error"]["type"] == "database_unavailable"


def _logged(caplog) -> list[tuple[str, int, str, str]]:
    return [
        (record.name, record.levelno, record.event, record.path)
        for record in caplog.records
        if hasattr(record, "event") and hasattr(record, "path")
    ]


@pytest.mark.parametrize("stays", [True, False], ids=["read", "client-left"])
@pytest.mark.parametrize(
    ("failure", "level", "event"),
    [
        (RuntimeError("a bug"), logging.ERROR, "unhandled_request_error"),
        (
            asyncpg.ConnectionDoesNotExistError("connection was closed"),
            logging.WARNING,
            "agent_database_unavailable",
        ),
        (Unavailable(None, "not now"), None, None),
    ],
    ids=["bug", "database", "refusal"],
)
async def test_a_failure_is_logged_once_as_a_plain_requests_is(
    monkeypatch, caplog, stays, failure, level, event
):
    store = _Store()
    go_on = asyncio.Event()

    async def fail(**kwargs):
        await go_on.wait()
        raise failure

    monkeypatch.setattr(store.model_connections, "create_model_connection", fail)
    monkeypatch.setattr(logging.getLogger("cloud_agent.app"), "propagate", True)
    response = await _streamed(store)
    frames = response.body_iterator
    await anext(frames)
    under_way = list(detached_work.under_way)
    if stays:
        go_on.set()
        async for _ in frames:
            pass
    else:
        await frames.aclose()
        go_on.set()
        await asyncio.gather(*under_way, return_exceptions=True)
        await asyncio.sleep(0)

    assert _logged(caplog) == ([("cloud_agent.app", level, event, PATH)] if event else [])
