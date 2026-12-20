"""A server being created keeps its progress while its provider misses a few reads.

On staging a new CloudLab server took ten minutes to boot, and its operation
said "CloudLab ... did not answer within 60 seconds." most of that time: each
slow read replaced the progress message, and its reason stayed after the next
good read, since operation results are merged. A missed read now keeps what the
operation said until reads have failed for ``CREATION_PATIENCE_SECONDS``, and
progress drops the reasons of earlier refusals.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from cloud_agent.application.compute_creation_progress import (
    CREATION_PATIENCE_SECONDS,
    booting_message,
    missed_read,
    progress_result,
)

NOW = datetime(2026, 12, 20, 5, 10, tzinfo=UTC)
BOOTING = "Waiting for CloudLab to boot the node. This usually takes 10 to 15 minutes."


def _acquire(**result: object) -> dict[str, object]:
    # The provider made the resource: what fails now is a read of it.
    ref = {"external_id": "experiment-a", "config": {}}
    return {"kind": "acquire", "message": BOOTING, "result": {"resource_ref": ref, **result}}


def test_the_progress_names_the_provider_and_its_usual_time():
    assert booting_message("cloudlab") == BOOTING
    assert booting_message("chameleon") == (
        "Waiting for Chameleon to boot the node. This usually takes 10 to 20 minutes."
    )
    assert booting_message("existing_ssh") == "Waiting for the provider to make the resource ready."


def test_a_missed_read_keeps_the_progress_and_starts_the_clock():
    message, result = missed_read(_acquire(), "temporarily_unavailable", "cloudlab", NOW)
    assert message == BOOTING
    assert result == {"transient_since": NOW.isoformat(), "blocked_reasons": []}
    # The run's start stays put while reads keep failing.
    later = NOW + timedelta(minutes=4)
    message, result = missed_read(
        _acquire(transient_since=NOW.isoformat()), "rate_limited", "cloudlab", later
    )
    assert (message, result["transient_since"]) == (BOOTING, NOW.isoformat())


def test_an_earlier_refusal_stands_through_a_missed_read():
    capacity = [{"code": "capacity_unavailable", "message": "No node is free."}]
    operation = {**_acquire(blocked_reasons=capacity), "message": "No node is free."}
    message, result = missed_read(operation, "temporarily_unavailable", "chameleon", NOW)
    assert (message, result["blocked_reasons"]) == ("No node is free.", capacity)


def test_reads_failing_past_the_patience_say_who_is_not_answering():
    since = NOW - timedelta(seconds=CREATION_PATIENCE_SECONDS + 60)
    message, result = missed_read(
        _acquire(transient_since=since.isoformat()), "temporarily_unavailable", "cloudlab", NOW
    )
    assert message == (
        "CloudLab has not answered for 11 minutes. Cloud Agent keeps retrying, and the server "
        "is set up once it answers."
    )
    assert result["blocked_reasons"] == [{"code": "temporarily_unavailable", "message": message}]


def test_only_a_creation_s_missed_read_is_held():
    assert missed_read(_acquire(), "capacity_unavailable", "cloudlab", NOW) is None
    assert missed_read({"kind": "extend"}, "temporarily_unavailable", "cloudlab", NOW) is None
    # A rate-limited create made nothing to read: it stays a refusal, which a
    # node move judges by its code.
    refused = {"kind": "acquire", "message": BOOTING, "result": {}}
    assert missed_read(refused, "rate_limited", "cloudlab", NOW) is None


def test_progress_drops_earlier_reasons_unless_it_states_its_own():
    assert progress_result({"kind": "acquire"}, {"external_pending": True}) == {
        "external_pending": True,
        "blocked_reasons": [],
        "transient_since": None,
    }
    own = {"blocked_reasons": [{"code": "c", "message": "m"}]}
    assert progress_result({"kind": "acquire"}, own) == {**own, "transient_since": None}
    # A good read that states empty reasons (awaiting placement does) still
    # stops the clock, so a later lone miss starts a new one.
    placed = progress_result({"kind": "acquire"}, {"blocked_reasons": []})
    assert placed["transient_since"] is None
    # A missed read keeps the clock it states.
    held = {"blocked_reasons": [], "transient_since": NOW.isoformat()}
    assert progress_result({"kind": "acquire"}, held) == held
    # Other operations keep their results as they were.
    assert progress_result({"kind": "extend"}, None) == {}
