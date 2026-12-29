"""Whether a host's manager refuses the credential, asked over a connection that loses answers."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from typing import TYPE_CHECKING

import pytest

from cloud_agent.sandbox_manager import sandbox_manager_routing as routing

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.asyncio

_HOST = "runner-test"


class _Manager:
    """A manager on a real port that answers as ``says``: taken, refused, lost or slow."""

    def __init__(self) -> None:
        self.says = "refused"
        self.asked = 0
        self.url = ""

    @property
    def host(self) -> dict[str, str]:
        return {"host": _HOST, "sandbox_manager_url": self.url}

    async def answer(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        with contextlib.suppress(ConnectionError, asyncio.IncompleteReadError):
            await reader.readuntil(b"\r\n\r\n")
            self.asked += 1
            if self.says == "slow":
                writer.write(b"HTTP/1.1 200 OK\r\n")
                for _ in range(100):
                    # Often enough that no single read takes long.
                    writer.write(b"x-waiting: 1\r\n")
                    await writer.drain()
                    await asyncio.sleep(0.05)
            elif self.says != "lost":
                status, body = (
                    ("200 OK", {"ok": True})
                    if self.says == "taken"
                    else ("401 Unauthorized", {"detail": "invalid sandbox manager credential"})
                )
                await asyncio.sleep(0.05)
                content = json.dumps(body).encode()
                writer.write(
                    f"HTTP/1.1 {status}\r\ncontent-type: application/json\r\n"
                    f"content-length: {len(content)}\r\nconnection: close\r\n\r\n".encode()
                    + content
                )
                await writer.drain()
        writer.close()


class _Clock:
    """The routing module's clock, which moves only when a test says."""

    def __init__(self) -> None:
        self.now = time.monotonic()

    def monotonic(self) -> float:
        return self.now


@pytest.fixture()
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    made = _Clock()
    monkeypatch.setattr(routing, "time", made)
    return made


@pytest.fixture()
async def manager(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Manager]:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "s" * 32)
    # A busy machine must not turn an answer into none.
    monkeypatch.setattr(routing, "CREDENTIAL_QUESTION_TIMEOUT_S", 60)
    made = _Manager()
    server = await asyncio.start_server(made.answer, "127.0.0.1", 0)
    made.url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    yield made
    await routing.close_sandbox_manager_clients()
    server.close()


async def _questions_answered() -> None:
    """Wait for the questions that are being asked now."""
    await asyncio.gather(*routing._CREDENTIAL_QUESTIONS.values())


async def test_a_lost_answer_does_not_end_a_refusal(manager: _Manager, clock: _Clock) -> None:
    assert await routing.refuses_our_credential(manager.host)

    manager.says = "lost"
    assert await routing.refuses_our_credential(manager.host)
    clock.now += routing.SANDBOX_MANAGER_PROBE_INTERVAL_S
    assert await routing.refuses_our_credential(manager.host)

    manager.says = "taken"
    clock.now += routing.SANDBOX_MANAGER_PROBE_INTERVAL_S
    assert not await routing.refuses_our_credential(manager.host)


async def test_a_refusal_that_a_heartbeat_met_outlasts_a_lost_answer(manager: _Manager) -> None:
    error = await routing.probe_sandbox_manager(_HOST, manager.url, force=True)
    assert error is not None and routing.refuses_credential(error)

    manager.says = "lost"
    assert await routing.refuses_our_credential(manager.host)

    manager.says = "taken"
    assert await routing.probe_sandbox_manager(_HOST, manager.url, force=True) is None
    assert not await routing.refuses_our_credential(manager.host)


async def test_a_manager_that_gave_no_answer_is_asked_again_within_seconds(
    manager: _Manager, clock: _Clock
) -> None:
    manager.says = "lost"
    assert not await routing.refuses_our_credential(manager.host)
    asked = manager.asked
    assert not await routing.refuses_our_credential(manager.host)
    assert manager.asked == asked, "one that is away does not delay each claim"

    manager.says = "refused"
    clock.now += routing.CREDENTIAL_UNANSWERED_S
    assert await routing.refuses_our_credential(manager.host)


async def test_an_answer_that_arrives_in_pieces_is_not_waited_for(
    manager: _Manager, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routing, "CREDENTIAL_QUESTION_TIMEOUT_S", 0.3)
    manager.says = "slow"

    async with asyncio.timeout(3):
        assert not await routing.refuses_our_credential(manager.host)


async def test_callers_of_one_moment_share_the_question(manager: _Manager) -> None:
    leaves = asyncio.create_task(routing.refuses_our_credential(manager.host))
    others = [asyncio.create_task(routing.refuses_our_credential(manager.host)) for _ in range(20)]
    # One turn of the loop: every caller has joined, and no answer can have come.
    await asyncio.sleep(0)
    leaves.cancel()

    assert await asyncio.gather(*others) == [True] * 20
    assert manager.asked == 1

    # The next moment has a question of its own.
    assert await routing.refuses_our_credential(manager.host)
    assert manager.asked == 2


async def test_a_host_that_moved_is_not_held_to_its_old_managers_answer(manager: _Manager) -> None:
    assert await routing.refuses_our_credential(manager.host)

    assert not await routing.refuses_our_credential(
        {"host": _HOST, "sandbox_manager_url": "http://127.0.0.1:9"}
    )


async def test_a_caller_that_may_not_wait_reads_what_was_last_found(
    manager: _Manager, clock: _Clock
) -> None:
    assert not routing.lately_refused_our_credential(manager.host), "nothing is known yet"
    assert manager.asked == 0, "it did not wait to be told"
    # It was asked meanwhile, so the next caller knows.
    await _questions_answered()
    assert manager.asked == 1

    # A refusal is asked for again. The manager loses the answer to that one.
    manager.says = "lost"
    assert routing.lately_refused_our_credential(manager.host)
    await _questions_answered()
    assert manager.asked == 2
    assert routing.lately_refused_our_credential(manager.host)

    # It gave no answer, so it is left alone for a few seconds.
    manager.says = "taken"
    assert routing.lately_refused_our_credential(manager.host)
    await _questions_answered()
    assert manager.asked == 2

    clock.now += routing.CREDENTIAL_UNANSWERED_S
    assert routing.lately_refused_our_credential(manager.host), "the answer is still to come"
    await _questions_answered()
    assert manager.asked == 3
    assert not routing.lately_refused_our_credential(manager.host)
