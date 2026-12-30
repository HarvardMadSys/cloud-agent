"""Unit tests for the opt-in platform operation profiler.

The contract these tests defend is the one the design promises: off by default,
off cheaply, and a record only for a selected root operation that reached a
known boundary.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone

import pytest
from tests.support.process_state import close_profiling_sink, flush_profiling_sink, forget_profiling

from cloud_agent_shared import operation_profiling as profiling
from cloud_agent_shared.profiling import export
from cloud_agent_shared.profiling.measurement import attach_remote_stages
from cloud_agent_shared.profiling.models import AdmissionInstance, RunManifest
from cloud_agent_shared.profiling.schema import (
    BOUNDARY_VERSION,
    CLOCK_DOMAIN_ID,
    ENV_PROFILING_RUN,
    ENV_PROFILING_SINK,
    PRODUCER_INSTANCE_ID,
)


class _FakeClock:
    """A controllable stand-in for :mod:`time` inside the profiler."""

    def __init__(self, start_ns: int = 1_000_000_000_000) -> None:
        self.now_ns = start_ns

    def advance(self, micros: int) -> None:
        """Move the clock forward by ``micros`` microseconds."""
        self.now_ns += micros * 1000

    def monotonic_ns(self) -> int:
        """Return the frozen monotonic value."""
        return self.now_ns

    def monotonic(self) -> float:
        """Return the frozen monotonic value in seconds."""
        return self.now_ns / 1_000_000_000

    def sleep(self, seconds: float) -> None:
        """Yield to the export thread and move the clock like a real sleep."""
        time.sleep(0.001)
        self.now_ns += int(seconds * 1_000_000_000)

    def time(self) -> float:
        """Return the real wall clock: only the monotonic clock is faked."""
        return time.time()


@pytest.fixture(autouse=True)
def _clean_profiling_state(monkeypatch):
    """Every test starts from a process that has never read the switch."""
    monkeypatch.delenv(profiling.ENV_PROFILING_MODE, raising=False)
    monkeypatch.delenv(ENV_PROFILING_RUN, raising=False)
    monkeypatch.delenv(ENV_PROFILING_SINK, raising=False)
    forget_profiling()
    yield
    forget_profiling()


@pytest.fixture
def clock(monkeypatch):
    """Replace the profiler's clock so durations are deterministic."""
    fake = _FakeClock()
    monkeypatch.setattr(profiling, "time", fake)
    return fake


def _expiry(minutes: int = 60) -> str:
    """Return an ISO-8601 expiry that is still in the future."""
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


def _enable(monkeypatch, **overrides) -> dict:
    """Turn the switch on with a valid run descriptor."""
    run = {
        "run_id": "run-1",
        "operations": ["files.open"],
        "expires_at": _expiry(),
        "max_operations": 10,
    }
    run.update(overrides)
    monkeypatch.setenv(profiling.ENV_PROFILING_MODE, profiling.MODE_ENVIRONMENT)
    monkeypatch.setenv(ENV_PROFILING_RUN, json.dumps(run))
    forget_profiling()
    return run


def _start(operation: str = "files.open", *, host: str | None = "host-a"):
    """Begin an operation as the control plane roots one."""
    return profiling.start_operation(
        operation=operation,
        producer="control-plane",
        host=host,
        coverage_scope=profiling.COVERAGE_SERVER_REQUEST,
    )


def _records(caplog) -> list[dict]:
    """Return every emitted record captured from the log.

    Publishing is asynchronous -- the log line and the sink write both leave
    the measured thread -- so reading the log means draining the exporter first.
    """
    flush_profiling_sink()
    found = []
    for record in caplog.records:
        message = record.getMessage()
        if message.startswith("agent_operation_profile "):
            found.append(json.loads(message.split(" ", 1)[1]))
    return found


def test_profiling_is_off_unless_the_switch_is_on(monkeypatch, caplog):
    """No switch means no collector, no id, no record, no clock read and no exporter."""

    class _NoClock:
        def __getattr__(self, name):
            raise AssertionError(f"off path read clock.{name}")

    monkeypatch.setattr(profiling, "time", _NoClock())
    assert profiling.active_run() is None
    assert _start() is None

    # Every helper tolerates the `None` the off path hands around.
    profiling.mark(None, "scan")
    profiling.set_attributes(None, job_id="ajob_1")
    profiling.discard(None)
    profiling.finish(None, outcome="completed")
    with profiling.attributed_stage(None, "read", "exec"):
        pass
    monkeypatch.setenv(ENV_PROFILING_SINK, "/nonexistent/sink.jsonl")
    assert _records(caplog) == []
    # The default deployment pays for none of this, thread or file.
    assert export._EXPORTER is None


def test_switch_on_without_a_usable_run_stays_off(monkeypatch, caplog):
    """A malformed experiment must not disturb the business path."""
    monkeypatch.setenv(profiling.ENV_PROFILING_MODE, profiling.MODE_ENVIRONMENT)
    monkeypatch.setenv(ENV_PROFILING_RUN, "{not json")
    forget_profiling()

    assert profiling.active_run() is None
    assert _start() is None
    assert "continuing without profiling" in caplog.text


@pytest.mark.parametrize(
    "run",
    [
        {},
        {"run_id": "r", "operations": [], "expires_at": _expiry(), "max_operations": 5},
        {
            "run_id": "r",
            "operations": ["files.open"],
            "expires_at": "soon",
            "max_operations": 5,
        },
        {
            "run_id": "r",
            "operations": ["files.open"],
            "expires_at": _expiry(-5),
            "max_operations": 5,
        },
        {
            "run_id": "r",
            "operations": ["files.open"],
            "expires_at": _expiry(),
            "max_operations": 0,
        },
        {
            "run_id": "r",
            "operations": ["files.open"],
            "expires_at": _expiry(),
            "max_operations": 5,
            # An unknown filter would silently never match, so it is refused
            # when the run is read rather than producing an empty experiment.
            "target": {"sandbxo_id": "typo"},
        },
        {
            "run_id": "r",
            "operations": ["files.open"],
            "expires_at": _expiry(),
            "max_operations": 5,
            "target": {"host": True},
        },
    ],
)
def test_run_descriptor_requires_scope_expiry_and_a_cap(monkeypatch, run):
    """A run missing its scope, its expiry, or its cap does not take effect."""
    monkeypatch.setenv(profiling.ENV_PROFILING_MODE, profiling.MODE_ENVIRONMENT)
    monkeypatch.setenv(ENV_PROFILING_RUN, json.dumps(run))
    forget_profiling()

    assert profiling.active_run() is None
    assert _start() is None


