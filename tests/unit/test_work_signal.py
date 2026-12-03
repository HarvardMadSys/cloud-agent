"""The signal idle hosts wait on.

What has to hold is that a host never waits out an interval for work it could
have been told about: work only it can take answers its wait at once, and so
does a token from before a restart or a lost connection. Work any host may take
wakes one waiting host instead of all of them, and each woken host that finds
nothing wakes the next one, so that work is never left to the timeouts. The
connection that drives it is ``test_notifications.py``; the trigger side is in
the ``dbtest`` tier, against a real database.
"""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from typing import TYPE_CHECKING

import httpx
from tests.support.observers import kept_wake_ups, open_changes

from cloud_agent.workers import work_signal
from cloud_agent.workers.work_signal import WAKE_HOSTS, WorkSignal
from cloud_agent_host.service import host_control

if TYPE_CHECKING:
    import pytest


async def _park(signal: WorkSignal, hosts: list[str], *, timeout: float = 30) -> dict:
    """Park one wait per host; earlier hosts' waits end sooner."""
    parked = {
        host: asyncio.create_task(signal.wait(signal.token_for(host), timeout + index, host=host))
        for index, host in enumerate(hosts)
    }
    await asyncio.sleep(0)
    return parked


async def _woken(parked: dict) -> list[str]:
    """The hosts whose waits have been answered, once every wake-up has landed."""
    await asyncio.sleep(0.01)
    return sorted(host for host, task in parked.items() if task.done())


def _cancel(parked: dict) -> None:
    for task in parked.values():
        task.cancel()


async def test_a_wait_without_the_current_token_is_answered_at_once():
    signal = WorkSignal()
    assert await asyncio.wait_for(signal.wait(None, 30), 1) == signal.token
    # From an earlier process: what changed since is unknown.
    assert await asyncio.wait_for(signal.wait(WorkSignal().token, 30), 1) == signal.token


async def test_work_queued_while_the_host_claimed_answers_its_next_wait():
    signal = WorkSignal()
    held_before_claim = signal.token
    signal.notify()
    assert await asyncio.wait_for(signal.wait(held_before_claim, 30), 1) == signal.token
    assert signal.token != held_before_claim


async def test_every_wait_that_names_no_host_is_released_by_the_next_change():
    signal = WorkSignal()
    current = signal.token
    parked = [asyncio.create_task(signal.wait(current, 30)) for _ in range(3)]
    await asyncio.sleep(0)
    assert not any(task.done() for task in parked)

    signal.notify()

    assert await asyncio.wait_for(asyncio.gather(*parked), 1) == [signal.token] * 3


async def test_work_any_host_may_take_wakes_one_waiting_host_not_every_one():
    """A thousand idle hosts spent a thousand claims on every new conversation."""
    assert WAKE_HOSTS == 1
    signal = WorkSignal()
    hosts = [f"runner-{index}" for index in range(5)]
    held = {host: signal.token_for(host) for host in hosts}
    parked = await _park(signal, hosts)

    signal.notify()

    assert await _woken(parked) == ["runner-0"], "the wait that ends soonest"
    assert await parked["runner-0"] == signal.token_for("runner-0") != held["runner-0"]
    assert all(signal.token_for(host) != held[host] for host in hosts)
    _cancel(parked)


async def test_the_host_woken_is_the_one_whose_own_wait_ends_soonest():
    """Its claim is one it was about to make anyway."""
    signal = WorkSignal()
    parked = {
        host: asyncio.create_task(signal.wait(signal.token_for(host), timeout, host=host))
        for host, timeout in (("runner-a", 20), ("runner-b", 3), ("runner-c", 9))
    }
    await asyncio.sleep(0)

    signal.notify()

    assert await _woken(parked) == ["runner-b"]
    _cancel(parked)


async def test_a_woken_host_that_finds_nothing_wakes_the_next():
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a", "runner-b", "runner-c"])
    signal.notify(turn="ajob_new")
    assert await _woken(parked) == ["runner-a"]

    signal.claim_answered("runner-a", claimed=None)

    assert await _woken(parked) == ["runner-a", "runner-b"]
    _cancel(parked)


