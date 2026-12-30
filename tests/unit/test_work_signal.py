"""The signal idle hosts wait on."""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from typing import TYPE_CHECKING

import httpx
from tests.support.observers import kept_wake_ups, open_changes

from cloud_agent.workers import work_signal
from cloud_agent.workers.work_signal import WorkSignal
from cloud_agent_host.service import host_control

if TYPE_CHECKING:
    import pytest


async def _park(
    signal: WorkSignal,
    hosts: list[str],
    *,
    timeout: float = 30,
    room: dict[str, float] | None = None,
) -> dict:
    """Park one wait per host; earlier hosts' waits end sooner."""
    parked = {
        host: asyncio.create_task(
            signal.wait(
                signal.token_for(host),
                timeout + index,
                host=host,
                room=(room or {}).get(host, 0.0),
            )
        )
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
    current = signal.token_for("runner-a")
    assert await asyncio.wait_for(signal.wait(None, 30, host="runner-a"), 1) == current
    # From an earlier process: what changed since is unknown.
    earlier = WorkSignal().token_for("runner-a")
    assert await asyncio.wait_for(signal.wait(earlier, 30, host="runner-a"), 1) == current


async def test_work_queued_while_the_host_claimed_answers_its_next_wait():
    signal = WorkSignal()
    held_before_claim = signal.token_for("runner-a")
    signal.notified(":ajob_new")
    answer = await asyncio.wait_for(signal.wait(held_before_claim, 30, host="runner-a"), 1)
    assert answer == signal.token_for("runner-a") != held_before_claim


async def test_work_any_host_may_take_wakes_one_waiting_host_not_every_one():
    """A thousand idle hosts spent a thousand claims on every new conversation."""
    signal = WorkSignal()
    timeouts = {"runner-a": 20, "runner-b": 3, "runner-c": 9}
    held = {host: signal.token_for(host) for host in timeouts}
    parked = {
        host: asyncio.create_task(signal.wait(held[host], timeout, host=host))
        for host, timeout in timeouts.items()
    }
    await asyncio.sleep(0)

    signal.notified(":ajob_new")

    assert await _woken(parked) == ["runner-b"], "the wait that ends soonest"
    assert await parked["runner-b"] == signal.token_for("runner-b") != held["runner-b"]
    assert all(signal.token_for(host) != held[host] for host in timeouts)
    _cancel(parked)


async def test_work_any_host_may_take_wakes_the_host_with_the_most_room():
    """Though the small host's wait ends sooner, and then the next one by room."""
    signal = WorkSignal()
    room = {"runner-small": 8.0, "runner-large": 32.0, "runner-medium": 16.0}
    parked = await _park(signal, list(room), room=room)

    signal.notified(":ajob_1")
    assert await _woken(parked) == ["runner-large"]

    # One that arrives before the woken host has answered does not wait for it.
    signal.notified(":ajob_2")
    assert await _woken(parked) == ["runner-large", "runner-medium"]
    _cancel(parked)


async def _new_chat_wakes(signal: WorkSignal, turn: str, *, taken_by: str) -> list[str]:
    """The hosts a new chat wakes, in order, when only ``taken_by`` can take it."""
    parked = await _park(
        signal, ["runner-small", "runner-large"], room={"runner-small": 8.0, "runner-large": 32.0}
    )
    signal.notified(f":{turn}")
    asked: list[str] = []
    while taken_by not in asked:
        [host] = [host for host in await _woken(parked) if host not in asked]
        asked.append(host)
        signal.claim_answered(host, claimed=turn if host == taken_by else None)
    _cancel(parked)
    await asyncio.sleep(0)
    return asked


async def test_a_large_host_that_takes_no_new_chat_holds_up_one_a_minute_not_each(
    monkeypatch: pytest.MonkeyPatch,
):
    """Paused, say: it is asked last until its minute is over, or it takes a chat."""
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(work_signal, "time", SimpleNamespace(monotonic=lambda: clock.now))
    signal = WorkSignal()
    both = ["runner-large", "runner-small"]

    assert await _new_chat_wakes(signal, "ajob_1", taken_by="runner-small") == both
    assert await _new_chat_wakes(signal, "ajob_2", taken_by="runner-small") == ["runner-small"]

    clock.now += work_signal.PASSED_OVER_S
    assert await _new_chat_wakes(signal, "ajob_3", taken_by="runner-small") == both
    clock.now += work_signal.PASSED_OVER_S
    assert await _new_chat_wakes(signal, "ajob_4", taken_by="runner-large") == ["runner-large"]

    # Only the large one can take this: it is still asked, and is then first again.
    assert await _new_chat_wakes(signal, "ajob_5", taken_by="runner-small") == both
    assert await _new_chat_wakes(signal, "ajob_6", taken_by="runner-large") == both[::-1]
    assert await _new_chat_wakes(signal, "ajob_7", taken_by="runner-large") == ["runner-large"]


async def test_a_large_host_too_slow_to_answer_is_woken_after_the_rest(
    monkeypatch: pytest.MonkeyPatch,
):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(work_signal, "time", SimpleNamespace(monotonic=lambda: clock.now))
    signal = WorkSignal()
    room = {"runner-small": 8.0, "runner-large": 32.0}
    parked = await _park(signal, list(room), room=room)
    signal.notified(":ajob_1")
    assert await _woken(parked) == ["runner-large"]

    clock.now += work_signal.CLAIM_ANSWER_S
    signal.claim_answered("runner-other", claimed=None)
    assert await _woken(parked) == ["runner-large", "runner-small"]
    signal.claim_answered("runner-small", claimed="ajob_1")
    signal.claim_answered("runner-large", claimed=None)

    assert await _new_chat_wakes(signal, "ajob_2", taken_by="runner-small") == ["runner-small"]


async def test_a_turn_no_host_takes_says_nothing_about_the_hosts_asked():
    """The end of a turn is announced as well, and there is nothing to claim for it."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-large"], room={"runner-large": 32.0})
    signal.notified(":ajob_ended")
    assert await _woken(parked) == ["runner-large"]
    signal.claim_answered("runner-large", claimed=None)
    assert open_changes(signal) == 0

    assert await _new_chat_wakes(signal, "ajob_new", taken_by="runner-large") == ["runner-large"]


async def test_a_follow_up_wakes_its_own_host_however_little_room_it_has():
    signal = WorkSignal()
    parked = await _park(signal, ["runner-large", "runner-small"], room={"runner-large": 32.0})

    signal.notified("runner-small")

    assert await _woken(parked) == ["runner-small"]
    _cancel(parked)


async def test_work_is_never_stranded_behind_hosts_that_cannot_take_it():
    """Each empty claim wakes one more host, until the one that can take it claims."""
    signal = WorkSignal()
    hosts = [f"runner-{index}" for index in range(6)]
    able = "runner-4"
    parked = await _park(signal, hosts)
    signal.notified(":ajob_new")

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
    signal.notified(":ajob_new")
    assert await _woken(parked) == ["runner-a"]

    signal.claim_answered("runner-z", claimed="ajob_new")
    signal.claim_answered("runner-a", claimed=None)

    assert await _woken(parked) == ["runner-a"]
    _cancel(parked)


async def test_a_turn_taken_closes_only_the_change_that_announced_it():
    """Codex's ordering: a Kata-only chat, then a trusted one, each wake a non-Kata host."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a", "runner-b", "runner-kata"])
    signal.notified(":ajob_kata")
    signal.notified(":ajob_trusted")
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
    signal.notified(":ajob_kata")
    signal.notified(":ajob_trusted")

    signal.claim_answered("runner-a", claimed="ajob_trusted")
    signal.claim_answered("runner-b", claimed=None)
    assert await _woken(parked) == ["runner-a", "runner-b"], "the trusted chat is taken"

    signal.claim_answered("runner-a", claimed=None)

    assert await _woken(parked) == ["runner-a", "runner-b", "runner-kata"]
    _cancel(parked)


async def test_a_payload_names_the_turn_any_host_may_take():
    """``:`` and the job's id; a host name cannot start with ``:``."""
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
    signal.notified(":ajob_unclaimable")
    assert await _woken(parked) == ["runner-a"]

    signal.claim_answered("runner-a", claimed=None)

    assert open_changes(signal) == 0
    monkeypatch.setattr(work_signal, "OPEN_CHANGES", 3)
    for index in range(5):
        signal.notified(f":ajob_{index}")
    assert open_changes(signal) == 3, "past the limit the oldest is forgotten"


async def test_a_woken_host_that_never_answers_is_passed_over(monkeypatch: pytest.MonkeyPatch):
    """It stopped, or an environment test took its slot: the next host is woken anyway."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a", "runner-b", "runner-c"])
    signal.notified(":ajob_new")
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
    signal.notified(":ajob_new")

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
    """Codex on #1253: a Kata-only chat, then a trusted one, while every claim is in flight."""
    signal = WorkSignal()
    held = {host: signal.token_for(host) for host in ("runner-a", "runner-kata")}
    signal.notified(":ajob_kata")
    signal.notified(":ajob_trusted")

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
    """The review of #1289: the Kata and trusted chats as above, then a third."""
    held = {host: signal.token_for(host) for host in ("runner-a", "runner-kata")}
    signal.notified(":ajob_kata")
    signal.notified(":ajob_trusted")
    before_claim = await asyncio.wait_for(signal.wait(held["runner-a"], 30, host="runner-a"), 1)
    signal.claim_answered("runner-a", claimed="ajob_trusted")
    signal.notified(":ajob_third")
    return held, before_claim


async def test_a_host_that_still_owes_an_answer_leaves_a_later_change_its_wake_up():
    """Behind on the third chat, runner-a claims at once, and the third chat's wake-up stays."""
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
    """Review of #1292: each turn runner-a took gave it another second to answer."""
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(work_signal, "time", SimpleNamespace(monotonic=lambda: clock.now))
    signal = WorkSignal()
    held = {host: signal.token_for(host) for host in ("runner-a", "runner-kata")}
    signal.notified(":ajob_kata")
    signal.notified(":ajob_trusted")
    token = await asyncio.wait_for(signal.wait(held["runner-a"], 30, host="runner-a"), 1)
    signal.claim_answered("runner-a", claimed="ajob_trusted")
    for turn in ("ajob_3", "ajob_4", "ajob_5"):
        clock.now += 0.4 * work_signal.CLAIM_ANSWER_S
        signal.notified(f":{turn}")
        token = await asyncio.wait_for(signal.wait(token, 30, host="runner-a"), 1)
        signal.claim_answered("runner-a", claimed=turn)

    kata = signal.wait(held["runner-kata"], 30, host="runner-kata")
    assert await asyncio.wait_for(kata, 1) == signal.token_for("runner-kata")


async def test_two_changes_no_host_was_parked_for_wake_two_late_hosts():
    """One wake-up kept per change, not one for all of them."""
    signal = WorkSignal()
    held = {host: signal.token_for(host) for host in ("runner-a", "runner-b")}
    signal.notified(":ajob_one")
    signal.notified(":ajob_two")

    for host, token in held.items():
        assert await asyncio.wait_for(signal.wait(token, 30, host=host), 1) == (
            signal.token_for(host)
        )


async def test_a_kept_wake_up_whose_turn_was_taken_wakes_no_one():
    """A timeout's claim took the turn first: the late host is not sent to claim it again."""
    signal = WorkSignal()
    held = signal.token_for("runner-a")
    signal.notified(":ajob_new")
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
    signal.notified(":ajob_new")

    late = asyncio.create_task(signal.wait(held, 30, host="runner-a"))
    await asyncio.sleep(0.01)

    assert not late.done()
    late.cancel()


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
            attestation={},
            client=client,
        )
    assert claimed is None
    assert set(timeouts[0].values()) == {work_signal.SPARE_KEPT_S}