def test_only_listed_operations_are_selected(monkeypatch):
    """Selecting one root operation must not start collecting others."""
    _enable(monkeypatch, operations=["terminal.open"])

    assert _start() is None
    assert _start(operation="terminal.open") is not None


def test_target_host_is_applied_before_any_work(monkeypatch):
    """A host-scoped experiment never measures another host's requests."""
    _enable(monkeypatch, target={"host": "host-a"})

    assert _start(host="host-b") is None
    assert _start() is not None


def test_bind_drops_a_measurement_that_falls_out_of_scope(monkeypatch, caplog):
    """Facts only known after the measurement began can still exclude the request."""
    _enable(monkeypatch, target={"thread_id": "athr_wanted"})
    caplog.set_level(logging.INFO, logger=profiling.__name__)

    measurement = _start()
    assert profiling.bind(measurement, thread_id="athr_other", job_id="ajob_1") is False
    profiling.discard(measurement)
    assert _records(caplog) == []

    kept = _start()
    assert profiling.bind(kept, thread_id="athr_wanted", job_id="ajob_1") is True
    profiling.mark(kept, "check")
    profiling.mark(kept, "list")
    profiling.finish(kept, outcome="completed")
    assert len(_records(caplog)) == 1


def test_a_target_field_that_is_missing_is_a_mismatch(monkeypatch, caplog):
    """Unknown is not a pass: a scoped run must match on every field."""
    _enable(monkeypatch, target={"sandbox_id": "asbx_wanted"})
    caplog.set_level(logging.INFO, logger=profiling.__name__)

    measurement = _start()
    # A request of a chat with no reserved sandbox reports `sandbox_id=None`.
    assert profiling.bind(measurement, job_id="ajob_1", sandbox_id=None) is False
    profiling.discard(measurement)
    assert _records(caplog) == []

    kept = _start()
    assert profiling.bind(kept, job_id="ajob_1", sandbox_id="asbx_wanted") is True


def test_a_scoped_measurement_that_was_never_bound_is_not_reported(monkeypatch, caplog):
    """A run that scopes itself must not report an unproven request."""
    _enable(monkeypatch, target={"job_id": "ajob_wanted"})
    caplog.set_level(logging.INFO, logger=profiling.__name__)

    measurement = _start()
    profiling.mark(measurement, "check")
    profiling.finish(measurement, outcome="completed")

    assert _records(caplog) == []
    assert "dropped an unbound measurement" in caplog.text


def test_a_discarded_measurement_returns_its_budget_slot(monkeypatch):
    """A request outside the run's target costs the run nothing."""
    _enable(monkeypatch, max_operations=1)

    out_of_scope = _start()
    assert out_of_scope is not None
    profiling.discard(out_of_scope)
    assert profiling.frozen_record(out_of_scope, "incomplete") is None

    in_scope = _start()
    assert in_scope is not None, "a discarded request must not consume the only slot"
    profiling.finish(in_scope, outcome="completed")

    # A record that was actually produced does spend the slot.
    assert _start() is None


def test_storage_and_export_reuse_the_same_frozen_record(monkeypatch, caplog):
    """One measurement id must not acquire two observed_at values."""
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    assert measurement is not None

    stored = profiling.frozen_record(measurement, "completed")
    profiling.finish(measurement, outcome="completed")

    assert stored is not None
    assert stored["start_boundary"] == "control_plane.operation.selected"
    assert stored["end_boundary"] == "control_plane.business_result.validated"
    assert _records(caplog) == [stored]
    assert profiling.frozen_record(measurement, "completed") is stored


def test_stages_are_derived_from_consecutive_marks(monkeypatch, caplog, clock):
    """Every stage gets a duration, including the one still running at the end."""
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()

    for name, advance in (
        ("check", 100),
        ("list", 900),
        ("read", 50),
        ("respond", 250),
    ):
        profiling.mark(measurement, name)
        clock.advance(advance)
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    assert [(item["stage"], item["duration_us"]) for item in record["stages"]] == [
        ("check", 100),
        ("list", 900),
        ("read", 50),
        ("respond", 250),
    ]
    assert [item["name"] for item in record["milestones"]] == [
        "check",
        "list",
        "read",
        "respond",
    ]
    # The closing boundary is not a stage of its own.
    assert record["duration_us"] == 1_300


def test_the_stage_that_was_running_when_it_failed_keeps_its_duration(monkeypatch, caplog, clock):
    """A stage that ends by failing is measured, not dropped.

    Regression: durations came only from consecutive mark pairs, so the stage
    running at `finish()` had none -- and that is exactly the stage a slow
    request is sitting in. A seven second read reported an empty timeline.
    """
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()

    profiling.mark(measurement, "check")
    clock.advance(100)
    profiling.mark(measurement, "scan")
    clock.advance(7_000_000)
    profiling.finish(measurement, outcome="failed", failure_stage="scan")

    record = _records(caplog)[0]
    assert [(item["stage"], item["duration_us"]) for item in record["stages"]] == [
        ("check", 100),
        ("scan", 7_000_000),
    ]
    assert record["duration_us"] == 7_000_100
    assert record["failure_stage"] == "scan"


