"""Operation measurements against a real Postgres: identity, idempotence, reads."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import TypeAdapter
from tests.servers.test_compute_response_models import described
from tests.support.db import backdate_measurement_arrival, db_config
from tests.support.migrations import apply_migrations
from tests.support.services import use_services

from cloud_agent.api import admin_measurements
from cloud_agent.schemas import measurement_views as views
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.operation_measurements import (
    PostgresOperationMeasurementRepository,
)
from cloud_agent.storage.repositories.profiling_control import PostgresProfilingControlRepository

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_exact_sharded_counts_ignore_retries_and_rollback(store):
    counts = PostgresProfilingControlRepository(store.pool)
    assert await counts.count_stored_measurements(run_id="run-1") == 0
    measurement = _measurement()
    results = await asyncio.gather(
        *[store.record_operation_measurement(measurement=measurement) for _ in range(12)]
    )
    assert results.count("stored") == 1
    assert await counts.count_stored_measurements(run_id="run-1") == 1
    await asyncio.gather(
        *[
            store.record_operation_measurement(
                measurement=_measurement(measurement_id=f"sample-{n}")
            )
            for n in range(128)
        ]
    )
    assert await counts.count_stored_measurements(run_id="run-1") == 129

    async with store.pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM agent_operation_measurement_counts") <= 64
        transaction = conn.transaction()
        await transaction.start()
        await conn.execute("DELETE FROM agent_operation_measurements")
        assert (
            await conn.fetchval("SELECT sum(stored_count) FROM agent_operation_measurement_counts")
            == 0
        )
        await transaction.rollback()
    assert await counts.count_stored_measurements(run_id="run-1") == 129


@pytest_asyncio.fixture
async def store(db):
    """A repository over the shared test database, left at head afterwards."""
    yield _Store(PostgresOperationMeasurementRepository(db), db)
    apply_migrations(db_config())


async def _profiling_run(store, run_id: str) -> dict[str, Any] | None:
    """One experiment, read through the catalogue the admin page lists."""
    return next((run for run in await store.list_profiling_runs() if run["run_id"] == run_id), None)


class _Store:
    """The repository, plus the pool the arrival seam needs."""

    def __init__(self, repository: Any, pool: Any) -> None:
        self.repository = repository
        self.pool = pool

    def __getattr__(self, name: str) -> Any:
        """Delegate every capability call to the repository."""
        return getattr(self.repository, name)


#: One experiment's expiry, frozen because it is part of its identity.
RUN_EXPIRES_AT = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=1)


def _run(**overrides: object) -> dict[str, object]:
    """One experiment catalogue entry."""
    run: dict[str, object] = {
        "run_id": "run-1",
        "operations": ["files.list", "files.open", "terminal.open"],
        "target": {"sandbox_id": "asbx_1"},
        "expires_at": RUN_EXPIRES_AT,
        "config_version": 1,
        "admission_instances": [{"instance": "cp-1", "max_operations": 200}],
    }
    run.update(overrides)
    return run


def _measurement(**overrides: object) -> dict[str, object]:
    """One frozen measurement, shaped exactly as the control plane freezes it."""
    measurement: dict[str, object] = {
        "measurement_id": "msm_1",
        "interaction_id": "msm_1",
        "profiling_run_id": "run-1",
        "schema_version": 3,
        "owner_id": "user-1",
        "job_id": "ajob_1",
        "thread_id": "athr_1",
        "sandbox_id": "asbx_1",
        "host_id": "host-a",
        "operation": "files.list",
        "request_kind": "files.list",
        "boundary_version": 1,
        "coverage_scope": "server_request",
        "producer": "control-plane",
        "producer_instance_id": "cp-1",
        "duration_us": 1234,
        "outcome": "completed",
        "collection_complete": True,
        "end_to_end_complete": False,
        "observed_at": datetime.now(UTC),
        "record": {"schema_version": 3, "operation": "files.list", "stages": []},
        "payload_hash": "hash-1",
    }
    measurement.update(overrides)
    return measurement


async def test_the_same_id_with_different_contents_is_a_conflict(store):
    """A reused id must not silently replace the sample it names."""
    await store.record_operation_measurement(measurement=_measurement(), run=_run())

    result = await store.record_operation_measurement(
        measurement=_measurement(payload_hash="hash-2", duration_us=9999),
        run=_run(),
    )
    assert result == "conflict"

    stored = await store.get_operation_measurement("msm_1")
    assert stored is not None
    assert stored["duration_us"] == 1234


async def test_a_record_stored_too_deep_for_a_response_is_still_read(store):
    stages = "bottom"
    for _ in range(300):
        stages = [stages]
    await store.record_operation_measurement(
        measurement=_measurement(record={"stages": stages}), run=_run()
    )
    stored = await store.get_operation_measurement("msm_1")
    assert TypeAdapter(object).dump_json(stored["record"])


async def test_a_measurement_conflict_does_not_create_a_phantom_run(store):
    """A refused sample cannot leave an experiment with no accepted record."""
    await store.record_operation_measurement(measurement=_measurement(), run=_run())

    result = await store.record_operation_measurement(
        measurement=_measurement(
            profiling_run_id="run-phantom",
            payload_hash="different",
        ),
        run=_run(run_id="run-phantom"),
    )

    assert result == "conflict"
    assert await _profiling_run(store, "run-phantom") is None


async def test_a_page_does_not_skip_a_row_that_shares_a_timestamp(store):
    """Two samples at the same instant are two rows, on two pages if need be.

    The rows share ``received_at``, the page key, so the tiebreaker decides.
    """
    moment = datetime.now(UTC)
    for index in range(5):
        await store.record_operation_measurement(
            measurement=_measurement(
                measurement_id=f"msm_{index}",
                payload_hash=f"hash-{index}",
                observed_at=moment,
            ),
            run=_run(),
        )
    await backdate_measurement_arrival(store.pool, moment=moment)

    first = await store.list_operation_measurements(limit=2)
    assert len(first) == 2
    last = first[-1]
    second = await store.list_operation_measurements(
        limit=10, after=(last["received_at"], last["measurement_id"])
    )
    third = await store.list_operation_measurements(
        limit=10, after=(second[-1]["received_at"], second[-1]["measurement_id"])
    )

    seen = [row["measurement_id"] for row in first + second + third]
    assert len(seen) == 5
    assert len(set(seen)) == 5


async def test_the_summary_covers_the_whole_experiment_not_one_page(store):
    """A percentile is about the population, so it is computed in SQL."""
    for index, duration in enumerate((10, 20, 30, 40, 50)):
        await store.record_operation_measurement(
            measurement=_measurement(
                measurement_id=f"msm_{index}",
                payload_hash=f"hash-{index}",
                duration_us=duration,
            ),
            run=_run(),
        )

    summary = await store.summarize_operation_measurements(run_id="run-1")

    assert len(summary) == 1
    row = summary[0]
    assert row["sample_count"] == 5
    assert row["eligible_count"] == 5
    assert row["min_us"] == 10
    assert row["max_us"] == 50
    assert row["p50_us"] == 30
    assert row["group"]["operation"] == "files.list"
    assert row["group"]["coverage_scope"] == "server_request"


async def test_the_summary_keeps_incomparable_samples_apart(store):
    """Boundary versions are not averaged together; they are separate rows."""
    await store.record_operation_measurement(
        measurement=_measurement(measurement_id="msm_a", payload_hash="h-a", duration_us=10),
        run=_run(),
    )
    await store.record_operation_measurement(
        measurement=_measurement(
            measurement_id="msm_b", payload_hash="h-b", duration_us=1000, boundary_version=2
        ),
        run=_run(),
    )

    summary = await store.summarize_operation_measurements(run_id="run-1")

    assert [row["group"]["boundary_version"] for row in summary] == [1, 2]
    assert [row["sample_count"] for row in summary] == [1, 1]


async def test_incomplete_and_failed_samples_are_counted_separately(store):
    """A reader has to see what was excluded, not only what remained."""
    await store.record_operation_measurement(
        measurement=_measurement(measurement_id="msm_ok", payload_hash="h-1", duration_us=100),
        run=_run(),
    )
    await store.record_operation_measurement(
        measurement=_measurement(
            measurement_id="msm_partial",
            payload_hash="h-2",
            duration_us=20_000,
            collection_complete=False,
            outcome="completed",
        ),
        run=_run(),
    )
    await store.record_operation_measurement(
        measurement=_measurement(
            measurement_id="msm_failed",
            payload_hash="h-3",
            duration_us=10_000,
            outcome="failed",
            collection_complete=True,
        ),
        run=_run(),
    )

    summary = await store.summarize_operation_measurements(run_id="run-1")

    assert summary[0]["sample_count"] == 3
    assert summary[0]["incomplete_count"] == 1
    assert summary[0]["failed_count"] == 1
    # The timings differ by orders of magnitude: a p50 with the others in it is not 100.
    assert summary[0]["eligible_count"] == 1
    assert summary[0]["p50_us"] == 100
    assert summary[0]["p95_us"] == 100
    assert summary[0]["min_us"] == 100
    assert summary[0]["max_us"] == 100


async def test_a_measurement_can_be_filtered_by_what_it_measured(store):
    """The filters the Admin surface offers are the ones the query supports."""
    await store.record_operation_measurement(measurement=_measurement(), run=_run())
    await store.record_operation_measurement(
        measurement=_measurement(
            measurement_id="msm_2",
            payload_hash="h-2",
            operation="files.open",
            request_kind="files.open",
            job_id="ajob_2",
        ),
        run=_run(),
    )

    assert [
        row["measurement_id"]
        for row in await store.list_operation_measurements(operations=["files.open"])
    ] == ["msm_2"]
    assert [
        row["measurement_id"] for row in await store.list_operation_measurements(job_id="ajob_1")
    ] == ["msm_1"]
    assert await store.list_operation_measurements(operations=["terminal.open"]) == []


async def test_catalogue_recency_advances_when_a_new_sample_arrives(store):
    """Newest delivery order must not remain pinned to a run's first sample."""
    await store.record_operation_measurement(measurement=_measurement(), run=_run())
    old = datetime.now(UTC) - timedelta(days=1)
    async with store.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_operation_profiling_runs SET received_at = $2 WHERE run_id = $1",
            "run-1",
            old,
        )

    await store.record_operation_measurement(
        measurement=_measurement(measurement_id="msm_2", payload_hash="h-2"),
        run=_run(),
    )

    run = await _profiling_run(store, "run-1")
    assert run is not None
    assert run["received_at"] > old


