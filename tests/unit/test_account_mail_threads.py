"""Mail is handed over by a few threads, each of which gives its place back when it is done."""

from __future__ import annotations

import asyncio
import threading

import pytest

from cloud_agent.accounts import mail_threads
from cloud_agent.accounts.mail import AccountMail
from cloud_agent.accounts.mail_threads import Slots, hand_over

MAIL = AccountMail(kind="approved", to="person@school.edu")


@pytest.fixture
def slots(monkeypatch):
    made = Slots(2)
    monkeypatch.setattr(mail_threads, "_slots", made)
    return made


class _Server:
    """Holds each message until it is released, and counts those it has at once."""

    def __init__(self) -> None:
        self.released = threading.Event()
        self.lock = threading.Lock()
        self.now = self.most = self.total = 0

    def take(self) -> bool:
        with self.lock:
            self.now += 1
            self.total += 1
            self.most = max(self.most, self.now)
        assert self.released.wait(20)
        with self.lock:
            self.now -= 1
        return True


async def _until(condition) -> None:
    async with asyncio.timeout(20):
        while not condition():
            await asyncio.sleep(0.002)


async def test_mail_over_the_limit_waits_and_is_sent(slots):
    server = _Server()
    sending = [asyncio.create_task(hand_over(MAIL, server.take)) for _ in range(7)]
    await _until(lambda: server.total == 2 and len(slots._waiting) == 5)
    server.released.set()
    assert await asyncio.gather(*sending) == [True] * 7
    assert server.most == 2 and slots._free == 2


async def test_a_thread_keeps_its_place_when_nobody_waits_for_it_any_more(slots):
    server = _Server()
    sending = [asyncio.create_task(hand_over(MAIL, server.take)) for _ in range(2)]
    await _until(lambda: server.total == 2)
    for task in sending:
        task.cancel()
    await asyncio.gather(*sending, return_exceptions=True)
    third = asyncio.create_task(hand_over(MAIL, server.take))
    await _until(lambda: slots._waiting)
    assert server.total == 2
    server.released.set()
    assert await third is True
    await _until(lambda: slots._free == 2)
    assert server.most == 2


async def test_a_message_that_stops_waiting_leaves_the_line(slots):
    server = _Server()
    sending = [asyncio.create_task(hand_over(MAIL, server.take)) for _ in range(4)]
    await _until(lambda: len(slots._waiting) == 2)
    sending[2].cancel()
    server.released.set()
    results = await asyncio.gather(*sending, return_exceptions=True)
    assert isinstance(results.pop(2), asyncio.CancelledError) and results == [True] * 3
    assert server.total == 3 and slots._free == 2


async def test_a_place_given_to_a_message_that_was_cancelled_meanwhile_is_passed_on(slots):
    await slots.acquire()
    await slots.acquire()
    waiting = [asyncio.create_task(slots.acquire()) for _ in range(2)]
    await _until(lambda: len(slots._waiting) == 2)
    slots.release()
    waiting[0].cancel()
    await asyncio.wait_for(waiting[1], 30)
    assert slots._free == 0 and not slots._waiting


@pytest.mark.parametrize(("due", "answer"), [(True, True), (False, False), (None, None)])
async def test_mail_is_sent_only_while_it_is_due(slots, caplog, due, answer):
    """``None``: the database cannot say now, so a later attempt asks again."""
    sent = []

    async def ask() -> bool:
        if due is None:
            raise ConnectionError("database")
        return due

    mail = AccountMail(kind="approved", to="person@school.edu", due=ask)
    assert await hand_over(mail, lambda: sent.append(mail) is None) is answer
    assert sent == ([mail] if due else [])
    assert slots._free == 2
    assert "person@school.edu" not in caplog.text


async def test_a_failure_gives_the_place_back(slots, monkeypatch):
    def fail() -> bool:
        raise ValueError

    with pytest.raises(ValueError):
        await hand_over(MAIL, fail)
    assert slots._free == 2

    def no_thread(_self) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", no_thread)
    with pytest.raises(RuntimeError):
        await hand_over(MAIL, fail)
    assert slots._free == 2