def test_record_reaches_the_log_and_the_jsonl_sink(monkeypatch, caplog, tmp_path):
    """The sink is what an external benchmark reads back, published off the measured thread.

    Logging and the sink write both run elsewhere, so neither can stall a request.
    Regression: the log line stayed on the measured thread, so a blocking log
    handler was charged to the work the profile exists to explain.
    """
    sink = tmp_path / "profile.jsonl"
    _enable(monkeypatch)
    monkeypatch.setenv(ENV_PROFILING_SINK, str(sink))
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    publishers: list[threading.Thread] = []
    real_publish = export._Exporter._publish

    def recording_publish(self, line, path):
        publishers.append(threading.current_thread())
        real_publish(self, line, path)

    monkeypatch.setattr(export._Exporter, "_publish", recording_publish)
    measurement = _start()

    profiling.mark(measurement, "check")
    profiling.mark(measurement, "list")
    profiling.set_attributes(measurement, job_id="ajob_1", request_kind="files.open")
    profiling.finish(measurement, outcome="completed")
    flush_profiling_sink()

    assert publishers, "the record was never published"
    assert publishers[0] is not threading.current_thread()
    assert publishers[0].name == "operation-profile-sink"
    logged = _records(caplog)
    written = [json.loads(line) for line in sink.read_text().splitlines()]
    assert len(logged) == 1
    assert logged == written
    assert written[0]["measurement_id"]
    assert written[0]["facts"]["job_id"] == "ajob_1"
    assert written[0]["profiling_run_id"] == "run-1"
    assert written[0]["producer"] == "control-plane"
    assert written[0]["clock_domain_id"] == CLOCK_DOMAIN_ID
    assert written[0]["collection_complete"] is True
    assert "profiling_stopped" not in written[0]["facts"]


def test_a_blocking_log_handler_does_not_stall_the_operation(monkeypatch, caplog):
    """The measured thread never waits on a log handler, however slow.

    Proved by the handler rather than by a tight clock: ``finish()`` returns
    while the handler it would have waited on is still blocked. The ceiling is
    a backstop for a bounded wait, set where scheduling noise on a loaded CI
    runner cannot reach it and the five-second block still fails.
    """
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    release = threading.Event()
    entered = threading.Event()
    returned = threading.Event()

    class BlockingHandler(logging.Handler):
        def emit(self, record):
            entered.set()
            release.wait(60)
            returned.set()

    blocker = BlockingHandler()
    profiling_logger = logging.getLogger(profiling.__name__)
    profiling_logger.addHandler(blocker)
    try:
        measurement = _start()
        profiling.mark(measurement, "check")
        started = time.monotonic()
        profiling.finish(measurement, outcome="completed")
        elapsed = time.monotonic() - started
        handler_returned_first = returned.is_set()
        handler_reached = entered.wait(30)
    finally:
        release.set()
        profiling_logger.removeHandler(blocker)
        flush_profiling_sink()

    assert handler_reached, "the record never reached the blocking handler"
    assert not handler_returned_first, "finish() waited for the blocked handler to return"
    assert elapsed < 1.0, f"finish() waited {elapsed:.3f}s on a blocked handler"


def test_a_full_queue_drops_records_instead_of_blocking(monkeypatch, tmp_path, caplog):
    """A sink that cannot keep up loses records and says so, and never waits."""
    caplog.set_level(logging.WARNING, logger=profiling.__name__)
    release = threading.Event()
    entered = threading.Event()

    def stalled_write(self, line, sink):
        entered.set()
        release.wait(60)

    monkeypatch.setattr(export._Exporter, "_publish", stalled_write)
    writer = export._Exporter(maxsize=4)
    try:
        writer.offer('{"warm":true}', None)
        # Wait until the writer thread holds that line and is parked in the
        # write, so the queue is provably empty and the count is deterministic.
        assert entered.wait(30)
        started = time.monotonic()
        for index in range(14):
            writer.offer(f'{{"n":{index}}}', None)
        elapsed = time.monotonic() - started
    finally:
        release.set()

    assert elapsed < 1.0, "offering to a stalled sink must not block the caller"
    assert writer.dropped == 10
    writer.close(timeout=1.0)
    assert "dropped 10 record(s)" in caplog.text


def test_an_unwritable_sink_does_not_break_the_operation(monkeypatch, caplog, tmp_path):
    """Losing the export target must never fail the measured work."""
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory")
    _enable(monkeypatch)
    monkeypatch.setenv(ENV_PROFILING_SINK, str(blocker / "profile.jsonl"))
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()

    profiling.finish(measurement, outcome="completed")
    flush_profiling_sink()

    assert len(_records(caplog)) == 1
    assert "is unavailable" in caplog.text


def test_a_lapsed_run_stops_collecting_and_marks_the_record_partial(monkeypatch, caplog, clock):
    """Expiry is enforced while collecting, not only when a measurement starts.

    Regression: a measurement that started before the deadline kept recording
    past it and was still reported as a complete sample.
    """
    _enable(monkeypatch, expires_at=_expiry(minutes=1))
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    assert measurement is not None

    profiling.mark(measurement, "check")
    clock.advance(10_000)
    clock.advance(120 * 1_000_000)  # past the run's one-minute deadline

    profiling.mark(measurement, "list")
    profiling.set_attributes(measurement, job_id="ajob_1")
    clock.advance(5_000)
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    assert [item["name"] for item in record["milestones"]] == ["check"]
    assert "job_id" not in record["facts"]
    assert record["collection_complete"] is False
    assert record["facts"]["profiling_stopped"] == "expired"
    # What was collected before the deadline is reported, and nothing after it:
    # the window closes at the deadline, not at the moment finish() was called.
    deadline_us = measurement.deadline_offset_us()
    assert record["stages"] == [
        {"stage": "check", "start_offset_us": 0, "duration_us": deadline_us}
    ]
    assert record["duration_us"] == deadline_us
    assert deadline_us < 120_000_000


def test_a_request_resolved_after_expiry_keeps_a_partial_attributed_sample(
    monkeypatch, caplog, clock
):
    """A request selected while the run was live is not erased when it crosses the deadline."""
    _enable(monkeypatch, expires_at=_expiry(minutes=1), target={"job_id": "ajob_1"})
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    assert measurement is not None
    clock.advance(120 * 1_000_000)

    assert profiling.bind(measurement, job_id="ajob_1") is True
    profiling.finish(
        measurement,
        outcome="incomplete",
        failure_stage="read",
    )

    record = _records(caplog)[0]
    assert record["facts"]["job_id"] == "ajob_1"
    assert record["collection_complete"] is False
    assert record["facts"]["profiling_stopped"] == "expired"


def test_finish_and_discard_are_idempotent(monkeypatch, caplog):
    """A path that closes twice must not double-count."""
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()

    profiling.finish(measurement, outcome="completed")
    profiling.finish(measurement, outcome="failed")
    profiling.discard(measurement)

    assert len(_records(caplog)) == 1
    assert _records(caplog)[0]["outcome"] == "completed"


