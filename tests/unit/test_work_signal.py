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
from typing import TYPE_CHECKING

from tests.support.observers import open_changes

from cloud_agent.workers import work_signal
from cloud_agent.workers.work_signal import WAKE_HOSTS, WorkSignal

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
    monkeypatch.setattr(work_signal, "SPARE_KEPT_S", 0.0)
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
