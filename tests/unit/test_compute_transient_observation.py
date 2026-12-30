"""One slow provider answer does not stop a server's new sandboxes."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from tests.support.storage import partial_storage

from cloud_agent.application.compute.compute_creation_progress import CREATION_PATIENCE_SECONDS
from cloud_agent.application.compute.server_queries import ServerQueries
from cloud_agent.domain.compute import OBSERVATION_FRESH_SECONDS, observation_error_blocks
from cloud_agent.ports.external.compute_provider import ProviderCapabilities
from cloud_agent.storage._sql.compute_admission import compute_admission

NOW = datetime(2026, 12, 20, 5, 0, tzinfo=UTC)
FRESH = NOW - timedelta(seconds=150)
AGED = NOW - timedelta(seconds=OBSERVATION_FRESH_SECONDS + 1)


@pytest.mark.parametrize(
    ("error", "blocks"),
    [
        (None, False),
        ("temporarily_unavailable", False),
        ("rate_limited", False),
        # The control plane failed, not the server.
        ("internal_error", False),
        ("credential_invalid", True),
        ("result_unknown", True),
        ("not_found", True),
    ],
)
def test_only_a_missed_answer_is_transient(error, blocks):
    assert observation_error_blocks(error) is blocks


def _admission(
    error: str | None = None, observed_at: datetime = FRESH, **read: object
) -> tuple[bool, bool]:
    return compute_admission(
        {
            "id": "allocation-a",
            "held": False,
            "all_held": False,
            "policy": {},
            "database_now": NOW,
            "desired_state": "present",
            "scope_complete": True,
            "observed_state": "ready",
            "release_committed_at": None,
            "observation_error": error,
            "lease_managed": True,
            "expiration_known": True,
            "observed_at": observed_at,
            "expires_at": NOW + timedelta(days=7),
            **read,
        }
    )


def test_a_timed_out_read_keeps_new_sandboxes_until_the_last_read_ages_out():
    assert _admission(None, FRESH) == (True, True)
    assert _admission("temporarily_unavailable", FRESH) == (True, True)
    assert _admission("rate_limited", FRESH) == (True, True)
    # A provider that stays silent still stops them, by the same age rule as
    # a server nobody read at all; existing chats keep running.
    assert _admission("temporarily_unavailable", AGED) == (False, True)
    assert _admission(None, AGED) == (False, True)


def test_any_other_read_failure_still_stops_new_sandboxes_at_once():
    assert _admission("credential_invalid", FRESH) == (False, True)
    assert _admission("result_unknown", FRESH) == (False, True)


def test_a_server_read_in_part_or_with_no_known_end_takes_no_new_sandbox():
    assert _admission(scope_complete=False) == (False, True)
    unknown_end = {"expiration_known": False, "expires_at": None}
    assert _admission(**unknown_end) == (False, True)
    # Without a lease there is no end to know.
    assert _admission(**unknown_end, lease_managed=False) == (True, True)


def test_a_server_that_is_not_ready_keeps_its_chats_until_it_has_ended():
    assert _admission(observed_state="provisioning") == (False, True)
    for ended in ("failed", "terminated", "absent"):
        assert _admission(observed_state=ended) == (False, False)


def _card(provider_id: str = "cloudlab", **row: object) -> list[dict[str, str]]:
    capabilities = ProviderCapabilities(acquisition_modes=("attach",))
    entry = SimpleNamespace(
        label="CloudLab", provider=SimpleNamespace(capabilities=lambda: capabilities)
    )
    queries = ServerQueries(
        store=partial_storage(compute_resources=SimpleNamespace()),
        registry=SimpleNamespace(entries={"cloudlab": entry, "existing_ssh": entry}),
        secrets=SimpleNamespace(configured=True),
        observation_seconds=lambda: 120,
    )
    view = queries.allocation_view(
        {
            "id": "allocation-a",
            "name": "cloudlab-fast25",
            "provider_id": provider_id,
            "revision": 1,
            "external_id": "experiment-a",
            "observed_state": "ready",
            "observed_at": FRESH,
            "observation_error": None,
            **row,
        },
        now=NOW,
    )
    return [r for r in view["blocked_reasons"] if r["code"] == "observation_stale"]


def test_the_card_stays_quiet_while_a_missed_answer_changes_nothing():
    assert _card() == []
    assert _card(observation_error="temporarily_unavailable") == []


def test_the_card_names_who_is_not_answering_and_that_reads_continue():
    assert _card(observation_error="temporarily_unavailable", observed_at=AGED) == [
        {
            "code": "observation_stale",
            "message": "CloudLab is not answering. Cloud Agent keeps retrying, and new "
            "sandboxes wait until it answers.",
        }
    ]
    [ssh] = _card("existing_ssh", observation_error="temporarily_unavailable", observed_at=AGED)
    assert ssh["message"].startswith("This server is not answering.")


def test_the_card_does_not_blame_the_server_for_an_internal_error():
    assert _card(observation_error="internal_error") == []
    [reason] = _card(observation_error="internal_error", observed_at=AGED)
    assert reason["message"].startswith("The last status read from CloudLab failed.")


def test_the_card_reports_any_other_failure_at_once():
    [reason] = _card(observation_error="credential_invalid")
    assert reason["message"] == (
        "The last status read from CloudLab failed. Cloud Agent keeps retrying, and new "
        "sandboxes wait until a read succeeds."
    )
    # A server whose machine is gone has nothing left to read.
    assert _card(observation_error="credential_invalid", observed_state="terminated") == []


def test_a_server_being_created_waits_as_long_as_its_creation_does():
    # Never read yet: the patience counts from its creation, and nothing waits on it.
    creating = {"observed_state": "pending", "observed_at": None}
    early = NOW - timedelta(minutes=5)
    assert _card(observation_error="temporarily_unavailable", created_at=early, **creating) == []
    late = NOW - timedelta(seconds=CREATION_PATIENCE_SECONDS + 1)
    assert _card(observation_error="temporarily_unavailable", created_at=late, **creating) == [
        {
            "code": "observation_stale",
            "message": "CloudLab is not answering. Cloud Agent keeps retrying, and the server "
            "is set up once it answers.",
        }
    ]