def test_the_environment_is_read_once_per_process(monkeypatch, caplog):
    """The off path never re-parses the switch, so a later edit is inert."""
    assert profiling.active_run() is None

    monkeypatch.setenv(profiling.ENV_PROFILING_MODE, profiling.MODE_ENVIRONMENT)
    monkeypatch.setenv(
        ENV_PROFILING_RUN,
        json.dumps(
            {
                "run_id": "run-1",
                "operations": ["files.open"],
                "expires_at": _expiry(),
                "max_operations": 1,
            }
        ),
    )
    assert profiling.active_run() is None

    forget_profiling()
    assert profiling.active_run() is not None


def test_expiry_stops_new_operations_without_touching_the_rest(monkeypatch, clock):
    """A lapsed run does not extend itself and does not fail the caller."""
    _enable(monkeypatch, expires_at=_expiry(minutes=1))

    assert _start() is not None
    clock.advance(120 * 1_000_000)
    assert _start() is None


def test_remote_stages_hang_off_the_stage_they_belong_to(monkeypatch, caplog, clock):
    """Another producer's durations are attached, attributed and bounded."""
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()

    profiling.mark(measurement, "read")
    clock.advance(900_000)
    profiling.mark(measurement, "respond")
    clock.advance(1_000)
    attached = attach_remote_stages(
        measurement,
        "read",
        [
            {"name": "exec", "duration_us": 690_000, "outcome": "ok"},
            {"name": "admission", "duration_us": 1_200},
        ],
        source="sandbox_manager",
    )
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    acquire = next(item for item in record["stages"] if item["stage"] == "read")
    other = next(item for item in record["stages"] if item["stage"] == "respond")
    assert attached is True
    assert acquire["children"] == [
        {
            "stage": "exec",
            "duration_us": 690_000,
            "outcome": "ok",
            "source": "sandbox_manager",
        },
        {
            "stage": "admission",
            "duration_us": 1_200,
            "outcome": "ok",
            "source": "sandbox_manager",
        },
    ]
    # Durations from another clock domain are never given a local offset.
    assert all("start_offset_us" not in child for child in acquire["children"])
    assert "children" not in other
    assert record["producers"] == ["control-plane", "sandbox_manager"]


def test_remote_stages_are_bounded_and_untrusted(monkeypatch, caplog):
    """The list crosses a process boundary, so malformed entries are dropped."""
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    profiling.mark(measurement, "read")
    profiling.mark(measurement, "respond")
    garbage = [
        {"name": "exec", "duration_us": 5},
        {"name": "", "duration_us": 5},
        {"duration_us": 5},
        {"name": "no_duration"},
        {"name": "bad_duration", "duration_us": "soon"},
        "not a mapping",
        {"name": "negative", "duration_us": -9},
    ]
    garbage.extend(
        {"name": f"flood_{index}", "duration_us": 1}
        for index in range(profiling.MAX_REMOTE_STAGES * 2)
    )

    assert attach_remote_stages(measurement, "read", garbage, source="sandbox_manager")
    profiling.finish(measurement, outcome="completed")

    children = _records(caplog)[0]["stages"][0]["children"]
    names = [child["stage"] for child in children]
    assert "exec" in names
    assert "" not in names and "no_duration" not in names and "bad_duration" not in names
    # A negative duration is a clock artefact, never a reported value.
    assert all(child["duration_us"] >= 0 for child in children)
    assert len(children) <= profiling.MAX_REMOTE_STAGES


def test_a_clean_flood_is_truncated_at_the_ceiling(monkeypatch, caplog):
    """The ceiling bounds the record, not just the parse."""
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    profiling.mark(measurement, "read")
    profiling.mark(measurement, "respond")
    flood = [
        {"name": f"step_{index}", "duration_us": 1}
        for index in range(profiling.MAX_REMOTE_STAGES * 3)
    ]

    assert attach_remote_stages(measurement, "read", flood, source="sandbox_manager")
    profiling.finish(measurement, outcome="completed")

    children = _records(caplog)[0]["stages"][0]["children"]
    assert len(children) == profiling.MAX_REMOTE_STAGES


def test_remote_stages_need_a_stage_to_attach_to(monkeypatch, caplog):
    """An empty or malformed report is not a partial timeline, it is nothing."""
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()

    assert attach_remote_stages(measurement, "x", [], source="sandbox_manager") is False
    assert attach_remote_stages(measurement, "x", None, source="sandbox_manager") is False
    assert attach_remote_stages(measurement, "x", "oops", source="sandbox_manager") is False
    assert attach_remote_stages(None, "x", [{"name": "a"}], source="sandbox_manager") is False
    assert measurement.contributors == set()


def test_a_stage_recorder_collects_durations_without_a_measurement(monkeypatch):
    """The sandbox manager's recorder is the same protocol without a local timeline."""
    live = {
        "run_id": "run-1",
        "measurement_id": "msm_x",
        "operation": "files.open",
        "expires_at": time.time() + 60,
    }
    assert profiling.start_stage_recording(live) is None, "an off process records nothing"

    _enable(monkeypatch)
    recorder = profiling.start_stage_recording(live)
    assert recorder is not None
    with profiling.substage(recorder, "admission"):
        pass
    with pytest.raises(RuntimeError), profiling.substage(recorder, "exec"):
        raise RuntimeError("docker refused")

    assert [item["name"] for item in recorder.stages] == ["admission", "exec"]
    assert [item["outcome"] for item in recorder.stages] == ["ok", "error"]


def test_a_recorder_inherits_the_callers_selection(monkeypatch, clock):
    """The sandbox manager does not decide for itself whether a request was selected."""
    _enable(monkeypatch, run_id="run-1")
    live = {
        "run_id": "run-1",
        "measurement_id": "msm_x",
        "operation": "files.open",
        "expires_at": time.time() + 60,
    }

    assert profiling.start_stage_recording(live) is not None
    # A different run, an operation this run does not select, and a selection
    # that has already lapsed are all refused.
    assert profiling.start_stage_recording({**live, "run_id": "other"}) is None
    assert profiling.start_stage_recording({**live, "operation": "terminal.open"}) is None
    assert profiling.start_stage_recording({**live, "expires_at": time.time() - 1}) is None
    assert profiling.start_stage_recording({**live, "expires_at": "soon"}) is None
    assert profiling.start_stage_recording({**live, "expires_at": None}) is None
    assert profiling.start_stage_recording("not a mapping") is None
    # No inherited selection means "not selected", never "record anyway".
    assert profiling.start_stage_recording(None) is None
    assert profiling.start_stage_recording({}) is None
    assert profiling.start_stage_recording(live) is not None


