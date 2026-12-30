"""What the control plane stores of an operation that it measured, and what it refuses."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from cloud_agent.measurement import measurement_ingest
from cloud_agent.measurement.measurement_ingest import MeasurementRejected


def _record(**overrides: Any) -> dict[str, Any]:
    """One frozen measurement, shaped as the collector emits it."""
    record: dict[str, Any] = {
        "schema_version": 3,
        "measurement_id": "msm_1",
        "interaction_id": "msm_1",
        "profiling_run_id": "run-1",
        "operation": "files.open",
        "boundary_version": 1,
        "coverage_scope": "server_request",
        "start_boundary": "control_plane.operation.selected",
        "end_boundary": "control_plane.business_result.validated",
        "producer": "control-plane",
        "producer_instance_id": "cp-1",
        "duration_us": 1234,
        "outcome": "completed",
        "collection_complete": True,
        "end_to_end_complete": False,
        "observed_at": datetime.now(UTC).isoformat(),
        "facts": {"operation": "files.open", "request_kind": "files.open"},
    }
    record.update(overrides)
    return record


def _manifest(**overrides: Any) -> dict[str, Any]:
    """One experiment manifest, as the descriptor states it."""
    run: dict[str, Any] = {
        "run_id": "run-1",
        "operations": ["files.open"],
        "target": {"sandbox_id": "asbx_1"},
        "expires_at": (datetime.now(UTC) + timedelta(minutes=30)).isoformat(),
        "config_version": 1,
        "admission_instances": [{"instance": "cp-1", "max_operations": 200}],
    }
    run.update(overrides)
    return run


@pytest.mark.parametrize("schema_version", [4], ids=["newer"])
def test_an_unknown_schema_version_is_named_as_such(schema_version: int):
    """Not knowing what a record means is different from it being malformed."""
    with pytest.raises(MeasurementRejected, match="unsupported schema_version"):
        measurement_ingest.validate_measurement(_record(schema_version=schema_version))


@pytest.mark.parametrize(
    "changes",
    [
        {"duration_us": 2**63},
        {"boundary_version": 2**31},
        {"boundary_version": -1},
        {"schema_version": 3.0},
        {"schema_version": [3]},
    ],
    ids=str,
)
def test_a_number_its_column_cannot_hold_is_refused(changes: dict[str, Any]):
    with pytest.raises(MeasurementRejected, match=next(iter(changes))):
        measurement_ingest.validate_measurement(_record(**changes))


def test_a_canonical_hash_ignores_key_order():
    """Two spellings of one document must compare equal, or a retry looks like a conflict."""
    assert measurement_ingest.canonical_hash({"a": 1, "b": 2}) == (
        measurement_ingest.canonical_hash({"b": 2, "a": 1})
    )
    assert measurement_ingest.canonical_hash({"a": 1}) != (
        measurement_ingest.canonical_hash({"a": 2})
    )


def test_a_record_over_its_byte_budget_is_refused():
    """The whole-document bound catches what the per-collection caps do not."""
    oversized = _record(facts={"kind": "x" * measurement_ingest.MAX_RECORD_BYTES})

    with pytest.raises(MeasurementRejected, match="exceeds"):
        measurement_ingest.validate_measurement(oversized)


def test_a_record_nested_deeper_than_a_response_can_be_is_refused():
    """An administrator's page of measurements repeats the whole record."""
    nested: Any = "bottom"
    for _ in range(300):
        nested = [nested]

    with pytest.raises(MeasurementRejected, match="nests deeper"):
        measurement_ingest.validate_measurement(_record(failure_stage=nested))


def test_a_record_over_its_collection_caps_is_refused():
    """A list of stages has a bound of its own, below the whole document's."""
    too_many_stages = _record(stages=[{"stage": "x"}] * (measurement_ingest.MAX_STAGES + 1))

    with pytest.raises(MeasurementRejected, match="stages exceeds"):
        measurement_ingest.validate_measurement(too_many_stages)


def test_an_offset_timestamp_is_normalized_to_utc():
    """The stored instant is one value however the producer spelled it."""
    beijing = timezone(timedelta(hours=8))
    moment = datetime(2026, 1, 2, 12, 0, tzinfo=beijing)

    stored = measurement_ingest.validate_measurement(_record(observed_at=moment.isoformat()))

    assert stored.observed_at == datetime(2026, 1, 2, 4, 0, tzinfo=UTC)


def test_a_naive_timestamp_is_refused():
    """A timezone-less instant cannot be compared with anything stored."""
    with pytest.raises(MeasurementRejected, match="timezone"):
        measurement_ingest.validate_measurement(_record(observed_at="2026-01-02T12:00:00"))