async def _run_row_version(pool: Any) -> tuple[str, str]:
    """The run row's ``xmin`` and ``xmax``, which tell whether a write or a lock touched it."""
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT xmin::text AS xmin, xmax::text AS xmax "
            "FROM agent_operation_profiling_runs WHERE run_id = $1",
            "run-1",
        )
    assert row is not None
    return row["xmin"], row["xmax"]


async def test_a_sample_from_a_listed_instance_neither_locks_nor_rewrites_its_run(store):
    """A run's samples must not queue behind each other on its catalogue row."""
    first = await store.record_operation_measurement(measurement=_measurement(), run=_run())
    assert first == "stored"
    # As if recency had just been bumped, so the once-a-second bump is not what is seen.
    async with store.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_operation_profiling_runs "
            "SET received_at = NOW() + INTERVAL '1 hour' WHERE run_id = $1",
            "run-1",
        )
    before = await _run_row_version(store.pool)

    for index in range(3):
        result = await store.record_operation_measurement(
            measurement=_measurement(measurement_id=f"msm_more_{index}", payload_hash=f"h-{index}"),
            run=_run(),
        )
        assert result == "stored"

    assert await _run_row_version(store.pool) == before
    run = await _profiling_run(store, "run-1")
    assert run is not None
    assert run["admission_instances"] == [{"instance": "cp-1", "max_operations": 200}]