def test_a_substage_that_crosses_the_deadline_is_truncated(monkeypatch, caplog, clock):
    """Children end where the root ends, so the record is internally consistent.

    Regression: the root record was truncated at the deadline while the stage
    inside it kept its full two minutes, so a reader saw a child longer than
    its parent.
    """
    _enable(monkeypatch, expires_at=_expiry(minutes=1))
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    assert measurement is not None
    profiling.mark(measurement, "stream")

    with profiling.attributed_stage(measurement, "stream", "admission"):
        clock.advance(120 * 1_000_000)  # the deadline lands inside this stage
    # A sub-stage that only starts after the deadline is not recorded at all.
    with profiling.attributed_stage(measurement, "stream", "exec"):
        clock.advance(1_000)
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    network = next(item for item in record["stages"] if item["stage"] == "stream")
    assert [item["stage"] for item in network["children"]] == ["admission"]
    child = network["children"][0]
    assert child["truncated"] is True
    assert child["duration_us"] <= record["duration_us"]
    assert network["duration_us"] <= record["duration_us"]
    assert record["collection_complete"] is False


def test_an_answered_producer_completes_the_record(monkeypatch, caplog):
    """The same path, with the sandbox manager answering, is complete."""
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    profiling.mark(measurement, "read")
    profiling.mark(measurement, "respond")

    call = profiling.expect_fragment(measurement, "sandbox_manager", "read")
    assert profiling.record_fragment(
        measurement,
        producer="sandbox_manager",
        call_id=call,
        stage="read",
        response={
            "profiling_call_id": call,
            "profiling_recorded": True,
            "stages": [{"name": "exec", "duration_us": 1}],
        },
    )
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    assert record["producers"] == ["control-plane", "sandbox_manager"]
    assert "missing_producers" not in record
    assert record["collection_complete"] is True


def test_an_expired_measurement_offers_no_selection_to_inherit(monkeypatch, clock):
    """A lapsed measurement must not hand the sandbox manager something to record under."""
    _enable(monkeypatch, expires_at=_expiry(minutes=1))
    measurement = _start()
    assert measurement is not None

    clock.advance(120 * 1_000_000)

    assert profiling.measurement_context(measurement) is None


def test_one_answered_fragment_does_not_cover_a_missing_one(monkeypatch, caplog):
    """Completeness is per fragment, not per producer.

    Regression: a first call that answered made the record complete even though
    the second one's timing never arrived.
    """
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    profiling.mark(measurement, "read")
    profiling.mark(measurement, "respond")
    profiling.mark(measurement, "stream")
    profiling.mark(measurement, "close")

    acquire = profiling.expect_fragment(measurement, "sandbox_manager", "read")
    profiling.expect_fragment(measurement, "sandbox_manager", "stream")
    profiling.record_fragment(
        measurement,
        producer="sandbox_manager",
        call_id=acquire,
        stage="read",
        response={
            "profiling_call_id": acquire,
            "profiling_recorded": True,
            "stages": [{"name": "exec", "duration_us": 10}],
        },
    )
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    assert record["producers"] == ["control-plane", "sandbox_manager"]
    assert record["missing_fragments"] == ["sandbox_manager:c2:stream"]
    assert record["missing_producers"] == ["sandbox_manager"]
    assert record["collection_complete"] is False


def test_a_truncated_remote_fragment_is_not_a_complete_record(monkeypatch, caplog):
    """The producer's truncation has to survive the process boundary.

    Regression: the sandbox manager stopped at its deadline, its caller dropped the
    flag, and the record still claimed completeness.
    """
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    profiling.mark(measurement, "read")
    profiling.mark(measurement, "respond")

    call = profiling.expect_fragment(measurement, "sandbox_manager", "read")
    assert profiling.record_fragment(
        measurement,
        producer="sandbox_manager",
        call_id=call,
        stage="read",
        response={
            "profiling_call_id": call,
            "profiling_recorded": True,
            "stages": [{"name": "exec", "duration_us": 2_000_000, "truncated": True}],
        },
    )
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    child = record["stages"][0]["children"][0]
    assert child["truncated"] is True
    assert record["truncated"] is True
    assert record["collection_complete"] is False
    # The fragment arrived, so nothing is attributed to a missing producer.
    assert "missing_fragments" not in record


def test_an_over_long_run_id_disables_profiling_instead_of_failing_a_request(monkeypatch, caplog):
    """A measurement setting must never be able to reject a sandbox request.

    Regression: the descriptor accepted a 129 character run id while the sandbox manager
    request model capped it at 128, so the same request returned 422 once its
    caller attached the selection.
    """
    monkeypatch.setenv(profiling.ENV_PROFILING_MODE, profiling.MODE_ENVIRONMENT)
    monkeypatch.setenv(
        ENV_PROFILING_RUN,
        json.dumps(
            {
                "run_id": "r" * (profiling.MAX_RUN_ID_CHARS + 1),
                "operations": ["files.open"],
                "expires_at": _expiry(),
                "max_operations": 5,
            }
        ),
    )
    forget_profiling()

    assert profiling.active_run() is None
    assert _start() is None
    assert "continuing without profiling" in caplog.text


def test_a_run_id_at_the_limit_is_accepted(monkeypatch):
    """The bound is inclusive, so the rule is a limit and not an off-by-one."""
    _enable(monkeypatch, run_id="r" * profiling.MAX_RUN_ID_CHARS)

    assert profiling.active_run() is not None


def test_a_run_id_that_cannot_be_an_admin_path_is_rejected(monkeypatch, caplog):
    """A valid descriptor must have a reachable Admin summary URL."""
    _enable(monkeypatch, run_id="run/one")
    caplog.set_level(logging.WARNING, logger=profiling.__name__)

    assert _start() is None
    assert "run_id" in caplog.text