async def test_work_is_never_stranded_behind_hosts_that_cannot_take_it():
    """Each empty claim wakes one more host, until the one that can take it claims."""
    signal = WorkSignal()
    hosts = [f"runner-{index}" for index in range(6)]
    able = "runner-4"
    parked = await _park(signal, hosts)
    signal.notify(turn="ajob_new")

    claims: list[str] = []
    answered: set[str] = set()
    for _ in range(len(hosts) + 1):
        woken = [host for host in await _woken(parked) if host not in answered]
        if not woken:
            break
        assert len(woken) == 1, "one host at a time"
        [host] = woken
        answered.add(host)
        claims.append(host)
        signal.claim_answered(host, claimed="ajob_new" if host == able else None)

    assert claims == hosts[: hosts.index(able) + 1], "until the host that can take it"
    assert await _woken(parked) == sorted(claims), "and no host after it"
    assert open_changes(signal) == 0
    _cancel(parked)


async def test_once_its_turn_is_taken_an_empty_claim_wakes_no_one():
    """Another host's claim, its own timeout's, took the turn before the woken one."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a", "runner-b"])
    signal.notify(turn="ajob_new")
    assert await _woken(parked) == ["runner-a"]

    signal.claim_answered("runner-z", claimed="ajob_new")
    signal.claim_answered("runner-a", claimed=None)

    assert await _woken(parked) == ["runner-a"]
    _cancel(parked)


async def test_a_turn_taken_closes_only_the_change_that_announced_it():
    """Codex's ordering: a Kata-only chat, then a trusted one, each wake a non-Kata host.

    The second host claims the trusted chat first. The first host's empty claim
    still wakes the next host, which here is the one that can run Kata.
    """
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a", "runner-b", "runner-kata"])
    signal.notify(turn="ajob_kata")
    signal.notify(turn="ajob_trusted")
    assert await _woken(parked) == ["runner-a", "runner-b"], "one host for each"

    signal.claim_answered("runner-b", claimed="ajob_trusted")
    signal.claim_answered("runner-a", claimed=None)

    assert await _woken(parked) == ["runner-a", "runner-b", "runner-kata"]
    assert open_changes(signal) == 1, "the Kata chat's change is still open"
    _cancel(parked)


async def test_a_woken_host_that_took_another_turn_still_answers_for_its_own():
    """The first host takes the trusted chat; the Kata chat's change stays its to answer."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a", "runner-b", "runner-kata"])
    signal.notify(turn="ajob_kata")
    signal.notify(turn="ajob_trusted")

    signal.claim_answered("runner-a", claimed="ajob_trusted")
    signal.claim_answered("runner-b", claimed=None)
    assert await _woken(parked) == ["runner-a", "runner-b"], "the trusted chat is taken"

    signal.claim_answered("runner-a", claimed=None)

    assert await _woken(parked) == ["runner-a", "runner-b", "runner-kata"]
    _cancel(parked)


async def test_a_turn_only_the_woken_host_could_take_leaves_it_answering_for_the_wake():
    """It took its own group's turn first; whether it can take the new work is still open."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a", "runner-b"])
    signal.notify(turn="ajob_new")

    signal.claim_answered("runner-a", claimed="ajob_retained")
    assert await _woken(parked) == ["runner-a"]

    signal.claim_answered("runner-a", claimed=None)
    assert await _woken(parked) == ["runner-a", "runner-b"]
    _cancel(parked)


async def test_a_payload_names_the_turn_any_host_may_take():
    """``0129``: ``:`` and the job's id; a host name cannot start with ``:``."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a", "runner-b"])

    signal.notified(":ajob_new")

    assert await _woken(parked) == ["runner-a"]
    assert open_changes(signal) == 1
    signal.claim_answered("runner-z", claimed="ajob_new")
    assert open_changes(signal) == 0
    _cancel(parked)


