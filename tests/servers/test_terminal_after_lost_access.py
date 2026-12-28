"""What an open terminal still does once its owner lost a repository of the chat."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import pytest
from tests.servers.test_project_workspace_access import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _error,
    chat,
    config,
    connect,
    keypair,
)
from tests.support.fake_storage import _OWNER
from tests.support.jobs import _TerminalSessionSandboxManager

from cloud_agent.api import _terminal_access, _workspace_repositories, workspace as agent_workspace
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.source_control.entitlement import GitHubReconnectRequired

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    import httpx
    from tests.servers.test_project_workspace_access import _Chat

pytestmark = pytest.mark.asyncio


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> Callable[[], _TerminalSessionSandboxManager]:
    """Puts a host with one terminal, ``term_1``, behind a chat."""

    def put() -> _TerminalSessionSandboxManager:
        manager = _TerminalSessionSandboxManager()
        monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: manager)
        return manager

    return put


async def _type(open_chat: _Chat) -> httpx.Response:
    return await open_chat.client.post(
        f"/v1/agent/jobs/{open_chat.job_id}/terminals/term_1/input", json={"data": "bHMK"}
    )


async def _resize(open_chat: _Chat) -> httpx.Response:
    return await open_chat.client.post(
        f"/v1/agent/jobs/{open_chat.job_id}/terminals/term_1/resize", json={"rows": 30, "cols": 90}
    )


def _said(manager: _TerminalSessionSandboxManager) -> list[str]:
    return [call[0] for call in manager.calls]


@pytest.mark.parametrize("names", [("api",), ("api", "web")])
@pytest.mark.parametrize("send", [_type, _resize])
async def test_input_is_refused_and_the_terminal_closed_once_a_repository_is_lost(
    chat: Callable[..., Any],  # noqa: F811
    host: Callable[[], _TerminalSessionSandboxManager],
    monkeypatch: pytest.MonkeyPatch,
    names: tuple[str, ...],
    send: Callable[[_Chat], Any],
) -> None:
    open_chat = await chat(*names)
    manager = host()
    assert (await send(open_chat)).status_code == 200
    asked = len(open_chat.github.requests)
    open_chat.delete(names[-1])

    # Within the minute nobody asks GitHub for a keystroke.
    assert (await send(open_chat)).status_code == 200
    assert len(open_chat.github.requests) == asked

    monkeypatch.setattr(_terminal_access, "RECHECK_S", 0.0)
    manager.calls.clear()
    refused = await send(open_chat)

    assert refused.status_code == 403
    assert _error(refused)[0] == "repo_not_allowed"
    assert f"'owner/{names[-1]}'" in _error(refused)[1]
    assert _said(manager) == ["list", "delete"]
    # The owner can still close one.
    closed = await open_chat.client.delete(f"/v1/agent/jobs/{open_chat.job_id}/terminals/term_1")
    assert closed.status_code == 200


async def test_input_goes_on_for_a_while_when_github_does_not_answer(
    chat: Callable[..., Any],  # noqa: F811
    host: Callable[[], _TerminalSessionSandboxManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_chat = await chat("api", "web")
    manager = host()
    assert (await _type(open_chat)).status_code == 200
    monkeypatch.setattr(_terminal_access, "RECHECK_S", 0.0)
    open_chat.credentials.forget_user(_OWNER)
    open_chat.answer_502(2)

    assert (await _type(open_chat)).status_code == 200

    monkeypatch.setattr(_terminal_access, "UNANSWERED_S", 0.0)
    assert (await _type(open_chat)).status_code == 503
    # GitHub may give the access back, so the terminal is kept.
    assert _said(manager) == ["input", "input"]


async def test_a_terminal_is_kept_for_an_owner_who_has_to_reconnect(
    chat: Callable[..., Any],  # noqa: F811
    host: Callable[[], _TerminalSessionSandboxManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_chat = await chat("api")
    manager = host()

    async def reconnect(*_asked: Any, **_with: Any) -> None:
        raise GitHubReconnectRequired("Reconnect GitHub")

    monkeypatch.setattr(_workspace_repositories, "require_entitled_repo", reconnect)

    assert (await _type(open_chat)).status_code == 403
    assert _said(manager) == []


async def test_a_refusal_stands_when_the_host_cannot_close_the_terminal(
    chat: Callable[..., Any],  # noqa: F811
    host: Callable[[], _TerminalSessionSandboxManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_chat = await chat("api")
    manager = host()

    async def silent(_workspace: str, **_said: Any) -> dict[str, Any]:
        raise SandboxManagerError(504, "no answer")

    monkeypatch.setattr(manager, "list_terminals", silent)
    open_chat.delete("api")

    assert (await _type(open_chat)).status_code == 403


async def test_the_stream_ends_and_the_terminal_closes_without_input(
    chat: Callable[..., Any],  # noqa: F811
    host: Callable[[], _TerminalSessionSandboxManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_chat = await chat("api", "web")
    manager = host()
    monkeypatch.setattr(_terminal_access, "RECHECK_S", 0.0)
    # The session and the admission, which are asked before, have tests of their own.
    monkeypatch.setattr(
        agent_workspace, "owner_stream_guard", lambda _request, _user, still_held: still_held
    )

    class _Losing:
        """A shell that goes on writing; the repository is lost after its third line."""

        closed = False
        written = 0

        async def __aiter__(self) -> AsyncIterator[bytes]:
            while True:
                self.written += 1
                if self.written == 4:
                    open_chat.delete("web")
                yield b'event: output\ndata: {"seq":%d,"data":"aGk="}\n\n' % self.written
                await asyncio.sleep(0)

        async def aclose(self) -> None:
            self.closed = True

    manager.stream = _Losing()  # type: ignore[assignment]

    async with asyncio.timeout(10):
        streamed = await open_chat.get("terminals/term_1/stream")

    assert streamed.status_code == 200
    assert manager.stream.written in {4, 5}
    assert manager.stream.closed
    assert _said(manager) == ["stream", "list", "delete"]


async def test_input_goes_on_while_the_recheck_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    access = _terminal_access.TerminalAccess()
    asked: list[int] = []
    answer = asyncio.Event()

    async def check() -> None:
        asked.append(1)
        if len(asked) > 1:
            await answer.wait()

    await access.recheck("u", "t", check)
    now = _terminal_access.time.monotonic()
    monkeypatch.setattr(_terminal_access.time, "monotonic", lambda: now + 61)
    slow = asyncio.create_task(access.recheck("u", "t", check))
    await asyncio.sleep(0)
    async with asyncio.timeout(5):
        await access.recheck("u", "t", check)
    assert len(asked) == 2
    answer.set()
    await slow
