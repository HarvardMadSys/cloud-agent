"""Rewriting a draft needs a current owner, answers no-store, and echoes no draft."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, use_session_secret

from cloud_agent.api import prompt_rewrite
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.application.prompt_rewrite import PromptRewriteError, RewriteUse
from cloud_agent.domain.model_usage import TokenUsage
from cloud_agent.domain.operator_models import ModelPrices
from cloud_agent.schemas.prompt_rewrite import PromptRewritePrompt

PATH = "/v1/agent/prompts/rewrite"
_PROVIDED = "oconn_" + "b" * 32
_BODY = {
    "prompt": "Build a private dashboard",
    "model": "model-a",
    "model_connection_id": "mconn_" + "a" * 32,
}


@pytest.fixture()
def app(monkeypatch):
    use_session_secret(monkeypatch)
    application = FastAPI()
    application.include_router(prompt_rewrite.router)
    directory = AsyncMock()
    directory.agent_access.side_effect = lambda owner: {
        "user_id": owner,
        "allowed": owner != "revoked-1",
        "permissions": ["agent.use"] if owner != "revoked-1" else [],
    }
    operator_models = AsyncMock()
    operator_models.operator_prices.return_value = {
        _PROVIDED: {"model-a": ModelPrices(input=1_000_000, output=2_000_000)}
    }
    storage = SimpleNamespace(
        local_accounts=SESSIONS, model_connections=AsyncMock(), operator_models=operator_models
    )
    application.dependency_overrides[get_owner_directory] = lambda: directory
    application.dependency_overrides[get_storage] = lambda: storage
    service = AsyncMock(return_value=PromptRewritePrompt(prompt="A more detailed prompt"))
    monkeypatch.setattr(prompt_rewrite, "rewrite_prompt", service)
    application.state.service = service
    application.state.storage_double = storage
    return application


async def _post(app, body=None, *, owner: str | None = "owner-1"):
    headers = {"Authorization": f"Bearer {SESSIONS.sign_in(owner)}"} if owner else {}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    ) as http:
        return await http.post(PATH, json=_BODY if body is None else body, headers=headers)


async def test_an_owner_gets_the_rewrite_and_nothing_is_cached(app):
    response = await _post(app)

    assert response.status_code == 200
    assert response.json() == {"kind": "prompt", "prompt": "A more detailed prompt"}
    assert response.headers["cache-control"] == "no-store"
    call = app.state.service.await_args
    assert call.args[0].model_dump() == {**_BODY, "clarify": False, "answers": []}
    assert call.kwargs["user_id"] == "owner-1"
    assert call.kwargs["limiter"] is prompt_rewrite.get_rewrite_limiter()


@pytest.mark.parametrize(("owner", "status"), [(None, 401), ("revoked-1", 403)])
async def test_no_session_and_no_agent_access_rewrite_nothing(app, owner, status):
    response = await _post(app, owner=owner)

    assert response.status_code == status
    app.state.service.assert_not_awaited()


async def test_a_refusal_keeps_its_type_and_status(app):
    app.state.service.side_effect = PromptRewriteError(
        "Too many rewrites in the last hour. Try again later.",
        status_code=429,
        error_type="rewrite_limit",
    )

    response = await _post(app)

    assert response.status_code == 429
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["error"] == {
        "type": "rewrite_limit",
        "message": "Too many rewrites in the last hour. Try again later.",
    }


@pytest.mark.parametrize(
    "patch",
    [{"prompt": "x" * 32001}, {"model_connection_id": "not-a-connection"}, {"extra": True}],
)
async def test_an_invalid_request_names_the_field_and_never_the_draft(app, patch):
    response = await _post(app, {**_BODY, **patch})

    assert response.status_code == 422
    error = response.json()["detail"]["error"]
    assert error["type"] == "invalid_rewrite_request" and error["fields"] == [next(iter(patch))]
    assert "x" * 100 not in response.text and "private dashboard" not in response.text
    app.state.service.assert_not_awaited()


async def test_a_provided_models_rewrite_is_added_to_its_owners_use_at_listed_prices(app):
    use = RewriteUse(
        connection_id=_PROVIDED,
        user_id="owner-1",
        model="model-a",
        used=TokenUsage(prompt=1000, output=500),
        estimated=False,
    )

    async def served(body, *, record, **_):
        await record(use)
        return PromptRewritePrompt(prompt="Rewritten")

    app.state.service.side_effect = served

    assert (await _post(app)).status_code == 200
    written = app.state.storage_double.operator_models.record_operator_request.await_args.kwargs
    assert written == {
        "connection_id": _PROVIDED,
        "user_id": "owner-1",
        "model": "model-a",
        "cost_microusd": 2000,
        "input_tokens": 1000,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "output_tokens": 500,
        "estimated": False,
        "day": datetime.now(UTC).date(),
    }


async def test_a_record_that_cannot_be_written_does_not_fail_the_rewrite(app, caplog):
    operator_models = app.state.storage_double.operator_models
    operator_models.record_operator_request.side_effect = RuntimeError("database away")

    async def served(body, *, record, **_):
        await record(
            RewriteUse(_PROVIDED, "owner-1", "model-a", TokenUsage(prompt=10, output=5), True)
        )
        return PromptRewritePrompt(prompt="Rewritten")

    app.state.service.side_effect = served

    assert (await _post(app)).status_code == 200
    assert "agent_prompt_rewrite_charge_lost" in caplog.text


async def test_a_caller_that_leaves_cancels_its_rewrite_and_frees_the_owner():
    """Cancel in the browser must stop the model call, not leave it holding the owner's slot."""
    from cloud_agent.application.prompt_rewrite import RewriteLimiter

    limiter = RewriteLimiter()
    started, cleaned = asyncio.Event(), asyncio.Event()
    received = iter([{"type": "http.disconnect"}])

    async def receive():
        await started.wait()
        return next(received)

    async def rewriting():
        with limiter.slot("owner-1"):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                # What the service's own cleanup does: it runs to its end.
                await asyncio.sleep(0)
                cleaned.set()

    request = SimpleNamespace(receive=receive)

    assert await prompt_rewrite._unless_left(request, rewriting()) is None
    assert cleaned.is_set()
    with limiter.slot("owner-1"):
        pass


async def test_a_caller_that_stays_gets_the_answer_or_the_refusal():
    async def never():
        await asyncio.Event().wait()

    async def answer():
        return PromptRewritePrompt(prompt="Rewritten")

    async def refuse():
        raise PromptRewriteError("no", status_code=409, error_type="model_not_available")

    request = SimpleNamespace(receive=never)

    assert (await prompt_rewrite._unless_left(request, answer())).prompt == "Rewritten"
    with pytest.raises(PromptRewriteError):
        await prompt_rewrite._unless_left(request, refuse())