async def test_a_change_every_waiting_host_has_tried_closes(monkeypatch: pytest.MonkeyPatch):
    """Its turn is left to the timeouts, and no change is kept forever."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a"])
    signal.notify(turn="ajob_unclaimable")
    assert await _woken(parked) == ["runner-a"]

    signal.claim_answered("runner-a", claimed=None)

    assert open_changes(signal) == 0
    monkeypatch.setattr(work_signal, "OPEN_CHANGES", 3)
    for index in range(5):
        signal.notify(turn=f"ajob_{index}")
    assert open_changes(signal) == 3, "past the limit the oldest is forgotten"


async def test_a_notification_that_names_no_turn_is_settled_by_the_host_it_woke():
    """Nothing says which turn it was, so any turn that host takes settles it."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a", "runner-b"])
    signal.notified("")
    assert await _woken(parked) == ["runner-a"]

    signal.claim_answered("runner-a", claimed="ajob_whichever")
    signal.claim_answered("runner-a", claimed=None)

    assert await _woken(parked) == ["runner-a"]
    assert open_changes(signal) == 0
    _cancel(parked)


async def test_a_woken_host_that_never_answers_is_passed_over(monkeypatch: pytest.MonkeyPatch):
    """It stopped, or an environment test took its slot: the next host is woken anyway."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a", "runner-b", "runner-c"])
    signal.notify(turn="ajob_new")
    assert await _woken(parked) == ["runner-a"]

    monkeypatch.setattr(work_signal, "CLAIM_ANSWER_S", 0.0)
    # Checked lazily, on any later use: here, a wait from a host that just claimed.
    late = asyncio.create_task(signal.wait(signal.token_for("runner-d"), 30, host="runner-d"))

    assert await _woken(parked) == ["runner-a", "runner-b"]
    late.cancel()
    _cancel(parked)


async def test_a_change_no_host_was_waiting_for_answers_the_next_late_wait_at_once():
    """A host whose claim was in flight when the work came claims again at once."""
    signal = WorkSignal()
    held = {host: signal.token_for(host) for host in ("runner-a", "runner-b")}
    signal.notify(turn="ajob_new")

    assert await asyncio.wait_for(signal.wait(held["runner-a"], 30, host="runner-a"), 1) == (
        signal.token_for("runner-a")
    )
    # One host per change: the next late host parks, as one that has not
    # claimed since the change, and the first one's empty claim wakes it.
    late = asyncio.create_task(signal.wait(held["runner-b"], 30, host="runner-b"))
    await asyncio.sleep(0.01)
    assert not late.done()

    signal.claim_answered("runner-a", claimed=None)

    assert await asyncio.wait_for(late, 1) == signal.token_for("runner-b")


async def test_each_change_no_host_was_parked_for_keeps_its_own_wake_up():
    """Codex on #1253: a Kata-only chat, then a trusted one, while every claim is in flight.

    The host that cannot run Kata comes back first and takes the trusted chat.
    It was woken for the Kata chat, the older change, so it still answers for
    it, and its next empty claim wakes the Kata-capable host, which came back
    after it with a token from before both chats.
    """
    signal = WorkSignal()
    held = {host: signal.token_for(host) for host in ("runner-a", "runner-kata")}
    signal.notify(turn="ajob_kata")
    signal.notify(turn="ajob_trusted")

    assert await asyncio.wait_for(signal.wait(held["runner-a"], 30, host="runner-a"), 1) == (
        signal.token_for("runner-a")
    )
    signal.claim_answered("runner-a", claimed="ajob_trusted")
    kata = asyncio.create_task(signal.wait(held["runner-kata"], 30, host="runner-kata"))
    await asyncio.sleep(0.01)
    signal.claim_answered("runner-a", claimed=None)

    assert await asyncio.wait_for(kata, 1) == signal.token_for("runner-kata")
    signal.claim_answered("runner-kata", claimed="ajob_kata")
    assert open_changes(signal) == 0


async def _a_third_chat_after_the_trusted_one(signal: WorkSignal) -> tuple[dict[str, str], str]:
    """The review of #1289: the Kata and trusted chats as above, then a third.

    runner-a took the Kata chat's wake-up and claimed the trusted chat, so it
    still answers for the Kata chat; the third arrives with every claim in
    flight. Returns the tokens held before every chat, and the one runner-a
    held before its claim, which its next wait passes.
    """
    held = {host: signal.token_for(host) for host in ("runner-a", "runner-kata")}
    signal.notify(turn="ajob_kata")
    signal.notify(turn="ajob_trusted")
    before_claim = await asyncio.wait_for(signal.wait(held["runner-a"], 30, host="runner-a"), 1)
    signal.claim_answered("runner-a", claimed="ajob_trusted")
    signal.notify(turn="ajob_third")
    return held, before_claim


async def test_a_host_that_still_owes_an_answer_leaves_a_later_change_its_wake_up():
    """Behind on the third chat, runner-a claims at once, and the third chat's wake-up stays.

    So the Kata-capable host, back with a token from before every chat, is
    still woken.
    """
    signal = WorkSignal()
    held, before_claim = await _a_third_chat_after_the_trusted_one(signal)

    assert await asyncio.wait_for(signal.wait(before_claim, 30, host="runner-a"), 1) == (
        signal.token_for("runner-a")
    )
    kata = signal.wait(held["runner-kata"], 30, host="runner-kata")
    assert await asyncio.wait_for(kata, 1) == signal.token_for("runner-kata")
    signal.claim_answered("runner-kata", claimed="ajob_kata")
    signal.claim_answered("runner-a", claimed="ajob_third")
    assert open_changes(signal) == 0


async def test_a_host_that_took_a_later_turn_still_answers_for_the_change_it_was_woken_for():
    """runner-a takes the third chat, then finds nothing: that wakes the Kata-capable host."""
    signal = WorkSignal()
    held, before_claim = await _a_third_chat_after_the_trusted_one(signal)
    await asyncio.wait_for(signal.wait(before_claim, 30, host="runner-a"), 1)
    signal.claim_answered("runner-a", claimed="ajob_third")
    kata = asyncio.create_task(signal.wait(held["runner-kata"], 30, host="runner-kata"))
    await asyncio.sleep(0.01)
    assert not kata.done(), "the third chat's turn is taken, so nothing is kept for it"

    signal.claim_answered("runner-a", claimed=None)

    assert await asyncio.wait_for(kata, 1) == signal.token_for("runner-kata")


async def test_the_turns_a_host_takes_give_it_no_longer_to_answer_for_its_wake_up(
    monkeypatch: pytest.MonkeyPatch,
):
    """Review of #1292: each turn runner-a took gave it another second to answer.

    It owes the Kata chat an answer, then takes three more chats, each less than
    ``CLAIM_ANSWER_S`` after the last, and each closes the wake-up its chat
    kept. A second after runner-a was woken, the Kata chat's change is passed
    on all the same, so the Kata-capable host is woken when it is back.
    """
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(work_signal, "time", SimpleNamespace(monotonic=lambda: clock.now))
    signal = WorkSignal()
    held = {host: signal.token_for(host) for host in ("runner-a", "runner-kata")}
    signal.notify(turn="ajob_kata")
    signal.notify(turn="ajob_trusted")
    token = await asyncio.wait_for(signal.wait(held["runner-a"], 30, host="runner-a"), 1)
    signal.claim_answered("runner-a", claimed="ajob_trusted")
    for turn in ("ajob_3", "ajob_4", "ajob_5"):
        clock.now += 0.4 * work_signal.CLAIM_ANSWER_S
        signal.notify(turn=turn)
        token = await asyncio.wait_for(signal.wait(token, 30, host="runner-a"), 1)
        signal.claim_answered("runner-a", claimed=turn)

    kata = signal.wait(held["runner-kata"], 30, host="runner-kata")
    assert await asyncio.wait_for(kata, 1) == signal.token_for("runner-kata")


async def test_two_changes_no_host_was_parked_for_wake_two_late_hosts():
    """One wake-up kept per change, not one for all of them."""
    signal = WorkSignal()
    held = {host: signal.token_for(host) for host in ("runner-a", "runner-b")}
    signal.notify(turn="ajob_one")
    signal.notify(turn="ajob_two")

    for host, token in held.items():
        assert await asyncio.wait_for(signal.wait(token, 30, host=host), 1) == (
            signal.token_for(host)
        )


async def test_a_kept_wake_up_whose_turn_was_taken_wakes_no_one():
    """A timeout's claim took the turn first: the late host is not sent to claim it again."""
    signal = WorkSignal()
    held = signal.token_for("runner-a")
    signal.notify(turn="ajob_new")
    signal.claim_answered("runner-z", claimed="ajob_new")

    late = asyncio.create_task(signal.wait(held, 30, host="runner-a"))
    await asyncio.sleep(0.01)

    assert not late.done()
    late.cancel()