@pytest.mark.parametrize("beside", [[], ["files.open"]])
def test_a_run_that_names_the_startup_is_catalogued(beside: list[str]):
    """A deployment's configuration may name it, and so may a run that is in force."""
    named = ["attempt.startup", *beside]

    run = measurement_ingest.validate_run(_manifest(operations=named))

    assert run["operations"] == named
    if beside:
        measurement_ingest.require_record_matches_its_experiment(
            record=_record(), run=run, now=_now()
        )


def test_a_startup_is_not_an_operation_that_is_measured():
    with pytest.raises(MeasurementRejected, match="unknown operation"):
        measurement_ingest.validate_measurement(_record(operation="attempt.startup"))


def test_a_manifest_naming_an_unknown_operation_is_refused():
    """A run this deployment cannot interpret cannot be catalogued."""
    with pytest.raises(MeasurementRejected, match="unknown operations"):
        measurement_ingest.validate_run(_manifest(operations=["teleport.open"]))


@pytest.mark.parametrize(
    "changes",
    [
        {"target": {"unknown": "value"}},
        {"target": {"host": None}},
        {"admission_instances": ["not-an-object"]},
        {"admission_instances": [{"instance": "cp-1", "max_operations": 0}]},
        {"config_version": 2**31},
    ],
)
def test_a_malformed_run_manifest_is_refused(changes: dict[str, Any]):
    """Bad manifests are terminal 422s, never uncaught conversion errors."""
    with pytest.raises(MeasurementRejected):
        measurement_ingest.validate_run(_manifest(**changes))


def test_a_stored_record_keeps_no_more_than_the_whitelist_allows():
    """Validation strips before hashing, so the hash describes what is stored."""
    stored = measurement_ingest.validate_measurement(
        _record(
            facts={
                "request_kind": "files.open",
                "kind": "file",
                "entry_count": 2,
                "content": "secret",
                "path": "src/secret.py",
                "prompt": "what the user asked",
                "terminal_input": "rm -rf /",
                "env": {"TOKEN": "x"},
                "nested": {"anything": 1},
            }
        )
    )

    assert stored.record["facts"] == {
        "request_kind": "files.open",
        "kind": "file",
        "entry_count": 2,
    }
    assert stored.payload_hash == measurement_ingest.canonical_hash(stored.record)
    assert "secret" not in json.dumps(stored.record)


# ---------------------------------------------------------------------------
# The fields a distribution is grouped by have to survive the mapping
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("request_kind", ["terminal.create", "terminal.stream_attach"])
def test_a_grouping_field_is_read_from_facts(request_kind: str):
    """The collector states it there, and the requests of a terminal are told apart by it."""
    stored = measurement_ingest.validate_measurement(
        _record(
            operation="terminal.open",
            facts={"operation": "terminal.open", "request_kind": request_kind},
        )
    )

    assert stored.request_kind == request_kind


@pytest.mark.parametrize(
    "evidence",
    [
        {"truncated": True},
        {"missing_producers": ["sandbox_manager"]},
        {
            "facts": {
                "operation": "files.open",
                "request_kind": "files.open",
                "profiling_stopped": "expired",
            }
        },
        {"boundary_frozen": False},
    ],
)
def test_a_complete_summary_cannot_contradict_the_record(evidence: dict[str, Any]):
    """A partial record must never enter the successful percentile population."""
    with pytest.raises(MeasurementRejected, match="contradict"):
        measurement_ingest.validate_measurement(_record(**evidence))


def test_run_ids_are_safe_admin_path_segments():
    """A descriptor accepted for storage must have a reachable summary URL."""
    with pytest.raises(MeasurementRejected, match="run_id"):
        measurement_ingest.validate_run(_manifest(run_id="run/one"))

    with pytest.raises(MeasurementRejected, match="measurement_id"):
        measurement_ingest.validate_measurement(_record(measurement_id="msm/one"))


@pytest.mark.parametrize(
    "changes",
    [
        {"coverage_scope": "browser_interaction"},
        {"interaction_id": None},
        {"end_to_end_complete": True},
        {"producer": "sandbox_manager"},
        {"start_boundary": None},
        {"end_boundary": None},
        {"stages": [{"stage": {"not": "text"}, "duration_us": 1}]},
        {"stages": [{"stage": "read", "duration_us": 1, "children": None}]},
        {"milestones": [{"name": "ready", "offset_us": 1, "source": {"not": "text"}}]},
        {"outcome": "not-an-outcome"},
        {"duration_us": -1},
        {"measurement_id": ""},
    ],
)
def test_impossible_server_records_are_rejected(changes: dict[str, Any]):
    """Stored rows must have the runtime shape the Admin page relies on."""
    with pytest.raises(MeasurementRejected):
        measurement_ingest.validate_measurement(_record(**changes))


