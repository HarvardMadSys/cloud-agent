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

from cloud_agent.api import workspace as agent_workspace
from cloud_agent.application import conversation_access
from cloud_agent.application.workspace import chat_terminals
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


async def _until(happened: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not happened():
            await asyncio.sleep(0.01)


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

    monkeypatch.setattr(chat_terminals, "RECHECK_S", 0.0)
    # The next one starts the check, and does not wait for it.
    assert (await send(open_chat)).status_code == 200
    await _until(lambda: "delete" in _said(manager))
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
    monkeypatch.setattr(chat_terminals, "RECHECK_S", 0.0)
    open_chat.credentials.forget_user(_OWNER)
    open_chat.answer_502(2)

    assert (await _type(open_chat)).status_code == 200

    monkeypatch.setattr(chat_terminals, "UNANSWERED_S", 0.0)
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

    monkeypatch.setattr(conversation_access, "require_entitled_repo", reconnect)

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
    monkeypatch.setattr(chat_terminals, "RECHECK_S", 0.0)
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
    assert manager.stream.closed
    assert _said(manager)[:3] == ["stream", "list", "delete"]


async def test_input_goes_on_while_the_recheck_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    access = chat_terminals.TerminalAccess()
    asked: list[int] = []
    answer = asyncio.Event()

    async def check() -> None:
        asked.append(1)
        if len(asked) > 1:
            await answer.wait()

    await access.recheck("u", "t", check)
    now = chat_terminals.time.monotonic()
    monkeypatch.setattr(chat_terminals.time, "monotonic", lambda: now + 61)
    async with asyncio.timeout(5):
        for _key in range(3):
            await access.recheck("u", "t", check)
            await asyncio.sleep(0)
    assert len(asked) == 2
    answer.set()


@pytest.fixture
def silent_github(monkeypatch: pytest.MonkeyPatch) -> Callable[[], asyncio.Event]:
    """Has GitHub hold every check from here on, until the event it gives is set."""

    def hang() -> asyncio.Event:
        answers = asyncio.Event()
        real = conversation_access.require_entitled_repo

        async def held(*asked: Any, **known: Any) -> Any:
            await answers.wait()
            return await real(*asked, **known)

        monkeypatch.setattr(conversation_access, "require_entitled_repo", held)
        monkeypatch.setattr(chat_terminals, "RECHECK_S", 0.0)
        return answers

    return hang


async def _open(open_chat: _Chat) -> httpx.Response:
    return await open_chat.client.post(
        f"/v1/agent/jobs/{open_chat.job_id}/terminals/open", json={"rows": 24, "cols": 80}
    )


async def test_a_terminal_opened_before_github_fell_silent_takes_input_and_shows_output(
    chat: Callable[..., Any],  # noqa: F811
    host: Callable[[], _TerminalSessionSandboxManager],
    silent_github: Callable[[], asyncio.Event],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_chat = await chat("api", "web")
    manager = host()
    assert (await _open(open_chat)).status_code == 200
    monkeypatch.setattr(chat_terminals, "ATTACH_WAIT_S", 0.05)
    monkeypatch.setattr(
        agent_workspace, "owner_stream_guard", lambda _request, _user, still_held: still_held
    )
    answers = silent_github()
    open_chat.delete("web")
    manager.calls.clear()

    async with asyncio.timeout(2):
        for _key in range(3):
            assert (await _type(open_chat)).status_code == 200
        again = await open_chat.get("terminals/term_1/stream", after="1")
    assert again.status_code == 200
    assert b"event: exit" in again.content
    assert _said(manager) == ["input", "input", "input", "stream"]
    # Another terminal needs the answer.
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.2):
            await _open(open_chat)

    answers.set()
    await _until(lambda: "delete" in _said(manager))
    assert (await _type(open_chat)).status_code == 403


async def test_a_page_reconnects_for_a_while_when_github_does_not_answer(
    chat: Callable[..., Any],  # noqa: F811
    host: Callable[[], _TerminalSessionSandboxManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_chat = await chat("api")
    host()
    assert (await _open(open_chat)).status_code == 200
    monkeypatch.setattr(chat_terminals, "RECHECK_S", 0.0)
    open_chat.credentials.forget_user(_OWNER)
    open_chat.answer_502(1)

    assert (await open_chat.get("terminals/term_1/stream")).status_code == 200
    assert (await _open(open_chat)).status_code == 503

    monkeypatch.setattr(chat_terminals, "UNANSWERED_S", 0.0)
    assert (await open_chat.get("terminals/term_1/stream")).status_code == 503


async def test_a_page_that_reconnects_after_the_loss_is_refused(
    chat: Callable[..., Any],  # noqa: F811
    host: Callable[[], _TerminalSessionSandboxManager],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    open_chat = await chat("api")
    manager = host()
    assert (await _open(open_chat)).status_code == 200
    monkeypatch.setattr(chat_terminals, "RECHECK_S", 0.0)
    open_chat.delete("api")
    manager.calls.clear()

    assert (await open_chat.get("terminals/term_1/stream")).status_code == 403
    assert _said(manager) == ["list", "delete"]