def test_a_measurement_retains_one_deeply_immutable_run_snapshot(monkeypatch):
    """Selection reuses one manifest instead of copying parallel mutable fields.

    Storage sees the same config version and budget the selector enforced.
    """
    _enable(monkeypatch, target={"host": "host-a"}, max_operations=7, config_version=2)
    run = profiling.active_run()
    assert run is not None
    payload = run.manifest.to_catalogue_payload()
    assert payload["config_version"] == 2
    assert payload["max_operations"] == 7
    assert {"instance": PRODUCER_INSTANCE_ID, "max_operations": 7} in payload["admission_instances"]

    measurement = _start()

    assert measurement is not None
    assert measurement.run_manifest is run.manifest
    assert profiling.manifest_for_measurement(measurement) == run.manifest.to_catalogue_payload()
    admission = measurement.run_manifest.admission_instances[0]
    assert admission is run.manifest.admission_instances[0]
    assert admission == AdmissionInstance(instance=PRODUCER_INSTANCE_ID, max_operations=7)
    assert admission.to_payload() == {
        "instance": PRODUCER_INSTANCE_ID,
        "max_operations": 7,
    }
    flattened = {
        "run_id",
        "run_operations",
        "run_target",
        "run_max_operations",
        "run_continuous",
        "run_config_version",
        "run_source",
        "run_expires_at",
        "run_admission_instances",
    }
    assert flattened.isdisjoint(profiling.Measurement.__dataclass_fields__)
    with pytest.raises(TypeError):
        measurement.run_manifest.target["host"] = "host-b"
    with pytest.raises(FrozenInstanceError):
        measurement.run_manifest.admission_instances[0].max_operations = 99


def test_direct_run_manifest_freezes_its_admissions():
    """Direct callers cannot retain a mutable alias of the admission list."""
    first = AdmissionInstance(instance="control-plane-a", max_operations=7)
    existing = AdmissionInstance(instance="manager-a", max_operations=11)
    admissions = [first, existing]
    manifest = RunManifest(
        run_id="run-1",
        operations=frozenset({"files.open"}),
        expires_at=datetime(2030, 1, 1, tzinfo=UTC),
        max_operations=7,
        admission_instances=admissions,
    )
    projection = manifest.to_catalogue_payload()

    admissions.clear()

    assert manifest.admission_instances == (first, existing)
    assert manifest.admission_instances[1] is existing
    assert projection == {
        "run_id": "run-1",
        "operations": ["files.open"],
        "target": {},
        "config_version": 1,
        "max_operations": 7,
        "expires_at": "2030-01-01T00:00:00+00:00",
        "admission_instances": [
            {"instance": "control-plane-a", "max_operations": 7},
            {"instance": "manager-a", "max_operations": 11},
        ],
    }
    assert manifest.to_catalogue_payload() == projection


@pytest.mark.parametrize("entry", [{"instance": "control-plane-a", "max_operations": 7}])
def test_direct_run_manifest_rejects_admission_entries_of_another_type(entry):
    """Only frozen admission entries are accepted, never a mapping or a tuple."""
    with pytest.raises(TypeError, match="admission_instances entries must be AdmissionInstance"):
        RunManifest(
            run_id="run-1",
            operations=frozenset({"files.open"}),
            expires_at=datetime(2030, 1, 1, tzinfo=UTC),
            max_operations=7,
            admission_instances=(entry,),
        )


def test_an_exporter_that_cannot_start_drops_measurements_without_failing(monkeypatch, caplog):
    """A process that cannot start a thread still serves traffic.

    Regression: `Thread.start()` raising propagated out of `finish()`, after the
    measured work was done.
    """
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    close_profiling_sink()

    def refuse(self):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", refuse)
    measurement = _start()
    profiling.mark(measurement, "check")

    profiling.finish(measurement, outcome="completed")  # must not raise
    flush_profiling_sink()  # must not hang or raise

    assert export._EXPORTER is not None
    assert export._EXPORTER.disabled is True
    assert export._EXPORTER.dropped == 1
    assert "could not start its exporter" in caplog.text


def test_an_answer_with_no_stages_is_a_complete_fragment(monkeypatch, caplog):
    """A call that legitimately did no timed work still answered.

    Regression: an empty stage list was read as "never heard from the sandbox manager",
    which marked every call with nothing to time incomplete.
    """
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    profiling.mark(measurement, "stream")

    call = profiling.expect_fragment(measurement, "sandbox_manager", "stream")
    assert profiling.record_fragment(
        measurement,
        producer="sandbox_manager",
        call_id=call,
        stage="stream",
        response={"profiling_call_id": call, "profiling_recorded": True, "stages": []},
    )
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    assert "missing_fragments" not in record
    assert record["collection_complete"] is True
    resident = next(item for item in record["stages"] if item["stage"] == "stream")
    assert "children" not in resident


def test_a_response_for_another_call_is_not_an_answer(monkeypatch, caplog):
    """The echo is what binds an answer to a call, so it cannot be skipped."""
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    profiling.mark(measurement, "stream")

    call = profiling.expect_fragment(measurement, "sandbox_manager", "stream")
    for response in (
        {"profiling_recorded": True, "stages": [{"name": "pty_spawn", "duration_us": 1}]},
        {"profiling_call_id": "c99", "profiling_recorded": True, "stages": []},
        {"profiling_call_id": call, "profiling_recorded": False, "stages": []},
        "not a mapping",
    ):
        assert (
            profiling.record_fragment(
                measurement,
                producer="sandbox_manager",
                call_id=call,
                stage="stream",
                response=response,
            )
            is False
        )
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    assert record["missing_fragments"] == ["sandbox_manager:c1:stream"]
    assert record["collection_complete"] is False