# ---------------------------------------------------------------------------
# The content whitelist covers the whole record, not only facts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    [
        # What a user typed must not reach the table.
        {"prompt": "what the user typed"},
        # Who owns a record comes from the row it was authorized against, never from the record.
        {"owner_id": "someone-else"},
        # A record is timed in stages.
        {"spans": []},
    ],
    ids=lambda field: next(iter(field)),
)
def test_a_top_level_field_this_deployment_does_not_know_is_refused(field: dict[str, Any]):
    with pytest.raises(MeasurementRejected, match="unknown record field"):
        measurement_ingest.validate_measurement(_record(**field))


def test_a_stage_has_no_more_fields_than_a_stage_has():
    with pytest.raises(MeasurementRejected, match=r"unknown stages entry field.*span_id"):
        measurement_ingest.validate_measurement(
            _record(stages=[{"stage": "read", "duration_us": 5, "span_id": "span-1"}])
        )


def test_the_optional_fields_of_stages_and_milestones_survive_ingest():
    stages = [
        {
            "stage": "read",
            "start_offset_us": 0,
            "duration_us": 20,
            "children": [
                {
                    "stage": "exec",
                    "duration_us": 10,
                    "outcome": "ok",
                    "source": "sandbox_manager",
                    "call_id": "c1",
                }
            ],
        }
    ]
    milestones = [{"name": "read", "offset_us": 0, "source": "control-plane"}]

    stored = measurement_ingest.validate_measurement(_record(stages=stages, milestones=milestones))

    assert stored.record["stages"] == stages
    assert stored.record["milestones"] == milestones


def test_nested_children_are_walked_too():
    """A credential one level deeper is still a credential."""
    record = _record(
        stages=[
            {
                "stage": "create",
                "duration_us": 5,
                "children": [{"stage": "admission", "duration_us": 1, "prompt": "x"}],
            }
        ]
    )

    with pytest.raises(MeasurementRejected, match="unknown stages entry field"):
        measurement_ingest.validate_measurement(record)


# ---------------------------------------------------------------------------
# A record has to belong to the experiment it arrived with
# ---------------------------------------------------------------------------


def _now() -> Any:
    """The instant these checks are evaluated at."""
    return datetime.now(UTC)


def test_a_record_for_an_operation_the_run_did_not_select_is_refused():
    """A sample in a series the experiment never asked for is not evidence."""
    with pytest.raises(MeasurementRejected, match="does not select operation"):
        measurement_ingest.require_record_matches_its_experiment(
            record=_record(operation="terminal.open"),
            run=measurement_ingest.validate_run(_manifest(operations=["files.list"])),
            now=_now(),
        )


def test_a_record_delivered_long_after_the_experiment_ended_is_refused():
    """A stopped experiment must not keep growing without bound."""
    ended = _now() - timedelta(seconds=measurement_ingest.DELIVERY_GRACE_S + 60)

    with pytest.raises(MeasurementRejected, match="ended more than"):
        measurement_ingest.require_record_matches_its_experiment(
            record=_record(),
            run=measurement_ingest.validate_run(_manifest(expires_at=ended)),
            now=_now(),
        )


def test_a_record_delivered_inside_the_grace_period_is_accepted():
    """Delivery is asynchronous, so a short window is part of the contract."""
    just_ended = _now() - timedelta(seconds=measurement_ingest.DELIVERY_GRACE_S - 60)

    measurement_ingest.require_record_matches_its_experiment(
        record=_record(),
        run=measurement_ingest.validate_run(_manifest(expires_at=just_ended)),
        now=_now(),
    )


def test_continuous_ingest_requires_an_explicit_untimed_manifest():
    """Only a declared continuous run accepts a null expiry and zero allowance."""
    manifest = _manifest(
        continuous=True,
        expires_at=None,
        max_operations=0,
        admission_instances=[{"instance": "cp-1", "max_operations": 0}],
    )
    accepted = measurement_ingest.validate_run(manifest)
    assert accepted["expires_at"] is None
    for invalid in (
        {k: v for k, v in manifest.items() if k != "expires_at"},
        {**manifest, "continuous": False},
        {**manifest, "max_operations": 100},
        {**manifest, "expires_at": _manifest()["expires_at"]},
    ):
        with pytest.raises(MeasurementRejected):
            measurement_ingest.validate_run(invalid)
