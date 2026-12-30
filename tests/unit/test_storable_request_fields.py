"""Every number and name a request carries into the database is one Postgres can store.

Postgres refuses an integer wider than its column and NUL in text. A request that holds one is
answered with 422 instead of failing at the query, and a host's report has its text cleaned.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError

from cloud_agent.schemas import resources, workers
from cloud_agent.schemas.hosts import HostHeartbeatRequest, HostRegisterRequest
from cloud_agent_shared.storable_fields import BIGINT_MAX, BIGINT_MIN, INTEGER_MAX

if TYPE_CHECKING:
    from collections.abc import Iterator

_CONTRACT = json.loads(
    (Path(__file__).resolve().parents[2] / "apps/backend/openapi.json").read_text()
)
_SCHEMAS = _CONTRACT["components"]["schemas"]

#: Integers with no bound of their own, and what keeps each out of a query.
_UNBOUNDED = {
    "PutArchiveObject.content_length": "signed into a request to S3, never stored",
    "UploadArchivePart.content_length": "signed into a request to S3, never stored",
    "HostHeartbeatRequest.settings_applied": "reported_values drops one out of range",
    "HostHeartbeatRequest.settings_local": "reported_values drops one out of range",
    "SetHostSettingsRequest.settings": "validate_admin_change holds each to its setting's range",
    "SandboxIncident.details": "kept as jsonb, which holds a number of any size",
    **dict.fromkeys(
        (
            f"SandboxResourceSample.{field}"
            for field in (
                "memory_bytes",
                "memory_limit_bytes",
                "pids",
                "io_read_bytes",
                "io_write_bytes",
                "net_rx_bytes",
                "net_tx_bytes",
            )
        ),
        "kept as jsonb, and a sample the statement refuses is left out of the batch alone",
    ),
}


def _integers(
    schema: dict[str, Any], name: str, seen: frozenset[str] = frozenset()
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Each integer in ``schema``, named by the model that declares it and its field."""
    if "$ref" in schema:
        model = schema["$ref"].rsplit("/", 1)[-1]
        if model not in seen:
            yield from _integers(_SCHEMAS[model], model, seen | {model})
        return
    for keyword in ("anyOf", "oneOf", "allOf"):
        for option in schema.get(keyword, ()):
            yield from _integers(option, name, seen)
    if schema.get("type") == "integer" and "enum" not in schema and "const" not in schema:
        yield name, schema
    for field, value in schema.get("properties", {}).items():
        yield from _integers(value, f"{name.split('.')[0]}.{field}", seen)
    for held in (schema.get("items"), schema.get("additionalProperties")):
        if isinstance(held, dict):
            yield from _integers(held, name, seen)


def _request_integers() -> dict[str, list[dict[str, Any]]]:
    """Every integer of a request body, a query or a header, by name."""
    found: dict[str, list[dict[str, Any]]] = {}
    for path, methods in _CONTRACT["paths"].items():
        for method, operation in methods.items():
            route = f"{method.upper()} {path}"
            inputs = [
                (f"{route} {parameter['name']}", parameter["schema"])
                for parameter in operation.get("parameters", ())
                # ``refuse_unstorable_parameters`` holds an id in a path to a ``bigint``.
                if parameter["in"] in {"query", "header"}
            ]
            body = operation.get("requestBody", {"content": {}})
            inputs += [(route, content["schema"]) for content in body["content"].values()]
            for name, schema in inputs:
                for field, integer in _integers(schema, name):
                    found.setdefault(field, []).append(integer)
    return found


def _fits_a_column(integer: dict[str, Any]) -> bool:
    lowest = integer.get("minimum", integer.get("exclusiveMinimum"))
    highest = integer.get("maximum", integer.get("exclusiveMaximum"))
    # As floats: the document rounds the largest ``bigint`` up to one.
    return (
        lowest is not None
        and highest is not None
        and float(lowest) >= float(BIGINT_MIN)
        and float(highest) <= float(BIGINT_MAX)
    )


def test_every_integer_a_request_carries_has_a_bound() -> None:
    integers = _request_integers()
    assert len(integers) > 150
    unbounded = {name for name, found in integers.items() if not all(map(_fits_a_column, found))}
    assert unbounded == set(_UNBOUNDED), (
        "Give the field a type of cloud_agent_shared.storable_fields and a lower bound, "
        "or name here what keeps it out of a query."
    )


def test_a_number_for_an_integer_column_is_bounded_by_it() -> None:
    integers = _request_integers()
    names = [
        "AgentPendingMessageSendNow.revision",
        "AgentPendingMessageUpdate.revision",
        "DELETE /v1/agent/skills/{skill_id} revision",
        "DELETE /v1/agent/threads/{thread_id}/messages/{message_id} revision",
        "GoalInput.max_rounds",
        "GoalRequest.revision",
        "GoalRevisionRequest.revision",
        "UpdateSkill.revision",
        "WorkerProcessObservation.process_seq",
        "WorkerProcessObservation.tool_call_seqs",
        "WorkerToolCallResources.call_seq",
        "WorkerToolCallResources.process_count",
    ]
    bounds = {name: {found["maximum"] for found in integers[name]} for name in names}
    assert bounds == {key: {INTEGER_MAX} for key in names}