def test_a_recorder_that_lapses_mid_call_reports_that_it_stopped(monkeypatch, clock):
    """A recorder stops at the deadline it inherited, and has to say so itself.

    A sandbox manager must not measure past the experiment its caller stopped,
    and a skipped stage leaves no trace.

    Regression: `profiling_recorded` only meant "a recorder existed". When the
    sandbox manager's deadline passed while it waited for the member lock, every later
    `substage` was skipped silently and the answer looked like a call that had
    nothing to time.
    """
    _enable(monkeypatch)
    recorder = profiling.start_stage_recording(
        {
            "run_id": "run-1",
            "measurement_id": "msm_x",
            "operation": "files.open",
            "call_id": "c1",
            "expires_at": time.time() + 1,
        }
    )
    assert recorder is not None
    assert recorder.stopped_early() is False

    with profiling.substage(recorder, "exec"):
        clock.advance(500)
    clock.advance(2 * 1_000_000)  # the deadline passes while the lock is held

    with profiling.substage(recorder, "pty_spawn"):
        clock.advance(500)

    assert [item["name"] for item in recorder.stages] == ["exec"]
    assert recorder.expired() is True
    assert recorder.skipped == 1
    assert recorder.stopped_early() is True


def test_a_truncated_but_unanswered_call_keeps_the_stages_it_measured(monkeypatch, caplog, clock):
    """The answer arrived, collection stopped early, and both facts are kept."""
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    profiling.mark(measurement, "stream")

    call = profiling.expect_fragment(measurement, "sandbox_manager", "stream")
    assert profiling.record_fragment(
        measurement,
        producer="sandbox_manager",
        call_id=call,
        stage="stream",
        response={
            "profiling_call_id": call,
            "profiling_recorded": True,
            # Collected, but the deadline cut it short: no stages came back at
            # all, which is not the same as a stage that had nothing to do.
            "profiling_truncated": True,
            "stages": [],
        },
    )
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    assert record["truncated"] is True
    assert record["truncated_fragments"] == ["sandbox_manager:c1"]
    # Answered, so it is not a missing fragment; it is a partial one.
    assert "missing_fragments" not in record
    assert record["collection_complete"] is False


def test_a_truncated_answer_still_contributes_the_stages_it_measured(monkeypatch, caplog):
    """Partial data is reported, not discarded, when the producer stopped early."""
    _enable(monkeypatch)
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    measurement = _start()
    profiling.mark(measurement, "read")
    profiling.mark(measurement, "respond")

    call = profiling.expect_fragment(measurement, "sandbox_manager", "read")
    profiling.record_fragment(
        measurement,
        producer="sandbox_manager",
        call_id=call,
        stage="read",
        response={
            "profiling_call_id": call,
            "profiling_recorded": True,
            "profiling_truncated": True,
            "stages": [{"name": "exec", "duration_us": 900}],
        },
    )
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    children = record["stages"][0]["children"]
    assert [child["stage"] for child in children] == ["exec"]
    assert record["truncated_fragments"] == ["sandbox_manager:c1"]
    assert record["collection_complete"] is False


# ---------------------------------------------------------------------------
# One collector, more than one producer
# ---------------------------------------------------------------------------


def test_a_record_names_its_own_producer_and_operation(monkeypatch, caplog):
    """A run of several operations leaves each record with its own name and boundaries."""
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    _enable(monkeypatch, operations=["files.open", "terminal.open"])
    measurement = _start()
    assert profiling.bind(measurement, job_id="ajob_1", sandbox_id="asbx_1")

    profiling.mark(measurement, "read")
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    assert record["operation"] == "files.open"
    assert record["producer"] == "control-plane"
    assert record["producers"] == ["control-plane"]
    assert record["outcome"] == "completed"
    assert record["milestones"] == [
        {
            "name": "read",
            "offset_us": record["milestones"][0]["offset_us"],
            "source": "control-plane",
        }
    ]


def test_a_root_producer_can_time_its_own_sub_stages(monkeypatch, caplog):
    """A control-plane stage is reported in the sandbox manager's own shape and source."""
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    _enable(monkeypatch, operations=["files.list"])
    measurement = _start(operation="files.list")
    assert profiling.bind(measurement, job_id="ajob_1")

    profiling.mark(measurement, "list")
    with profiling.attributed_stage(measurement, "list", "sandbox_manager_call"):
        pass
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    children = record["stages"][0]["children"]
    assert [child["stage"] for child in children] == ["sandbox_manager_call"]
    assert children[0]["source"] == "control-plane"
    assert children[0]["outcome"] == "ok"


def test_a_local_sub_stage_is_attributed_to_its_own_producer(monkeypatch, caplog):
    """A sandbox manager's work is not filed under the producer that called it."""
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    _enable(monkeypatch, operations=["files.list"])
    measurement = _start(operation="files.list")
    assert profiling.bind(measurement, job_id="ajob_1")

    with profiling.attributed_stage(
        measurement, "files.list", "admission", producer="sandbox_manager"
    ):
        pass
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    # No mark was ever placed, so the sub-stage hangs under the operation's own name.
    # The record names the producer that rooted the operation, the observer's
    # work is attributed to the producer that did it, and a measurement that
    # placed no mark still has one stage -- the operation's whole span -- for
    # that work to land on.
    assert record["producer"] == "control-plane"
    assert record["producers"] == ["control-plane", "sandbox_manager"]
    assert record["timing_sources"] == ["control-plane", "sandbox_manager"]
    stage = record["stages"][0]
    assert stage["stage"] == "files.list"
    assert stage["start_offset_us"] == 0
    assert [child["source"] for child in stage["children"]] == ["sandbox_manager"]


def test_a_context_round_trips_through_its_wire_form(monkeypatch):
    """What one producer writes is exactly what the next one reads.

    Two processes share no monotonic clock, so the deadline travels absolute.
    """
    _enable(monkeypatch, operations=["files.open"])
    measurement = _start()
    assert profiling.bind(measurement, job_id="ajob_1", host="host-a")
    call = profiling.expect_fragment(measurement, "sandbox_manager", "read")

    encoded = json.dumps(profiling.measurement_context(measurement, call))
    decoded = profiling.parse_context(encoded)

    assert decoded is not None
    assert decoded["run_id"] == "run-1"
    assert decoded["measurement_id"] == measurement.measurement_id
    assert decoded["operation"] == "files.open"
    assert decoded["call_id"] == call
    assert decoded["expires_at"] == pytest.approx(time.time() + 3600, abs=120)
    assert profiling.measurement_context(None) is None
    profiling.finish(measurement, outcome="completed")
    assert profiling.measurement_context(measurement) is None