async def test_a_kept_wake_up_lasts_no_longer_than_a_claim_in_flight(
    monkeypatch: pytest.MonkeyPatch,
):
    """Past a claim's own timeout nobody is left to wake with it."""
    monkeypatch.setattr(work_signal, "SPARE_KEPT_S", -1.0)
    signal = WorkSignal()
    held = signal.token_for("runner-a")
    signal.notify(turn="ajob_new")

    late = asyncio.create_task(signal.wait(held, 30, host="runner-a"))
    await asyncio.sleep(0.01)

    assert not late.done()
    late.cancel()


async def test_a_change_every_host_tried_still_wakes_a_host_whose_claim_was_in_flight():
    """Its claim began before the change, so it may have missed the turn: it claims at once."""
    signal = WorkSignal()
    in_flight = signal.token_for("runner-b")
    parked = await _park(signal, ["runner-a"])
    signal.notify(turn="ajob_new")
    assert await _woken(parked) == ["runner-a"]
    signal.claim_answered("runner-a", claimed=None)
    assert open_changes(signal) == 0

    assert await asyncio.wait_for(signal.wait(in_flight, 30, host="runner-b"), 1) == (
        signal.token_for("runner-b")
    )


def test_a_wake_up_is_kept_as_long_as_a_claim_in_flight_may_take() -> None:
    """``SPARE_KEPT_S`` is the timeout of the host's claim, so its host is back by then."""
    timeouts: list[dict[str, float]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"])
        return httpx.Response(200, content=b"null")

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        claimed = host_control.claim_payload(
            base_url="http://control-plane",
            host_credential="aht.host",
            worker_id="w",
            lease_ttl=120.0,
            client=client,
        )
    assert claimed is None
    assert set(timeouts[0].values()) == {work_signal.SPARE_KEPT_S}


async def test_changes_every_host_tried_keep_one_wake_up_between_them():
    """Review of #1289: one claim covers every change closed before it, as before that PR.

    Each change closes with every waiting host tried while two hosts' claims
    are in flight. The first of them back is still woken, for the newest; the
    second finds nothing kept and parks.
    """
    signal = WorkSignal()
    in_flight = {host: signal.token_for(host) for host in ("runner-b", "runner-c")}
    for index in range(5):
        parked = await _park(signal, ["runner-a"])
        signal.notify(turn=f"ajob_{index}")
        assert await _woken(parked) == ["runner-a"]
        signal.claim_answered("runner-a", claimed=None)
    assert open_changes(signal) == 0

    first = signal.wait(in_flight["runner-b"], 30, host="runner-b")
    assert await asyncio.wait_for(first, 1) == signal.token_for("runner-b")
    second = asyncio.create_task(signal.wait(in_flight["runner-c"], 30, host="runner-c"))
    await asyncio.sleep(0.01)
    assert not second.done()
    second.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await second
    assert kept_wake_ups(signal) == 0


async def test_changes_that_close_out_of_order_keep_the_wake_up_for_the_newest():
    """Review of #1292: an older change that closed last dropped the newer one's wake-up.

    runner-a is woken for the first change, runner-c's claim goes out, and
    runner-b is woken for the second. runner-b finds nothing before runner-a
    does, so the second change closes first. runner-c's claim began before the
    second change and may have missed its turn, so runner-c is woken when it
    is back.
    """
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a"])
    signal.notify(turn="ajob_1")
    assert await _woken(parked) == ["runner-a"]
    in_flight = signal.token_for("runner-c")
    parked = await _park(signal, ["runner-b"])
    signal.notify(turn="ajob_2")
    assert await _woken(parked) == ["runner-b"]

    signal.claim_answered("runner-b", claimed=None)
    signal.claim_answered("runner-a", claimed=None)

    assert open_changes(signal) == 0
    assert kept_wake_ups(signal) == 1, "still one between them"
    assert await asyncio.wait_for(signal.wait(in_flight, 30, host="runner-c"), 1) == (
        signal.token_for("runner-c")
    )


async def test_kept_wake_ups_past_their_time_or_whose_turn_was_taken_are_dropped(
    monkeypatch: pytest.MonkeyPatch,
):
    """The rest keep their order: a late host takes the oldest it may use."""
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(work_signal, "time", SimpleNamespace(monotonic=lambda: clock.now))
    signal = WorkSignal()

    def notify_at(at: float, turn: str) -> None:
        clock.now = at
        signal.notify(turn=turn)

    held = signal.token_for("runner-a")
    notify_at(100.0, "ajob_1")
    notify_at(110.0, "ajob_2")
    after_two = signal.token_for("runner-b")
    notify_at(120.0, "ajob_3")
    notify_at(125.0, "ajob_4")
    signal.claim_answered("runner-z", claimed="ajob_3")
    clock.now = 100.0 + work_signal.SPARE_KEPT_S + 5

    # The first change's wake-up is past its time: the late host is woken for the second.
    assert await asyncio.wait_for(signal.wait(held, 30, host="runner-a"), 1) == (
        signal.token_for("runner-a")
    )
    assert kept_wake_ups(signal) == 1, "the third change's turn was taken"
    # The fourth change's is still kept, for a host that saw the second.
    assert await asyncio.wait_for(signal.wait(after_two, 30, host="runner-b"), 1) == (
        signal.token_for("runner-b")
    )
    assert kept_wake_ups(signal) == 0


async def test_a_host_that_claimed_since_the_change_is_not_woken_for_it_again():
    """Every waiting host has tried: the work is left to the timeouts."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a"])
    signal.notify(turn="ajob_new")
    assert await _woken(parked) == ["runner-a"]
    # Its claim found nothing, and it waits again with the token it was given.
    again = asyncio.create_task(signal.wait(signal.token_for("runner-a"), 30, host="runner-a"))
    await asyncio.sleep(0)

    signal.claim_answered("runner-a", claimed=None)

    await asyncio.sleep(0.01)
    assert not again.done()
    again.cancel()


async def test_with_no_change_a_wait_ends_at_its_timeout_with_the_same_token():
    signal = WorkSignal()
    current = signal.token
    assert await signal.wait(current, 0.01) == current


async def test_a_notification_or_a_reset_of_the_listener_releases_parked_waits():
    """Either way a host claims to find out; missing work costs it a whole wait."""
    signal = WorkSignal()
    for wake in (
        lambda: signal.notified(""),
        lambda: signal.reset(listening=True),
        lambda: signal.reset(listening=False),
    ):
        current = signal.token
        parked = asyncio.create_task(signal.wait(current, 30))
        await asyncio.sleep(0)
        wake()
        assert await asyncio.wait_for(parked, 1) != current


async def test_a_reset_wakes_every_waiting_host_and_answers_every_token_in_flight():
    """What went unheard may have been any host's, or every host's."""
    signal = WorkSignal()
    hosts = ["runner-a", "runner-b", "runner-c"]
    in_flight = signal.token_for("runner-d")
    parked = await _park(signal, hosts)

    signal.reset(listening=True)

    assert await _woken(parked) == hosts
    assert await asyncio.wait_for(signal.wait(in_flight, 30, host="runner-d"), 1) != in_flight


async def test_work_only_one_host_can_take_wakes_only_that_host():
    """A retained conversation's turn costs the other hosts no claim."""
    signal = WorkSignal()
    held = {host: signal.token_for(host) for host in ("runner-a", "runner-b")}
    parked = {
        host: asyncio.create_task(signal.wait(token, 30, host=host)) for host, token in held.items()
    }
    await asyncio.sleep(0)

    signal.notified("runner-a")

    assert await asyncio.wait_for(parked["runner-a"], 1) != held["runner-a"]
    await asyncio.sleep(0)
    assert not parked["runner-b"].done()
    assert signal.token_for("runner-b") == held["runner-b"]

    signal.notified("")

    assert await asyncio.wait_for(parked["runner-b"], 1) != held["runner-b"]


async def test_work_for_a_host_queued_while_it_claimed_answers_its_next_wait():
    signal = WorkSignal()
    held_before_claim = signal.token_for("runner-a")
    signal.notify("runner-a")
    assert (
        await asyncio.wait_for(signal.wait(held_before_claim, 30, host="runner-a"), 1)
        != held_before_claim
    )


async def test_a_wait_that_names_no_host_is_released_by_every_change():
    signal = WorkSignal()
    current = signal.token
    parked = asyncio.create_task(signal.wait(current, 30))
    await asyncio.sleep(0)
    signal.notify("runner-a")
    assert await asyncio.wait_for(parked, 1) != current