async def _startup_of_an_earlier_release(store, *, startup_path: str, **fields: Any) -> str:
    """One startup as the release that measured them left it, which this one cannot write."""
    measurement = _measurement(
        measurement_id=f"msm_{startup_path}",
        interaction_id=f"msm_{startup_path}",
        payload_hash=f"h-{startup_path}",
        operation="attempt.startup",
        request_kind="attempt.startup",
        coverage_scope="host_startup",
        producer="runner",
        outcome="dispatched",
        record={
            "schema_version": 3,
            "operation": "attempt.startup",
            "stages": [
                {
                    "stage": "supervisor_acquire",
                    "start_offset_us": 0,
                    "duration_us": 900,
                    "children": [
                        {"stage": "cli_spawn", "duration_us": 690, "source": "sandbox_manager"}
                    ],
                }
            ],
            "spans": [
                {"span_id": 1, "name": "supervisor_acquire", "start_offset_us": 0, "duration_us": 9}
            ],
            "dropped_spans": 2,
            "facts": {"startup_path": startup_path, "container_action": "create"},
        },
        **fields,
    )
    await store.record_operation_measurement(
        measurement=measurement, run=_run(operations=["attempt.startup"])
    )
    async with store.pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE agent_operation_measurements
            SET attempt_id = 7, lease_generation = 3, startup_path = $2,
                runtime_id = 'claude-code', runtime_version = '2.0.0',
                execution_profile = 'untrusted-kata-v1'
            WHERE measurement_id = $1
            """,
            measurement["measurement_id"],
            startup_path,
        )
    return str(measurement["measurement_id"])


async def test_a_startup_that_an_earlier_release_stored_is_still_read(store, monkeypatch):
    """The administrator finds it in the list, by its attempt and in its run's summary."""
    monkeypatch.setenv("ADMIN_TOKEN", "store-admin-token")
    stored = await _startup_of_an_earlier_release(store, startup_path="new_group")
    await store.record_operation_measurement(
        measurement=_measurement(), run=_run(operations=["attempt.startup"])
    )
    app = FastAPI()
    app.include_router(admin_measurements.router)
    use_services(app, storage=Storage(store.pool))
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": "Bearer store-admin-token"},
    ) as admin:
        answers = {
            path: await admin.get(f"/admin/agent/{path}")
            for path in (
                "measurements?operation=attempt.startup",
                "measurements?run_id=run-1&attempt_id=7",
                f"measurements/{stored}",
                "profiling-runs/run-1/summary",
                "profiling-runs",
            )
        }
    assert {answer.status_code for answer in answers.values()} == {200}
    named, by_attempt, detail, summary, runs = (answer.json() for answer in answers.values())

    for page in (named, by_attempt):
        (listed,) = described(views.MeasurementPage, page)["measurements"]
        assert (listed["measurement_id"], listed["startup_path"]) == (stored, "new_group")
        assert (listed["attempt_id"], listed["lease_generation"]) == (7, 3)
    record = described(views.MeasurementDetail, detail)["record"]
    assert record["stages"][0]["children"][0]["stage"] == "cli_spawn"
    assert (len(record["spans"]), record["dropped_spans"]) == (1, 2)
    (startup,) = [
        group
        for group in described(views.MeasurementRunSummary, summary)["groups"]
        if group["group"]["operation"] == "attempt.startup"
    ]
    assert (startup["eligible_count"], startup["group"]["runtime_id"]) == (1, "claude-code")
    assert [run["run_id"] for run in described(views.ProfilingRunCatalogue, runs)["runs"]] == [
        "run-1"
    ]