def test_an_unusable_context_is_refused_rather_than_guessed(monkeypatch):
    """Measurement metadata never becomes a reason to measure something else."""
    _enable(monkeypatch, operations=["files.open"])
    assert profiling.parse_context(None) is None
    assert profiling.parse_context("") is None
    assert profiling.parse_context("not json") is None
    assert profiling.parse_context(json.dumps([1, 2])) is None
    assert profiling.parse_context(json.dumps({"run_id": "run-1"})) is None
    assert profiling.parse_context("x" * (profiling.MAX_CONTEXT_CHARS + 1)) is None
    # Decodable, but not a run this process is experimenting with.
    assert (
        profiling.start_stage_recording(
            {"run_id": "other-run", "operation": "files.open", "expires_at": time.time() + 60}
        )
        is None
    )
    # Decodable, in the run, but for an operation this run does not select.
    assert (
        profiling.start_stage_recording(
            {"run_id": "run-1", "operation": "sandbox.wake", "expires_at": time.time() + 60}
        )
        is None
    )


def test_a_record_states_the_boundaries_and_coverage_it_reached(monkeypatch, caplog):
    """A reader must not have to infer how far a measurement reaches."""
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    _enable(monkeypatch)
    measurement = _start()

    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    assert record["schema_version"] == 3
    # It begins after authorization and ends when the answer is ready: not the user's wait.
    assert record["coverage_scope"] == "server_request"
    assert record["boundary_version"] == BOUNDARY_VERSION
    assert record["end_to_end_complete"] is False
    assert record["facts"]["outcome"] == "completed"


def test_the_response_and_the_record_cannot_disagree_about_completeness(monkeypatch, caplog, clock):
    """A boundary frozen before the response is built is the one emitted.

    Reproduced the other way round: metadata rendered at 100 said complete,
    ``finish`` at 102 re-read the clock, saw the deadline pass, and emitted the
    same measurement as partial. The client had already been told the sample
    was whole, and the record denied it.
    """
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    _enable(monkeypatch)
    measurement = _start()
    assert measurement is not None
    profiling.mark(measurement, "check")

    # The response is built one microsecond before the deadline, and encoding
    # it takes long enough to cross the deadline before export.
    remaining = measurement.deadline_offset_us()
    clock.advance(max(0, remaining - 1))
    profiling.finalize(measurement, "completed")
    assert profiling.collection_complete(measurement, "completed") is True

    clock.advance(10_000)
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    # What the response said and what the record says are the same answer.
    assert record["collection_complete"] is True


def test_a_boundary_frozen_past_the_deadline_stays_partial(monkeypatch, caplog, clock):
    """The freeze is not an escape from the deadline, only from re-deciding it."""
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    _enable(monkeypatch)
    measurement = _start()
    assert measurement is not None

    clock.advance(measurement.deadline_offset_us() + 1_000)
    profiling.finalize(measurement, "completed")
    profiling.finish(measurement, outcome="completed")

    record = _records(caplog)[0]
    assert record["collection_complete"] is False
    assert record["facts"]["profiling_stopped"] == "expired"


def test_a_frozen_outcome_is_not_rewritten_by_a_later_failure(monkeypatch, caplog):
    """A client already told the request succeeded is not contradicted later."""
    caplog.set_level(logging.INFO, logger=profiling.__name__)
    _enable(monkeypatch)
    measurement = _start()
    assert measurement is not None

    profiling.finalize(measurement, "completed")
    # Export happens after the response; a bookkeeping failure must not turn a
    # completed request into a failed one in the record.
    profiling.finish(measurement, outcome="failed")

    record = _records(caplog)[0]
    assert record["outcome"] == "completed"


def test_a_measurement_carries_the_configured_expiry_not_its_own_clock(monkeypatch, clock):
    """The run's absolute expiry is identity; the monotonic deadline is not.

    A producer that re-derived the expiry from its own remaining time would be
    stating a different experiment than the one the descriptor configures, and
    two writers of one run would then disagree about what it is.
    """
    # The descriptor states one instant; everything else about the run is
    # derived from it.
    configured = datetime.now(UTC) + timedelta(minutes=30)
    descriptor = {
        "run_id": "run-1",
        "operations": ["files.open"],
        "expires_at": configured.isoformat(),
        "max_operations": 10,
    }
    monkeypatch.setenv(profiling.ENV_PROFILING_MODE, profiling.MODE_ENVIRONMENT)
    monkeypatch.setenv(ENV_PROFILING_RUN, json.dumps(descriptor))
    forget_profiling()

    active = profiling.active_run()
    assert active is not None
    assert active.manifest.expires_at == configured

    measurement = _start()
    assert measurement is not None
    before = measurement.deadline_mono
    clock.advance(60_000_000)
    # Time passed, so the local deadline is closer -- and the configured
    # instant is unchanged, because it is not a measurement of anything.
    assert measurement.run_manifest.expires_at == configured
    assert measurement.deadline_mono == before


def test_the_same_instant_written_two_ways_is_one_expiry():
    """An offset spelling and a UTC spelling are the same configured moment."""
    # One future instant, spelled three ways. Deriving all three from a single
    # value is the point: literals pinned to a date would start failing on that
    # date, because ``parse_run`` requires an expiry in the future and the
    # check is against the real clock. A test must not expire.
    # Whole seconds, because one of the three spellings carries no fractional
    # part -- comparing a microsecond-truncated copy with the original would be
    # testing the spelling rather than the instant.
    moment = (datetime.now(UTC) + timedelta(hours=1)).replace(microsecond=0)
    beijing = timezone(timedelta(hours=8))

    def descriptor(expires_at: str) -> dict[str, object]:
        return {
            "run_id": "run-1",
            "operations": ["files.open"],
            "expires_at": expires_at,
            "max_operations": 10,
        }

    utc_run = profiling.parse_run(json.dumps(descriptor(moment.isoformat())))
    offset_run = profiling.parse_run(json.dumps(descriptor(moment.astimezone(beijing).isoformat())))
    zulu_run = profiling.parse_run(json.dumps(descriptor(moment.strftime("%Y-%m-%dT%H:%M:%SZ"))))

    # Three strings that differ, one instant that does not.
    assert len({moment.isoformat(), moment.astimezone(beijing).isoformat()}) == 2
    assert (
        utc_run.manifest.expires_at
        == offset_run.manifest.expires_at
        == zulu_run.manifest.expires_at
    )