async def test_changes_every_host_tried_keep_one_wake_up_between_them():
    """Review of #1289: one claim covers every change closed before it, as before that PR."""
    signal = WorkSignal()
    in_flight = {host: signal.token_for(host) for host in ("runner-b", "runner-c")}
    for index in range(5):
        parked = await _park(signal, ["runner-a"])
        signal.notified(f":ajob_{index}")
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
    """Review of #1292: an older change that closed last dropped the newer one's wake-up."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a"])
    signal.notified(":ajob_1")
    assert await _woken(parked) == ["runner-a"]
    in_flight = signal.token_for("runner-c")
    parked = await _park(signal, ["runner-b"])
    signal.notified(":ajob_2")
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
        signal.notified(f":{turn}")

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
    signal.notified(":ajob_new")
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
    current = signal.token_for("runner-a")
    assert await signal.wait(current, 0.01, host="runner-a") == current


async def test_a_notification_or_a_reset_of_the_listener_releases_parked_waits():
    """Either way a host claims to find out; missing work costs it a whole wait."""
    signal = WorkSignal()
    for wake in (
        lambda: signal.notified(":ajob_new"),
        lambda: signal.reset(listening=True),
        lambda: signal.reset(listening=False),
    ):
        current = signal.token_for("runner-a")
        parked = asyncio.create_task(signal.wait(current, 30, host="runner-a"))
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

    signal.notified(":ajob_new")

    assert await asyncio.wait_for(parked["runner-b"], 1) != held["runner-b"]


async def test_work_for_a_host_queued_while_it_claimed_answers_its_next_wait():
    signal = WorkSignal()
    held_before_claim = signal.token_for("runner-a")
    signal.notified("runner-a")
    assert (
        await asyncio.wait_for(signal.wait(held_before_claim, 30, host="runner-a"), 1)
        != held_before_claim
    )