async def test_the_four_startup_paths_are_never_averaged_together(store):
    """A new group and a live reuse are different operations, not one mean."""
    for path, duration in (("new_group", 1_000_000), ("reuse_live", 1_000), ("resume_stopped", 2)):
        await _startup_of_an_earlier_release(store, startup_path=path, duration_us=duration)

    summary = await store.summarize_operation_measurements(run_id="run-1")

    by_path = {row["group"]["startup_path"]: row for row in summary}
    assert set(by_path) == {"new_group", "reuse_live", "resume_stopped"}
    assert by_path["new_group"]["p50_us"] == 1_000_000
    assert by_path["reuse_live"]["p50_us"] == 1_000


async def test_a_caller_cannot_group_away_a_required_dimension(store):
    """The dimensions that decide comparability are not the caller's to remove."""
    await store.record_operation_measurement(measurement=_measurement(), run=_run())

    summary = await store.summarize_operation_measurements(run_id="run-1", group_by=[])

    group = summary[0]["group"]
    for required in (
        "operation",
        "request_kind",
        "boundary_version",
        "coverage_scope",
        "runtime_id",
        "runtime_version",
        "execution_profile",
    ):
        assert required in group

    with pytest.raises(ValueError):
        await store.summarize_operation_measurements(run_id="run-1", group_by=["nonsense"])