_GENERATIONS = {
    "sandbox_generation": 1,
    "activation_generation": 1,
    "residency_generation": 1,
}
_RESERVE = {
    "sandbox_id": "asbx_1",
    "container_name": "container-1",
    "runtime_id": "codex",
    "execution_profile": "trusted-v1",
    "host": "runner-a",
}
_TURN = {
    "measurement_id": "measurement-1",
    "report_seq": 1,
    "state": "collecting",
    "window": {"duration_ms": 1, "observed_through_ms": 1},
    "cpu": {
        "status": "unavailable",
        "method": "live_and_exit_task_counters",
        "capacity_cores": None,
    },
    "memory": {
        "status": "unavailable",
        "method": "sampled_member_pss",
        "sample_interval_ms": 1,
    },
    "storage_io": {"status": "unavailable", "method": "task_io_accounting"},
}


def test_a_host_names_nothing_with_a_character_postgres_refuses() -> None:
    requests: list[tuple[type[BaseModel], dict[str, Any], list[str]]] = [
        (workers.WorkerClaimRequest, {"attestation": {}}, ["worker_id"]),
        (
            workers.WorkerSandboxReserveRequest,
            _RESERVE,
            [
                "sandbox_id",
                "container_name",
                "runtime_id",
                "runtime_version",
                "sandbox_image_digest",
                "host",
                "memory_limit",
                "cpu_limit",
                "fork_helper_version",
            ],
        ),
        (
            workers.WorkerSandboxRunningRequest,
            {**_GENERATIONS, "context_status": "new"},
            ["container_id"],
        ),
        (workers.WorkerSandboxResidencyRequest, {}, ["sandbox_id"]),
        (
            workers.WorkerSandboxSettleRequest,
            {**_GENERATIONS, "context_status": "live"},
            ["native_session_id", "base_sha"],
        ),
        (resources.WorkerTurnResourcesRequest, _TURN, ["measurement_id"]),
    ]
    wrong = []
    for model, body, names in requests:
        whole = {**body, **dict.fromkeys(names, "name-one")}
        model.model_validate(whole)
        for name in names:
            for text in ("name\x00", "name\ud800"):
                refused = []
                try:
                    model.model_validate({**whole, name: text})
                except ValidationError as error:
                    refused = [found["loc"] for found in error.errors()]
                if refused != [(name,)]:
                    wrong.append((model.__name__, name, text, refused))
    assert not wrong


def test_what_a_host_describes_itself_with_is_cleaned() -> None:
    """Refusing the report would keep the host out of the pool, or lose its beat."""
    odd, clean = "a\x00b\ud800", "a\ufffdb\ufffd"
    described = {
        "runtime_versions": {odd: odd},
        "runtime_versions_available": {odd: [odd]},
        "sandbox_runtime": odd,
        "sandbox_image_digest": odd,
    }
    expected = {
        "runtime_versions": {clean: clean},
        "runtime_versions_available": {clean: [clean]},
        "sandbox_runtime": clean,
        "sandbox_image_digest": clean,
    }
    texts = ("physical_host", "launch_error", "runner_version")
    beat = HostHeartbeatRequest.model_validate(
        {**described, **dict.fromkeys(texts, odd), "capabilities": [odd]}
    )
    assert beat.model_dump(include={*described, *texts, "capabilities"}) == {
        **expected,
        **dict.fromkeys(texts, clean),
        "capabilities": [clean],
    }
    kernels = ("host_kernel", "guest_kernel")
    attested = workers.WorkerClaimAttestation.model_validate(
        {
            **described,
            **dict.fromkeys(kernels, odd),
            "helper_versions": {odd: odd},
            "runner_capabilities": [odd],
        }
    )
    assert attested.model_dump(
        include={*described, *kernels, "helper_versions", "runner_capabilities"}
    ) == {
        **expected,
        **dict.fromkeys(kernels, clean),
        "helper_versions": {clean: clean},
        "runner_capabilities": [clean],
    }
    registered = HostRegisterRequest.model_validate(
        {
            "enroll_token": "token",
            "name": "runner-a",
            "slots_total": 1,
            "sandbox_manager_url": "http://runner-a:8092",
            "capabilities": [odd],
            "labels": {odd: odd},
            "runner_version": odd,
        }
    )
    assert registered.capabilities == [clean]
    assert registered.labels == {clean: clean}
    assert registered.runner_version == clean


def test_a_process_with_an_odd_name_does_not_lose_the_report() -> None:
    call = {"call_seq": 1, "tool_use_id": "a\x00", "tool_name": "b\x00", "process_count": 1}
    process = {
        "process_seq": 1,
        "uid": 0,
        "pid": 1,
        "tgid": 1,
        "comm": "c\x00",
        "executable": "/d\x00",
        "started_offset_ms": 0,
        "tool_call_seqs": [1],
    }
    report = resources.WorkerResourcesRequest.model_validate(
        {
            "sampler_version": "shared-member-v1",
            "process_observer": "kata-guest-ebpf-v1",
            "tool_calls": [call],
            "processes": [process],
        }
    )
    assert (report.tool_calls[0].tool_use_id, report.tool_calls[0].tool_name) == (
        "a\ufffd",
        "b\ufffd",
    )
    assert (report.processes[0].comm, report.processes[0].executable) == ("c\ufffd", "/d\ufffd")
