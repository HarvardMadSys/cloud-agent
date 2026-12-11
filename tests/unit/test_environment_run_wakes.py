"""Environment runs announced to idle hosts on the work channel.

The writer that queues an environment run, a test or a prebuild, announces it
once its transaction has committed (``!`` and the run's id). Every idle host
asked for one every five seconds before; now each asks when its wait's answer
names a run announced after its own last claim that found none, and otherwise
once a minute (``test_environment_claim_clock.py``). What the signal has to
hold:

* a wait's answer names the newest announced run no claim has taken, and a run
  taken is named no more;
* an announcement wakes one waiting host that claims environment runs and runs
  none, the one whose wait ends soonest, and no host that runs one or has never
  claimed one;
* whatever was queued while nothing here listened, at the start or across a
  lost listener, is named to every host once.

The writers and the listener are in the ``dbtest`` tier
(``tests/integration/storage/test_environment_run_announcements.py``).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests.unit.test_work_signal import _cancel, _park, _woken

from cloud_agent.ports.change_wakes import WORK_CHANNEL, environment_run_payload
from cloud_agent.storage.repositories.change_wakes import notifications
from cloud_agent.workers import work_signal
from cloud_agent.workers.change_wakes import NotifyOutbox, ProcessWakes
from cloud_agent.workers.job_event_signal import JobEventSignal
from cloud_agent.workers.owner_change_signal import OwnerChangeSignal
from cloud_agent.workers.work_signal import WorkSignal

if TYPE_CHECKING:
    import pytest


def _number(token: str | None) -> int:
    """The announcement a wait's answer names, within its process."""
    assert token is not None
    return int(token.rpartition(":")[2])


def _free(signal: WorkSignal, *hosts: str) -> None:
    """Each host's last environment claim found nothing: it may take a run."""
    for host in hosts:
        signal.environment_claim_answered(host, claimed=None)


async def test_a_run_announced_wakes_the_free_environment_host_whose_wait_ends_soonest():
    signal = WorkSignal()
    _free(signal, "runner-b", "runner-c")
    # runner-a's wait ends soonest, but it has never claimed an environment run.
    parked = await _park(signal, ["runner-a", "runner-b", "runner-c"])
    before = signal.environment_token()

    signal.notified(environment_run_payload("erun_1"))

    assert await _woken(parked) == ["runner-b"]
    assert _number(signal.environment_token()) > _number(before)
    _cancel(parked)


async def test_a_host_running_an_environment_run_is_not_woken_for_the_next():
    """It asks again only once its run is over; its claim that finds nothing frees it."""
    signal = WorkSignal()
    signal.environment_claim_answered("runner-a", claimed="erun_1")
    parked = await _park(signal, ["runner-a"])
    signal.notified(environment_run_payload("erun_2"))
    assert await _woken(parked) == []

    _free(signal, "runner-a")
    signal.notified(environment_run_payload("erun_3"))
    assert await _woken(parked) == ["runner-a"]


async def test_a_run_no_free_host_waits_for_is_named_in_the_next_answers():
    """No host is woken, and none is sent a wake-up meant for a turn."""
    signal = WorkSignal()
    parked = await _park(signal, ["runner-a"])
    held = signal.token_for("runner-a")

    signal.notified(environment_run_payload("erun_1"))

    assert await _woken(parked) == []
    assert signal.token_for("runner-a") == held, "no turn changed"
    assert _number(signal.environment_token()) == 2
    _cancel(parked)


def test_a_wait_answer_names_the_newest_run_no_claim_has_taken():
    signal = WorkSignal()
    start = signal.environment_token()
    signal.notified(environment_run_payload("erun_1"))
    one = signal.environment_token()
    signal.notified(environment_run_payload("erun_2"))
    two = signal.environment_token()
    assert _number(start) < _number(one) < _number(two)

    signal.environment_claim_answered("runner-a", claimed="erun_2")
    assert signal.environment_token() == one, "the run taken is named no more"
    signal.environment_claim_answered("runner-b", claimed="erun_1")
    assert signal.environment_token() == start
    signal.environment_claim_answered("runner-c", claimed=None)
    assert signal.environment_token() == start, "a claim that took nothing closes nothing"


def test_what_was_queued_while_nothing_listened_is_named_to_every_host_once():
    """At the start, and after a lost listener, under a process name no host has seen."""
    signal = WorkSignal()
    assert signal.environment_token() is not None
    before = signal.environment_token()
    signal.reset(listening=True)
    after = signal.environment_token()
    assert after is not None and after.rpartition(":")[0] != before.rpartition(":")[0]


def test_only_a_payload_that_names_an_environment_run_announces_one():
    signal = WorkSignal()
    start = signal.environment_token()
    for payload in (":ajob_1", "runner-a", ""):
        signal.notified(payload)
    assert signal.environment_token() == start
    # One that names no run still says something was queued.
    signal.notified(environment_run_payload(""))
    assert _number(signal.environment_token()) > _number(start)


async def test_past_its_bounds_the_signal_forgets_the_oldest(monkeypatch: pytest.MonkeyPatch):
    """A run forgotten is left to the hosts' minute; a host, to its next environment claim."""
    monkeypatch.setattr(work_signal, "ENVIRONMENT_RUNS", 2)
    monkeypatch.setattr(work_signal, "ENVIRONMENT_HOSTS", 2)
    signal = WorkSignal()
    for run_id in ("erun_1", "erun_2", "erun_3"):
        signal.notified(environment_run_payload(run_id))
    signal.environment_claim_answered("runner-z", claimed="erun_3")
    signal.environment_claim_answered("runner-z", claimed="erun_2")
    assert signal.environment_token() is None, "the start's entry and erun_1 were forgotten"

    _free(signal, "runner-a", "runner-b", "runner-c")
    parked = await _park(signal, ["runner-a", "runner-b", "runner-c"])
    signal.notified(environment_run_payload("erun_4"))
    assert await _woken(parked) == ["runner-b"], "runner-a was heard from longest ago"
    _cancel(parked)


async def test_a_committed_run_is_announced_here_at_once_and_held_for_the_others():
    signal = WorkSignal()
    outbox = NotifyOutbox()
    wakes = ProcessWakes(outbox)
    wakes.serve(job_events=JobEventSignal(), owner_changes=OwnerChangeSignal(), work=signal)
    before = signal.environment_token()

    await wakes.committed(environment_runs=["erun_1"])

    assert _number(signal.environment_token()) > _number(before)
    assert outbox.take() == ([WORK_CHANNEL], ["!erun_1"])
    # Without a signal to serve (the relay), it is only held for the others.
    relay = NotifyOutbox()
    await ProcessWakes(relay).committed(environment_runs=["erun_2"])
    assert relay.take() == ([WORK_CHANNEL], ["!erun_2"])


def test_a_store_without_a_process_notifier_announces_on_the_work_channel():
    """What ``PostgresChangeWakes`` sends, as the listener reads it."""
    channels, payloads = notifications((), (), environment_runs=("erun_1",))
    assert (channels, payloads) == ([WORK_CHANNEL], ["!erun_1"])
    signal = WorkSignal()
    before = signal.environment_token()
    signal.notified(payloads[0])
    assert _number(signal.environment_token()) > _number(before)