async def test_a_run_that_changed_what_it_selects_is_refused(store):
    """Every part that says what the experiment is is compared, not only the target."""
    await store.record_operation_measurement(measurement=_measurement(), run=_run())

    for changed in (
        _run(operations=["terminal.open"]),
        _run(target={"sandbox_id": "asbx_2"}),
        _run(config_version=2),
        _run(expires_at=RUN_EXPIRES_AT + timedelta(days=1)),
        _run(expires_at=RUN_EXPIRES_AT - timedelta(minutes=5)),
        _run(admission_instances=[{"instance": "cp-1", "max_operations": 500}]),
    ):
        result = await store.record_operation_measurement(
            measurement=_measurement(measurement_id="msm_x", payload_hash="h-x"),
            run=changed,
        )
        assert result == "run_conflict"
        assert await store.get_operation_measurement("msm_x") is None

    run = await _profiling_run(store, "run-1")
    assert run is not None
    assert run["target"] == {"sandbox_id": "asbx_1"}
    assert run["expires_at"] == RUN_EXPIRES_AT
    assert run["admission_instances"] == [{"instance": "cp-1", "max_operations": 200}]

    # The comparison is on the instant, not on its ISO spelling.
    shifted = RUN_EXPIRES_AT.astimezone(timezone(timedelta(hours=8)))
    result = await store.record_operation_measurement(
        measurement=_measurement(measurement_id="msm_x", payload_hash="h-x"),
        run=_run(expires_at=shifted),
    )
    assert result == "stored"


async def _simultaneously(first: Any, second: Any) -> list[Any]:
    """Run two writes concurrently, each on its own connection, and return both outcomes."""
    return list(await asyncio.gather(first, second))


async def test_two_writers_creating_one_run_at_once_both_succeed(store):
    """Compatible manifests racing to create a run do not raise at each other.

    ``SELECT ... FOR UPDATE`` cannot lock a row that does not exist.
    """
    first, second = await _simultaneously(
        store.record_operation_measurement(
            measurement=_measurement(measurement_id="msm_a", payload_hash="h-a"),
            run=_run(admission_instances=[{"instance": "cp-1", "max_operations": 200}]),
        ),
        store.record_operation_measurement(
            measurement=_measurement(measurement_id="msm_b", payload_hash="h-b"),
            run=_run(admission_instances=[{"instance": "cp-2", "max_operations": 200}]),
        ),
    )

    assert first == "stored" and second == "stored"
    assert await store.get_operation_measurement("msm_a") is not None
    assert await store.get_operation_measurement("msm_b") is not None
    run = await _profiling_run(store, "run-1")
    assert run is not None
    assert sorted(item["instance"] for item in run["admission_instances"]) == ["cp-1", "cp-2"]


async def test_two_incompatible_manifests_at_once_admit_exactly_one(store):
    """Only one experiment may own a run id, however the race resolves."""
    results = await _simultaneously(
        store.record_operation_measurement(
            measurement=_measurement(measurement_id="msm_a", payload_hash="h-a"),
            run=_run(target={"host": "host-a"}),
        ),
        store.record_operation_measurement(
            measurement=_measurement(measurement_id="msm_b", payload_hash="h-b"),
            run=_run(target={"host": "host-b"}),
        ),
    )

    assert sorted(results) == ["run_conflict", "stored"]
    run = await _profiling_run(store, "run-1")
    assert run is not None
    winner = "msm_a" if run["target"] == {"host": "host-a"} else "msm_b"
    loser = "msm_b" if winner == "msm_a" else "msm_a"
    assert await store.get_operation_measurement(winner) is not None
    assert await store.get_operation_measurement(loser) is None


async def test_the_same_measurement_retried_at_once_is_one_sample(store):
    """Concurrent retries of one record leave one row and no error either."""
    queued_run = _run()
    results = await _simultaneously(
        store.record_operation_measurement(measurement=_measurement(), run=queued_run),
        store.record_operation_measurement(measurement=_measurement(), run=queued_run),
    )

    assert sorted(results) == ["duplicate", "stored"]
    page = await store.list_operation_measurements()
    assert [row["measurement_id"] for row in page] == ["msm_1"]


@pytest.mark.parametrize("first_expiry, second_expiry", [(None, RUN_EXPIRES_AT)])
async def test_continuous_and_timed_manifests_cannot_share_an_identity(
    store, first_expiry, second_expiry
):
    """A null expiry is an immutable choice, not a missing comparison field."""
    initial = _run(expires_at=first_expiry)
    assert (
        await store.record_operation_measurement(measurement=_measurement(), run=initial)
        == "stored"
    )
    assert (
        await store.record_operation_measurement(measurement=_measurement(), run=initial)
        == "duplicate"
    )
    assert (
        await store.record_operation_measurement(
            measurement=_measurement(measurement_id="msm_changed", payload_hash="changed"),
            run=_run(expires_at=second_expiry),
        )
        == "run_conflict"
    )
    assert await store.get_operation_measurement("msm_changed") is None
    stored = await _profiling_run(store, "run-1")
    assert stored["expires_at"] == first_expiry
