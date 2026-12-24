"""The compute autoscaler is a fenced state machine, not a browser loop."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

import pytest

from cloud_agent.application.compute_autoscale import (
    CloudLabAutoscaler,
    desired_slots_v1,
)
from cloud_agent.domain.chameleon import DEFAULT_CHAMELEON_NODE_TYPES
from cloud_agent.domain.cloudlab import DEFAULT_CLOUDLAB_NODE_TYPES
from cloud_agent.domain.compute import fingerprint
from cloud_agent.ports.errors import ConflictCode, StorageConflict

if TYPE_CHECKING:
    from cloud_agent.ports.compute_resources import ComputeResourceRepository
    from cloud_agent.ports.host_pool import HostPoolRepository

NOW = datetime(2026, 10, 11, 16, 0, tzinfo=UTC)
GIB = 1024**3


def policy(**changes: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "revision": 4,
        "enabled": True,
        "min_hosts": 0,
        "max_hosts": 2,
        "connection_id": "cloudlab-connection",
        "configuration": {
            "project": "staging",
            "profile_project": "cloud-agent",
            "profile_name": "cloud-agent-node",
            "duration": 4,
            "host_key_source": "registration",
        },
        "deployment_profiles": ["profile-a", "profile-b", "rotation-spare"],
        "sandbox_storage_path": None,
        "renewal_policy": {"enabled": False},
        "slot_policy": {"formula_version": 1},
        "scale_up_sustain_seconds": 120,
        "scale_down_idle_seconds": 600,
        "cooldown_seconds": 300,
        "scale_down_enabled": False,
    }
    value.update(changes)
    return value


def runtime(**changes: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "generation": 0,
        "pressure_since": None,
        "idle_since": None,
        "cooldown_until": None,
        "queue_pressure": 0,
        "slot_status": [],
        "last_decision": {},
        "blocker_code": None,
        "blocker_message": None,
        "observed_at": NOW,
        "updated_at": NOW,
    }
    value.update(changes)
    return value


RETIREMENTS = {"retire", "discard"}


def member(
    allocation_id: str,
    *,
    state: str = "active",
    operation_state: str = "succeeded",
    operation_kind: str = "acquire",
    acquire_state: str | None = None,
    created_at: datetime = NOW,
    updating: bool = False,
) -> dict[str, Any]:
    return {
        "allocation_id": allocation_id,
        "deployment_profile": f"profile-{allocation_id}",
        "state": state,
        "latest_operation_id": f"operation-{allocation_id}",
        "latest_operation_kind": operation_kind,
        "latest_operation_state": operation_state,
        "latest_operation_message": None,
        "latest_retire_kind": operation_kind if operation_kind in RETIREMENTS else None,
        "latest_retire_state": operation_state if operation_kind in RETIREMENTS else None,
        "latest_acquire_state": operation_state if acquire_state is None else acquire_state,
        "host": f"host-{allocation_id}",
        "slots_total": 6,
        "slots_desired": 6,
        "created_at": created_at,
        "updated_at": created_at,
        "updating": updating,
    }


def host(
    allocation_id: str,
    *,
    slots_used: int = 0,
    retained_groups: int = 0,
    slots_total: int = 6,
    slots_desired: int | None = 6,
    sampled_at: datetime | None = NOW,
    heartbeat_at: datetime | None = NOW,
    launch_error: str | None = None,
    new_sandbox_error: str | None = None,
    held_sandboxes: bool = False,
    drain_fence_active: bool = False,
    snapshot: object | None = None,
) -> dict[str, Any]:
    return {
        "allocation_id": allocation_id,
        "host": f"host-{allocation_id}",
        "status": "online",
        "enrolled": True,
        "last_heartbeat_at": heartbeat_at,
        "launch_error": launch_error,
        "new_sandbox_error": new_sandbox_error,
        "held_sandboxes": held_sandboxes,
        "drain_fence_active": drain_fence_active,
        "slots_used": slots_used,
        "slots_total": slots_total,
        "slots_desired": slots_desired,
        "retained_groups": retained_groups,
        "capacity_sampled_at": sampled_at,
        "capacity_snapshot": snapshot
        if snapshot is not None
        else {"cpu_logical_count": 16, "memory_total_bytes": 64 * GIB},
    }


class Repository:
    def __init__(
        self,
        *,
        configured_policy: dict[str, Any],
        configured_runtime: dict[str, Any],
        members: list[dict[str, Any]],
        slot_results: dict[str, dict[str, Any]] | None = None,
        cloudlab_defaults: dict[str, Any] | None = None,
    ) -> None:
        self.state: dict[str, Any] = {
            "policy": configured_policy,
            "runtime": configured_runtime,
            "members": members,
            "profile_reservations": [],
        }
        self.runtime_updates: list[dict[str, Any]] = []
        self.scale_ups: list[dict[str, Any]] = []
        self.scale_downs: list[dict[str, Any]] = []
        self.slot_target_writes: list[dict[str, Any]] = []
        self.slot_results = slot_results or {}
        self.cloudlab_defaults = cloudlab_defaults or {}
        self.now = NOW

    async def provider_defaults(self, provider_id: str) -> dict[str, Any]:
        assert provider_id == "cloudlab"
        return deepcopy(self.cloudlab_defaults)

    async def sign_in_key(self) -> str | None:
        return "ssh-connection"

    async def get_cloudlab_autoscaling(self) -> dict[str, Any]:
        return deepcopy(self.state)

    async def update_cloudlab_autoscaling_runtime(
        self, *, expected_generation: int, runtime: dict[str, Any]
    ) -> dict[str, Any]:
        assert expected_generation == self.state["runtime"]["generation"]
        self.runtime_updates.append(deepcopy(runtime))
        updated = {
            **self.state["runtime"],
            **runtime,
            "generation": expected_generation + 1,
            "observed_at": self.now,
            "updated_at": self.now,
        }
        self.state["runtime"] = updated
        return deepcopy(updated)

    async def create_autoscale_allocation_operation(self, **values: Any) -> dict[str, Any]:
        assert values["expected_generation"] == self.state["runtime"]["generation"]
        self.scale_ups.append(deepcopy(values))
        return {"operation": {"id": "up"}, "runtime": self.state["runtime"]}

    async def queue_autoscale_retire(self, **values: Any) -> dict[str, Any]:
        assert values["expected_generation"] == self.state["runtime"]["generation"]
        self.scale_downs.append(deepcopy(values))
        return {"operation": {"id": "down"}, "runtime": self.state["runtime"]}

    async def apply_cloudlab_autoscaling_slot_target(
        self,
        *,
        expected_revision: int,
        expected_generation: int,
        allocation_id: str,
        host: str | None,
        target_slots: int | None,
        capacity_sampled_at: datetime | None,
        capacity_snapshot: dict[str, Any] | None,
    ) -> dict[str, Any]:
        values = {
            "expected_revision": expected_revision,
            "expected_generation": expected_generation,
            "allocation_id": allocation_id,
            "host": host,
            "target_slots": target_slots,
            "capacity_sampled_at": capacity_sampled_at,
            "capacity_snapshot": capacity_snapshot,
        }
        self.slot_target_writes.append(deepcopy(values))
        result = deepcopy(self.slot_results.get(allocation_id))
        if result is not None:
            return result
        if target_slots is None:
            return {"outcome": "held", "blocker_code": None}
        return {
            "outcome": "ready",
            "blocker_code": None,
            "slots_desired": target_slots,
            "slots_total": target_slots,
        }


class HostPool:
    def __init__(
        self,
        *,
        hosts: list[dict[str, Any]] | None = None,
        runnable: int = 0,
        backoff: int = 0,
        free: int = 0,
        unmatched: int | None = None,
        templates: list[str] | None = None,
        active_host: str | None = None,
        repeated: int = 0,
    ) -> None:
        self.hosts = hosts or []
        self.runnable = runnable
        self.backoff = backoff
        self.free = free
        self.unmatched = unmatched
        self.templates = (
            [str(item["host"]) for item in self.hosts] if templates is None else templates
        )
        self.active_host = active_host
        self.repeated = repeated
        self.now = NOW
        self.slot_writes: list[tuple[str, int | None]] = []

    async def autoscaling_observation(
        self,
        *,
        expected_deployment_sha: str,
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
    ) -> dict[str, Any]:
        assert expected_deployment_sha == "deployment-sha"
        assert max_running_turns_per_user == 4  # the setting's default
        observation: dict[str, Any] = {
            "observed_at": self.now,
            "active_host": self.active_host,
            "runnable_new_group_jobs": self.runnable,
            "backoff_new_group_jobs": self.backoff,
            "repeated_restores": self.repeated,
            "fresh_effective_free_slots": self.free,
            "unmatched_new_group_jobs": (
                max(0, self.runnable - self.free) if self.unmatched is None else self.unmatched
            ),
            "autoscaling_template_hosts": list(self.templates),
            "hosts": deepcopy(self.hosts),
        }
        return observation

    async def set_host_slots_desired(self, *, host: str, slots: int | None) -> str:
        self.slot_writes.append((host, slots))
        return "ok"


def autoscaler(repository: Repository, hosts: HostPool) -> CloudLabAutoscaler:
    return CloudLabAutoscaler(
        repository=cast("ComputeResourceRepository", repository),
        host_pool=cast("HostPoolRepository", hosts),
        expected_deployment_sha="deployment-sha",
    )


@pytest.mark.parametrize(
    ("snapshot", "expected"),
    [
        ({"cpu_logical_count": 16, "memory_total_bytes": 64 * GIB}, (6, None)),
        (
            {"cpu_logical_count": 512, "memory_total_bytes": 1024 * GIB},
            (128, None),
        ),
        (
            {"cpu_logical_count": 4, "memory_total_bytes": 64 * GIB},
            (None, "capacity_below_minimum"),
        ),
        ({"cpu_logical_count": 16}, (None, "capacity_incomplete")),
        (None, (None, "capacity_missing")),
    ],
)
def test_slot_formula_v1(snapshot: object, expected: tuple[int | None, str | None]) -> None:
    assert desired_slots_v1(snapshot) == expected


@pytest.mark.asyncio
async def test_below_minimum_queues_one_acquire_immediately() -> None:
    repository = Repository(
        configured_policy=policy(min_hosts=1),
        configured_runtime=runtime(),
        members=[],
    )
    pool = HostPool()

    await autoscaler(repository, pool).reconcile()

    assert len(repository.scale_ups) == 1
    queued = repository.scale_ups[0]
    assert queued["decision"] == {"action": "scale_up_minimum"}
    assert queued["expected_generation"] == 1
    assert queued["allocation"]["configuration"]["host_key_source"] == "registration"
    # It signs in with the one SSH key every server does.
    assert queued["allocation"]["ssh_connection_id"] == "ssh-connection"
    assert queued["allocation"]["configuration"]["ssh_credential_ref"] == "ssh-connection"
    assert queued["allocation"]["configuration"]["node_types"] == list(DEFAULT_CLOUDLAB_NODE_TYPES)
    assert queued["parameters"]["configuration"]["node_types"] == list(DEFAULT_CLOUDLAB_NODE_TYPES)
    assert queued["parameters"]["configuration"]["node_type_binding"] == "phystype"
    assert queued["fingerprint"] == fingerprint("acquire", queued["parameters"])


@pytest.mark.parametrize(
    ("refusal", "blocker"),
    [
        # The policy or its runtime moved on: the next pass decides again.
        (StorageConflict(ConflictCode.REVISION_CONFLICT), None),
        (StorageConflict(ConflictCode.AUTOSCALING_RUNTIME_CONFLICT), None),
        (StorageConflict(ConflictCode.AUTOSCALING_AT_CAPACITY), "autoscaling_at_capacity"),
        # Only the store's code says a refusal is stale, never an error's text.
        (ValueError("revision_conflict"), "revision_conflict"),
    ],
)
@pytest.mark.asyncio
async def test_a_refused_action_is_a_blocker_unless_the_view_was_stale(
    refusal: ValueError, blocker: str | None
) -> None:
    repository = Repository(
        configured_policy=policy(min_hosts=1), configured_runtime=runtime(), members=[]
    )

    async def refuse(**_: Any) -> dict[str, Any]:
        raise refusal

    repository.create_autoscale_allocation_operation = refuse  # type: ignore[method-assign]

    await autoscaler(repository, HostPool()).reconcile()

    blockers = [update.get("blocker_code") for update in repository.runtime_updates]
    assert (blocker in blockers) if blocker else not any(blockers)


@pytest.mark.asyncio
async def test_a_chameleon_policy_queues_a_chameleon_lease() -> None:
    repository = Repository(
        configured_policy=policy(
            min_hosts=1,
            provider_id="chameleon",
            connection_id="chameleon-connection",
            configuration={"duration": 24, "host_key_source": "registration"},
        ),
        configured_runtime=runtime(),
        members=[],
    )

    await autoscaler(repository, HostPool()).reconcile()

    assert len(repository.scale_ups) == 1
    queued = repository.scale_ups[0]
    assert queued["request_id"].startswith("autoscale:chameleon:up:")
    for snapshot in (queued["allocation"], queued["parameters"]):
        assert snapshot["provider_id"] == "chameleon"
        assert snapshot["configuration"]["node_types"] == list(DEFAULT_CHAMELEON_NODE_TYPES)
        # CloudLab's profile parameter means nothing to a Chameleon lease.
        assert "node_type_binding" not in snapshot["configuration"]
    assert queued["allocation"]["name"].startswith("Chameleon autoscale")
    assert queued["allocation"]["configuration"]["credential_ref"] == "chameleon-connection"
    assert queued["fingerprint"] == fingerprint("acquire", queued["parameters"])


@pytest.mark.asyncio
async def test_existing_policy_snapshots_current_defaults_for_each_new_allocation() -> None:
    configured_policy = policy(min_hosts=1)
    repository = Repository(
        configured_policy=configured_policy,
        configured_runtime=runtime(),
        members=[],
        cloudlab_defaults={"node_types": ["r650", "c6620"], "node_type_binding": "hardware"},
    )
    controller = autoscaler(repository, HostPool())

    await controller.reconcile()
    repository.cloudlab_defaults = {
        "node_types": ["c6620", "r6615"],
        "node_type_binding": "nodeType",
    }
    await controller.reconcile()

    assert len(repository.scale_ups) == 2
    first, second = repository.scale_ups
    for snapshot_name in ("allocation", "parameters"):
        assert first[snapshot_name]["configuration"]["node_types"] == ["r650", "c6620"]
        assert first[snapshot_name]["configuration"]["node_type_binding"] == "hardware"
        assert second[snapshot_name]["configuration"]["node_types"] == ["c6620", "r6615"]
        assert second[snapshot_name]["configuration"]["node_type_binding"] == "nodeType"
    assert "node_types" not in configured_policy["configuration"]
    assert first["fingerprint"] == fingerprint("acquire", first["parameters"])
    assert second["fingerprint"] == fingerprint("acquire", second["parameters"])


@pytest.mark.asyncio
@pytest.mark.parametrize("node_types", [["r650"], []])
async def test_explicit_policy_preferences_override_saved_defaults(node_types: list[str]) -> None:
    configuration = {
        **policy()["configuration"],
        "node_types": node_types,
        "node_type_binding": "customType",
        "bindings": {"phystype": "c6525-25g"},
    }
    repository = Repository(
        configured_policy=policy(min_hosts=1, configuration=configuration),
        configured_runtime=runtime(),
        members=[],
        cloudlab_defaults={"node_types": ["c6620"], "node_type_binding": "hardware"},
    )

    await autoscaler(repository, HostPool()).reconcile()

    assert len(repository.scale_ups) == 1
    queued = repository.scale_ups[0]
    for snapshot_name in ("allocation", "parameters"):
        supplied = queued[snapshot_name]["configuration"]
        assert supplied["node_types"] == node_types
        assert supplied["node_type_binding"] == "customType"
        assert supplied["bindings"] == {"phystype": "c6525-25g"}


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["active", "provisioning"])
async def test_cancelled_retire_member_still_counts_toward_minimum(state: str) -> None:
    repository = Repository(
        configured_policy=policy(min_hosts=1),
        configured_runtime=runtime(),
        members=[
            member(
                "a",
                state=state,
                operation_kind="retire",
                operation_state="cancelled",
                acquire_state="succeeded",
            )
        ],
    )
    pool = HostPool(hosts=[host("a")] if state == "active" else [])

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []


@pytest.mark.asyncio
async def test_steady_state_still_persists_a_controller_heartbeat() -> None:
    repository = Repository(
        configured_policy=policy(enabled=False),
        configured_runtime=runtime(last_decision={"action": "disabled"}),
        members=[],
    )
    pool = HostPool()

    await autoscaler(repository, pool).reconcile()
    await autoscaler(repository, pool).reconcile()

    assert len(repository.runtime_updates) == 2
    assert repository.state["runtime"]["generation"] == 2


@pytest.mark.asyncio
async def test_pressure_must_be_sustained_before_scale_up() -> None:
    repository = Repository(
        configured_policy=policy(scale_up_sustain_seconds=120),
        configured_runtime=runtime(),
        members=[member("a")],
    )
    pool = HostPool(hosts=[host("a", slots_used=6)], runnable=1, free=0)

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []
    assert repository.state["runtime"]["pressure_since"] == NOW
    assert repository.state["runtime"]["queue_pressure"] == 1

    repository.state["runtime"]["pressure_since"] = NOW - timedelta(seconds=121)
    await autoscaler(repository, pool).reconcile()

    assert len(repository.scale_ups) == 1
    assert repository.scale_ups[0]["decision"] == {"action": "scale_up_pressure"}


@pytest.mark.asyncio
async def test_a_turn_in_claim_backoff_is_no_demand_for_a_new_host() -> None:
    """No claim would hand it out yet, so a full pool does not grow for it."""
    repository = Repository(
        configured_policy=policy(scale_up_sustain_seconds=120),
        configured_runtime=runtime(pressure_since=NOW - timedelta(seconds=121)),
        members=[member("a")],
    )
    pool = HostPool(hosts=[host("a", slots_used=6)], backoff=1, free=0)

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []
    assert repository.state["runtime"]["queue_pressure"] == 0
    assert repository.state["runtime"]["pressure_since"] is None


@pytest.mark.asyncio
async def test_pressure_allows_only_one_probe_before_a_template_exists() -> None:
    repository = Repository(
        configured_policy=policy(max_hosts=3, scale_up_sustain_seconds=0),
        configured_runtime=runtime(pressure_since=NOW),
        members=[],
    )
    pool = HostPool(runnable=1, unmatched=1, templates=[])

    await autoscaler(repository, pool).reconcile()

    assert len(repository.scale_ups) == 1

    repository = Repository(
        configured_policy=policy(max_hosts=3, scale_up_sustain_seconds=0),
        configured_runtime=runtime(pressure_since=NOW),
        members=[member("probe", state="provisioning")],
    )
    pool = HostPool(hosts=[host("probe")], runnable=1, unmatched=1, templates=[])

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []


@pytest.mark.asyncio
async def test_unresolved_slot_sizing_blocks_pressure_but_not_minimum_recovery() -> None:
    stale = host("a", sampled_at=NOW - timedelta(seconds=91))
    repository = Repository(
        configured_policy=policy(min_hosts=1, max_hosts=3, scale_up_sustain_seconds=0),
        configured_runtime=runtime(pressure_since=NOW),
        members=[member("a")],
    )
    pool = HostPool(
        hosts=[stale],
        runnable=1,
        unmatched=1,
        templates=["host-a"],
    )

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []

    repository = Repository(
        configured_policy=policy(min_hosts=2, max_hosts=3, scale_up_sustain_seconds=0),
        configured_runtime=runtime(pressure_since=NOW),
        members=[member("a")],
    )
    pool = HostPool(hosts=[stale], runnable=1, unmatched=1, templates=[])

    await autoscaler(repository, pool).reconcile()

    assert len(repository.scale_ups) == 1
    assert repository.scale_ups[0]["decision"] == {"action": "scale_up_minimum"}


@pytest.mark.parametrize("operation_state", ["queued", "running"])
@pytest.mark.asyncio
async def test_an_acquire_in_flight_prevents_a_duplicate(operation_state: str) -> None:
    repository = Repository(
        configured_policy=policy(min_hosts=2),
        configured_runtime=runtime(),
        members=[
            member(
                "a",
                state="provisioning",
                operation_state=operation_state,
            )
        ],
    )
    pool = HostPool()

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []
    assert repository.state["runtime"]["last_decision"]["action"] == "acquire_in_progress"


@pytest.mark.parametrize("operation_state", ["blocked", "unknown"])
@pytest.mark.asyncio
async def test_failed_acquisition_opens_the_circuit(operation_state: str) -> None:
    repository = Repository(
        configured_policy=policy(min_hosts=2),
        configured_runtime=runtime(),
        members=[
            member(
                "a",
                state="blocked",
                operation_state=operation_state,
            )
        ],
    )
    pool = HostPool()

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []
    assert repository.state["runtime"]["blocker_code"] == f"acquire_{operation_state}"


@pytest.mark.parametrize("operation_state", ["unknown", "failed"])
@pytest.mark.asyncio
async def test_failed_retirement_opens_the_circuit(operation_state: str) -> None:
    repository = Repository(
        configured_policy=policy(min_hosts=1),
        configured_runtime=runtime(),
        members=[
            member(
                "a",
                state="blocked",
                operation_kind="retire",
                operation_state=operation_state,
                acquire_state="succeeded",
            )
        ],
    )
    pool = HostPool()

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []
    assert repository.scale_downs == []
    assert repository.state["runtime"]["blocker_code"] == f"retire_{operation_state}"


@pytest.mark.parametrize("operation_state", ["blocked", "unknown", "retry_wait"])
@pytest.mark.parametrize(("maximum", "added"), [(2, 1), (1, 0)])
@pytest.mark.asyncio
async def test_an_unconfirmed_release_holds_only_its_place_in_the_maximum(
    operation_state: str, maximum: int, added: int
) -> None:
    leaving = member(
        "a",
        state="retiring",
        operation_kind="retire",
        operation_state=operation_state,
        acquire_state="succeeded",
    )
    repository = Repository(
        configured_policy=policy(min_hosts=1, max_hosts=maximum),
        configured_runtime=runtime(),
        members=[{**leaving, "leaving": True}],
    )

    await autoscaler(repository, HostPool()).reconcile()

    assert len(repository.scale_ups) == added
    assert repository.state["runtime"]["blocker_code"] is None
    if not added:
        decision = repository.state["runtime"]["last_decision"]
        assert decision["code"] == "at_maximum"
        assert "whose release its provider has not confirmed" in decision["message"]


@pytest.mark.asyncio
async def test_newer_inspection_cannot_hide_a_failed_acquisition() -> None:
    repository = Repository(
        configured_policy=policy(min_hosts=2),
        configured_runtime=runtime(),
        members=[
            member(
                "a",
                state="blocked",
                operation_kind="inspect",
                operation_state="succeeded",
                acquire_state="unknown",
            )
        ],
    )
    pool = HostPool()

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []
    assert repository.state["runtime"]["blocker_code"] == "acquire_unknown"


@pytest.mark.asyncio
async def test_released_history_does_not_hold_the_acquire_circuit_open() -> None:
    repository = Repository(
        configured_policy=policy(min_hosts=1),
        configured_runtime=runtime(),
        members=[
            member(
                "failed",
                state="released",
                operation_state="succeeded",
                acquire_state="failed",
            ),
            member("acquiring", state="released", operation_state="pending"),
            member(
                "retiring",
                state="released",
                operation_kind="retire",
                operation_state="pending",
                acquire_state="succeeded",
            ),
        ],
    )
    pool = HostPool()

    await autoscaler(repository, pool).reconcile()

    assert len(repository.scale_ups) == 1
    assert repository.scale_ups[0]["decision"] == {"action": "scale_up_minimum"}


@pytest.mark.asyncio
async def test_unmatched_jobs_take_precedence_over_global_free_slots() -> None:
    repository = Repository(
        configured_policy=policy(scale_up_sustain_seconds=120),
        configured_runtime=runtime(pressure_since=NOW - timedelta(seconds=121)),
        members=[member("a")],
    )
    pool = HostPool(hosts=[host("a")], runnable=1, free=20, unmatched=1)

    await autoscaler(repository, pool).reconcile()

    assert repository.state["runtime"]["queue_pressure"] == 1
    assert len(repository.scale_ups) == 1
    assert repository.scale_ups[0]["decision"] == {"action": "scale_up_pressure"}


@pytest.mark.asyncio
async def test_fresh_capacity_sets_and_reports_the_v1_limit() -> None:
    repository = Repository(
        configured_policy=policy(),
        configured_runtime=runtime(),
        members=[member("a")],
        slot_results={
            "a": {
                "outcome": "awaiting_host_apply",
                "blocker_code": None,
                "slots_desired": 6,
                "slots_total": 2,
            }
        },
    )
    pool = HostPool(hosts=[host("a", slots_total=2, slots_desired=None)])

    await autoscaler(repository, pool).reconcile()

    assert pool.slot_writes == []
    assert repository.slot_target_writes == [
        {
            "expected_revision": 4,
            "expected_generation": 0,
            "allocation_id": "a",
            "host": "host-a",
            "target_slots": 6,
            "capacity_sampled_at": NOW,
            "capacity_snapshot": {"cpu_logical_count": 16, "memory_total_bytes": 64 * GIB},
        }
    ]
    assert repository.state["runtime"]["slot_status"] == [
        {
            "allocation_id": "a",
            "host": "host-a",
            "desired_slots": 6,
            "applied_slots": 2,
            "blocker_code": "awaiting_host_apply",
            "readiness": "settling",
            "silent_since": None,
            "unready_since": NOW.isoformat(),
        }
    ]


@pytest.mark.parametrize(
    ("configured_host", "expected_blocker"),
    [
        (None, "host_not_ready"),
        # Stale capacity never increases slots above the applied limit.
        (
            host("a", slots_total=2, slots_desired=2, sampled_at=NOW - timedelta(seconds=91)),
            "capacity_stale",
        ),
        (host("a", sampled_at=None), "capacity_missing"),
        (host("a", launch_error="sandbox launch failed"), "host_launch_error"),
        (host("a", heartbeat_at=NOW - timedelta(seconds=91)), "host_heartbeat_stale"),
    ],
)
@pytest.mark.asyncio
async def test_unverified_capacity_keeps_the_slot_hold(
    configured_host: dict[str, Any] | None,
    expected_blocker: str,
) -> None:
    repository = Repository(
        configured_policy=policy(),
        configured_runtime=runtime(),
        members=[member("a")],
    )
    pool = HostPool(hosts=[] if configured_host is None else [configured_host])

    await autoscaler(repository, pool).reconcile()

    assert pool.slot_writes == []
    assert len(repository.slot_target_writes) == 1
    assert repository.slot_target_writes[0]["target_slots"] is None
    assert repository.state["runtime"]["slot_status"][0]["blocker_code"] == expected_blocker


@pytest.mark.asyncio
async def test_confirmed_slot_limit_clears_only_the_autoscaling_hold() -> None:
    repository = Repository(
        configured_policy=policy(),
        configured_runtime=runtime(),
        members=[member("a")],
    )
    pool = HostPool(hosts=[host("a", slots_total=6, slots_desired=6)])

    await autoscaler(repository, pool).reconcile()

    assert pool.slot_writes == []
    assert len(repository.slot_target_writes) == 1
    assert repository.slot_target_writes[0]["target_slots"] == 6
    assert repository.state["runtime"]["slot_status"][0]["blocker_code"] is None


@pytest.mark.asyncio
async def test_slot_fence_refusal_is_reported_as_a_host_blocker() -> None:
    repository = Repository(
        configured_policy=policy(),
        configured_runtime=runtime(),
        members=[member("a")],
        slot_results={
            "a": {
                "outcome": "refused",
                "blocker_code": "autoscaling_placement_pinned",
                "slots_desired": 6,
                "slots_total": 6,
            }
        },
    )
    pool = HostPool(hosts=[host("a")])

    await autoscaler(repository, pool).reconcile()

    assert repository.slot_target_writes[0]["expected_revision"] == 4
    assert repository.slot_target_writes[0]["expected_generation"] == 0
    assert repository.state["runtime"]["slot_status"][0]["blocker_code"] == (
        "autoscaling_placement_pinned"
    )
    assert repository.scale_ups == []


@pytest.mark.asyncio
async def test_scale_down_uses_only_an_idle_unretained_owned_member() -> None:
    old = member("old", created_at=NOW - timedelta(days=2))
    newest = member("new", created_at=NOW - timedelta(days=1))
    repository = Repository(
        configured_policy=policy(
            min_hosts=1,
            scale_down_enabled=True,
            scale_down_idle_seconds=600,
        ),
        configured_runtime=runtime(idle_since=NOW - timedelta(seconds=601)),
        members=[old, newest],
    )
    pool = HostPool(hosts=[host("old"), host("new")])

    await autoscaler(repository, pool).reconcile()

    assert len(repository.scale_downs) == 1
    assert repository.scale_downs[0]["allocation_id"] == "new"
    assert repository.scale_downs[0]["decision"] == {
        "action": "scale_down_idle",
        "allocation_id": "new",
    }


@pytest.mark.asyncio
async def test_scale_down_skips_a_deployment_fenced_host() -> None:
    old = member("old", created_at=NOW - timedelta(days=2))
    newest = member("new", created_at=NOW - timedelta(days=1))
    repository = Repository(
        configured_policy=policy(
            min_hosts=1,
            scale_down_enabled=True,
            scale_down_idle_seconds=600,
        ),
        configured_runtime=runtime(idle_since=NOW - timedelta(seconds=601)),
        members=[old, newest],
    )
    pool = HostPool(hosts=[host("old"), host("new", drain_fence_active=True)])

    await autoscaler(repository, pool).reconcile()

    assert len(repository.scale_downs) == 1
    assert repository.scale_downs[0]["allocation_id"] == "old"


@pytest.mark.asyncio
async def test_busy_or_retained_capacity_resets_the_idle_window() -> None:
    repository = Repository(
        configured_policy=policy(
            min_hosts=1,
            scale_down_enabled=True,
            scale_down_idle_seconds=600,
        ),
        configured_runtime=runtime(idle_since=NOW - timedelta(hours=1)),
        members=[member("a"), member("b")],
    )
    pool = HostPool(hosts=[host("a"), host("b", retained_groups=1)])

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_downs == []
    assert repository.state["runtime"]["idle_since"] is None


@pytest.mark.asyncio
async def test_a_turn_in_claim_backoff_blocks_scale_down() -> None:
    """No member is retired under a turn that is waiting out a claim backoff."""
    old = member("old", created_at=NOW - timedelta(days=2))
    newest = member("new", created_at=NOW - timedelta(days=1))
    repository = Repository(
        configured_policy=policy(
            min_hosts=1,
            scale_down_enabled=True,
            scale_down_idle_seconds=600,
        ),
        configured_runtime=runtime(idle_since=NOW - timedelta(seconds=601)),
        members=[old, newest],
    )
    pool = HostPool(hosts=[host("old"), host("new")], backoff=1)

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_downs == []
    assert repository.state["runtime"]["idle_since"] is None
    assert repository.state["runtime"]["queue_pressure"] == 0


@pytest.mark.asyncio
async def test_pinned_placement_blocks_actions_and_slot_mutation() -> None:
    repository = Repository(
        configured_policy=policy(min_hosts=2),
        configured_runtime=runtime(),
        members=[member("a")],
    )
    pool = HostPool(
        hosts=[host("a", slots_total=2, slots_desired=None)],
        active_host="host-a",
    )

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []
    assert pool.slot_writes == []
    assert repository.slot_target_writes == []
    assert repository.state["runtime"]["blocker_code"] == "placement_pinned"


@pytest.mark.asyncio
async def test_disabled_policy_sizes_its_servers() -> None:
    """A server still held for its slot limit would otherwise take no turn until the pool is on."""
    repository = Repository(
        configured_policy=policy(enabled=False),
        configured_runtime=runtime(),
        members=[member("a")],
    )
    pool = HostPool(hosts=[host("a", slots_total=2, slots_desired=None)])

    await autoscaler(repository, pool).reconcile()

    assert pool.slot_writes == []
    assert [write["target_slots"] for write in repository.slot_target_writes] == [6]
    assert repository.state["runtime"]["last_decision"] == {"action": "disabled"}


LONG_AGO = NOW - timedelta(hours=1)


@pytest.mark.parametrize(
    ("limits", "clocks", "leaving", "turns", "wanted"),
    [
        pytest.param({"min_hosts": 3}, {}, False, 0, "scale_ups", id="below-minimum"),
        pytest.param({"min_hosts": 2}, {}, True, 0, "scale_ups", id="replace-moving-out"),
        pytest.param({}, {"pressure_since": LONG_AGO}, False, 5, "scale_ups", id="turns-wait"),
        pytest.param(
            {"scale_down_enabled": True},
            {"idle_since": LONG_AGO},
            False,
            0,
            "scale_downs",
            id="idle",
        ),
    ],
)
@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.asyncio
async def test_only_a_pool_that_is_on_adds_replaces_or_releases_a_server(
    limits, clocks, leaving, turns, wanted, enabled
) -> None:
    repository = Repository(
        configured_policy=policy(enabled=enabled, max_hosts=5, **limits),
        configured_runtime=runtime(**clocks),
        members=[{**member("a"), "moving_out": leaving}, member("b")],
    )
    pool = HostPool(hosts=[host("a"), host("b")], runnable=turns, unmatched=turns)

    await autoscaler(repository, pool).reconcile()

    queued = {"scale_ups": len(repository.scale_ups), "scale_downs": len(repository.scale_downs)}
    assert queued == {"scale_ups": 0, "scale_downs": 0} | ({wanted: 1} if enabled else {})
    assert len(repository.slot_target_writes) == 2


@pytest.mark.asyncio
async def test_a_member_moving_out_is_replaced_while_it_still_serves() -> None:
    """Its groups need somewhere to go before its lease ends, not after."""
    leaving = {**member("a"), "moving_out": True}
    repository = Repository(
        configured_policy=policy(min_hosts=1, max_hosts=2),
        configured_runtime=runtime(),
        members=[leaving],
    )

    await autoscaler(repository, HostPool(hosts=[host("a")])).reconcile()

    assert len(repository.scale_ups) == 1
    assert repository.scale_ups[0]["decision"] == {"action": "scale_up_minimum"}


@pytest.mark.asyncio
async def test_a_replacement_at_the_maximum_waits_for_the_member_to_leave() -> None:
    """Without room under the maximum it would be refused on every pass."""
    leaving = {**member("a"), "moving_out": True}
    repository = Repository(
        configured_policy=policy(min_hosts=1, max_hosts=1),
        configured_runtime=runtime(),
        members=[leaving],
    )

    await autoscaler(repository, HostPool(hosts=[host("a")])).reconcile()

    assert repository.scale_ups == []
    assert repository.state["runtime"]["blocker_code"] is None


def silent_host(allocation_id: str, *, minutes: float = 60) -> dict[str, Any]:
    """A Host whose heartbeats stopped, on a machine that is still leased."""
    stopped = NOW - timedelta(minutes=minutes)
    return {
        **host(allocation_id, sampled_at=stopped, heartbeat_at=stopped),
        "status": "offline",
    }


def unready(
    allocation_id: str, *, silent_minutes: float | None = None, minutes: float | None = None
) -> dict[str, Any]:
    """What the previous pass stored about a member that was not ready."""

    def ago(value: float | None) -> str | None:
        return None if value is None else (NOW - timedelta(minutes=value)).isoformat()

    return {
        "allocation_id": allocation_id,
        "silent_since": ago(silent_minutes),
        "unready_since": ago(silent_minutes if minutes is None else minutes),
    }


def slot(repository: Repository, allocation_id: str) -> dict[str, Any]:
    statuses = repository.state["runtime"]["slot_status"]
    return next(item for item in statuses if item["allocation_id"] == allocation_id)


@pytest.mark.asyncio
async def test_a_dead_member_does_not_stop_the_pool_growing_under_load() -> None:
    """One member is healthy and full; the Host of the other stopped reporting an hour ago."""
    repository = Repository(
        configured_policy=policy(min_hosts=1, max_hosts=4, scale_up_sustain_seconds=60),
        configured_runtime=runtime(
            pressure_since=NOW - timedelta(hours=1),
            slot_status=[unready("b", silent_minutes=60)],
        ),
        members=[member("a"), member("b")],
    )
    pool = HostPool(
        hosts=[host("a", slots_used=6), silent_host("b")],
        runnable=20,
        unmatched=20,
        templates=["host-a"],
    )

    await autoscaler(repository, pool).reconcile()

    assert [queued["decision"]["action"] for queued in repository.scale_ups] == [
        "scale_up_pressure"
    ]
    assert slot(repository, "b")["readiness"] == "silent"


@pytest.mark.parametrize(
    ("minimum", "waiting", "action"),
    [(1, 0, "scale_up_minimum"), (0, 3, "scale_up_pressure")],
)
@pytest.mark.asyncio
async def test_a_pool_whose_only_member_died_is_given_a_new_server(
    minimum: int, waiting: int, action: str
) -> None:
    """The Host dies at the first pass; every later pass is 30 seconds apart."""
    repository = Repository(
        configured_policy=policy(min_hosts=minimum, max_hosts=2, scale_up_sustain_seconds=60),
        configured_runtime=runtime(),
        members=[member("a")],
    )
    pool = HostPool(
        hosts=[silent_host("a", minutes=2)], runnable=waiting, unmatched=waiting, templates=[]
    )
    controller = autoscaler(repository, pool)

    grown_after = None
    for step in range(120):
        repository.now = pool.now = NOW + timedelta(seconds=30 * step)
        await controller.reconcile()
        if repository.scale_ups:
            grown_after = timedelta(seconds=30 * step)
            break

    assert grown_after == timedelta(minutes=15)
    assert repository.scale_ups[0]["decision"] == {
        "action": action,
        "message": "A server has not reported for 15 minutes and no longer counts.",
    }


@pytest.mark.parametrize("minimum", [0, 1, 2])
@pytest.mark.asyncio
async def test_a_restarting_host_adds_no_server(minimum: int) -> None:
    """A server costs money, and this Host is back before a new one would have booted."""
    repository = Repository(
        configured_policy=policy(min_hosts=minimum, max_hosts=4, scale_up_sustain_seconds=60),
        configured_runtime=runtime(pressure_since=NOW - timedelta(hours=1)),
        members=[member("a"), member("b")],
    )
    pool = HostPool(
        hosts=[host("a", slots_used=6), silent_host("b", minutes=2)],
        runnable=5,
        unmatched=5,
        templates=["host-a"],
    )
    controller = autoscaler(repository, pool)

    for step in range(29):
        repository.now = pool.now = NOW + timedelta(seconds=30 * step)
        pool.hosts[0] = host("a", slots_used=6, sampled_at=pool.now, heartbeat_at=pool.now)
        await controller.reconcile()

    assert repository.scale_ups == []
    decision = repository.state["runtime"]["last_decision"]
    assert (decision["action"], decision["code"]) == ("hold", "server_settling")
    assert slot(repository, "b")["readiness"] == "settling"


async def run_for(repository: Repository, pool: HostPool, *, minutes: float) -> None:
    """Run a pass every 30 seconds while the reporting Hosts go on reporting."""
    controller = autoscaler(repository, pool)
    for _ in range(int(minutes * 2)):
        repository.now = pool.now = pool.now + timedelta(seconds=30)
        for item in pool.hosts:
            if item["status"] == "online":
                item["last_heartbeat_at"] = pool.now
                if item["capacity_sampled_at"] is not None:
                    item["capacity_sampled_at"] = pool.now
        await controller.reconcile()


@pytest.mark.asyncio
async def test_a_new_server_is_given_time_once_its_acquisition_has_ended() -> None:
    """Booting and installing it took 40 minutes, which are no time it was given to report."""
    repository = Repository(
        configured_policy=policy(max_hosts=4, scale_up_sustain_seconds=60),
        configured_runtime=runtime(pressure_since=NOW - timedelta(hours=1)),
        members=[member("a"), member("b", operation_state="running")],
    )
    pool = HostPool(hosts=[host("a", slots_used=6)], runnable=5, unmatched=5, templates=["host-a"])
    await run_for(repository, pool, minutes=40)
    assert slot(repository, "b")["readiness"] == "settling"

    # Its Host reports, but not its capacity yet.
    repository.state["members"][1] = member("b")
    pool.hosts.append(host("b", sampled_at=None))
    await run_for(repository, pool, minutes=14)

    assert repository.scale_ups == []
    assert repository.state["runtime"]["last_decision"]["code"] == "server_settling"
    await run_for(repository, pool, minutes=2)
    assert repository.scale_ups


@pytest.mark.parametrize("minimum", [0, 2])
@pytest.mark.asyncio
async def test_a_release_update_adds_no_server_however_long_it_takes(minimum: int) -> None:
    """The update archives every sandbox while the Host is stopped, which has no time limit."""
    repository = Repository(
        configured_policy=policy(min_hosts=minimum, max_hosts=4, scale_up_sustain_seconds=60),
        configured_runtime=runtime(pressure_since=NOW - timedelta(hours=1)),
        members=[member("a"), member("b", updating=True)],
    )
    pool = HostPool(
        hosts=[host("a", slots_used=6), silent_host("b", minutes=2)],
        runnable=5,
        unmatched=5,
        templates=["host-a"],
    )
    await run_for(repository, pool, minutes=60)

    # The Host takes a moment to report after the update, and then never does.
    repository.state["members"][1]["updating"] = False
    await run_for(repository, pool, minutes=14)
    assert repository.scale_ups == []
    assert slot(repository, "b")["readiness"] == "settling"

    await run_for(repository, pool, minutes=2)
    assert repository.scale_ups
    assert slot(repository, "b")["readiness"] == "silent"


@pytest.mark.asyncio
async def test_updates_tried_again_on_a_dead_host_do_not_keep_it_counted() -> None:
    """Each new release tries to update every Host, and tries a silent one again and again."""
    repository = Repository(
        configured_policy=policy(min_hosts=1, max_hosts=2),
        configured_runtime=runtime(),
        members=[member("a")],
    )
    pool = HostPool(hosts=[silent_host("a", minutes=2)], templates=[])

    for _ in range(3):
        repository.state["members"][0]["updating"] = True
        await run_for(repository, pool, minutes=2)
        repository.state["members"][0]["updating"] = False
        await run_for(repository, pool, minutes=8)

    assert repository.scale_ups[0]["decision"]["action"] == "scale_up_minimum"


@pytest.mark.asyncio
async def test_time_the_control_plane_was_away_is_not_silence_of_a_host() -> None:
    """No Host could report while the control plane was down, and the first pass comes first."""
    repository = Repository(
        configured_policy=policy(min_hosts=1, max_hosts=2, scale_up_sustain_seconds=60),
        configured_runtime=runtime(
            observed_at=NOW - timedelta(hours=1),
            pressure_since=NOW - timedelta(hours=1),
            slot_status=[unready("a", silent_minutes=61)],
        ),
        members=[member("a")],
    )
    pool = HostPool(hosts=[silent_host("a")], runnable=5, unmatched=5, templates=[])

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []
    assert slot(repository, "a")["silent_since"] == NOW.isoformat()


@pytest.mark.asyncio
async def test_a_member_that_just_became_ready_is_counted_before_another_is_added() -> None:
    """The pass that opens its claims read the queue before they were open."""
    repository = Repository(
        configured_policy=policy(min_hosts=1, max_hosts=4, scale_up_sustain_seconds=60),
        configured_runtime=runtime(
            pressure_since=NOW - timedelta(hours=1), slot_status=[unready("b", minutes=1)]
        ),
        members=[member("a"), member("b")],
    )
    pool = HostPool(
        hosts=[host("a", slots_used=6), host("b")], runnable=5, unmatched=5, templates=["host-a"]
    )
    controller = autoscaler(repository, pool)

    await controller.reconcile()

    assert repository.scale_ups == []
    assert slot(repository, "b")["readiness"] == "settling"

    # Its slots were not enough: the turns still wait at the next pass.
    pool.templates = ["host-a", "host-b"]
    await controller.reconcile()

    assert len(repository.scale_ups) == 1
    assert slot(repository, "b")["readiness"] == "ready"


@pytest.mark.asyncio
async def test_a_member_without_a_slot_limit_delays_growth_only_for_a_while() -> None:
    """Its Host reports, but its sandboxes do not start: it still counts toward the minimum."""
    repository = Repository(
        configured_policy=policy(min_hosts=2, max_hosts=4, scale_up_sustain_seconds=60),
        configured_runtime=runtime(
            pressure_since=NOW - timedelta(hours=1), slot_status=[unready("b", minutes=20)]
        ),
        members=[member("a"), member("b")],
    )
    pool = HostPool(
        hosts=[host("a", slots_used=6), host("b", launch_error="sandbox launch failed")],
        runnable=5,
        unmatched=5,
        templates=["host-a"],
    )

    await autoscaler(repository, pool).reconcile()

    assert [queued["decision"] for queued in repository.scale_ups] == [
        {"action": "scale_up_pressure"}
    ]
    assert slot(repository, "b")["readiness"] == "unsized"


@pytest.mark.parametrize(
    ("changes", "hosts", "templates", "code"),
    [
        ({"max_hosts": 1}, [host("a", slots_used=6)], None, "at_maximum"),
        ({"min_hosts": 1, "max_hosts": 1}, [silent_host("a")], [], "at_maximum"),
        ({}, [host("a", launch_error="sandbox launch failed")], [], "slots_unconfirmed"),
        ({}, [host("a", slots_used=6)], [], "no_server_admits"),
        ({"scale_up_sustain_seconds": 7200}, [host("a", slots_used=6)], None, "not_sustained"),
    ],
)
@pytest.mark.asyncio
async def test_a_pool_that_does_not_grow_for_waiting_turns_says_why(
    changes: dict[str, Any],
    hosts: list[dict[str, Any]],
    templates: list[str] | None,
    code: str,
) -> None:
    silent = hosts[0]["status"] == "offline"
    earlier = unready("a", silent_minutes=60 if silent else None, minutes=60)
    if code not in {"slots_unconfirmed"} and not silent:
        earlier = unready("a")
    repository = Repository(
        configured_policy=policy(**changes),
        configured_runtime=runtime(pressure_since=NOW - timedelta(hours=1), slot_status=[earlier]),
        members=[member("a")],
    )
    pool = HostPool(hosts=hosts, runnable=5, unmatched=5, templates=templates)

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []
    decision = repository.state["runtime"]["last_decision"]
    assert (decision["action"], decision["code"]) == ("hold", code)
    assert decision["message"]


@pytest.mark.asyncio
async def test_a_pool_that_cools_down_says_so() -> None:
    repository = Repository(
        configured_policy=policy(),
        configured_runtime=runtime(
            pressure_since=NOW - timedelta(hours=1), cooldown_until=NOW + timedelta(minutes=1)
        ),
        members=[member("a")],
    )
    pool = HostPool(hosts=[host("a", slots_used=6)], runnable=5, unmatched=5)

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == []
    assert repository.state["runtime"]["last_decision"]["code"] == "cooldown"


@pytest.mark.parametrize(("minimum", "released"), [(1, ["newer"]), (2, [])])
@pytest.mark.asyncio
async def test_scale_down_leaves_a_host_that_does_not_report_and_does_not_count_it(
    minimum: int, released: list[str]
) -> None:
    """Its release would wait for answers from the Host, and hold the pool meanwhile."""
    repository = Repository(
        configured_policy=policy(min_hosts=minimum, max_hosts=4, scale_down_enabled=True),
        configured_runtime=runtime(idle_since=NOW - timedelta(hours=1)),
        members=[
            member("old", created_at=NOW - timedelta(days=3)),
            member("newer", created_at=NOW - timedelta(days=2)),
            member("quiet", created_at=NOW - timedelta(days=1)),
        ],
    )
    pool = HostPool(hosts=[host("old"), host("newer"), silent_host("quiet", minutes=2)])

    await autoscaler(repository, pool).reconcile()

    assert [queued["allocation_id"] for queued in repository.scale_downs] == released


@pytest.mark.asyncio
async def test_what_a_dead_host_still_holds_does_not_keep_idle_servers_leased() -> None:
    repository = Repository(
        configured_policy=policy(min_hosts=1, max_hosts=4, scale_down_enabled=True),
        configured_runtime=runtime(
            idle_since=NOW - timedelta(hours=1), slot_status=[unready("dead", silent_minutes=60)]
        ),
        members=[
            member("dead", created_at=NOW - timedelta(days=3)),
            member("old", created_at=NOW - timedelta(days=2)),
            member("new", created_at=NOW - timedelta(days=1)),
        ],
    )
    pool = HostPool(hosts=[{**silent_host("dead"), "retained_groups": 4}, host("old"), host("new")])

    await autoscaler(repository, pool).reconcile()

    assert [queued["allocation_id"] for queued in repository.scale_downs] == ["new"]


@pytest.mark.parametrize(("fenced", "released"), [(False, ["broken"]), (True, [])])
@pytest.mark.asyncio
async def test_scale_down_keeps_the_servers_that_take_chats(
    fenced: bool, released: list[str]
) -> None:
    """The older server reports but starts no sandbox; the newer one was added for that."""
    repository = Repository(
        configured_policy=policy(min_hosts=1, max_hosts=4, scale_down_enabled=True),
        configured_runtime=runtime(
            idle_since=NOW - timedelta(hours=1), slot_status=[unready("broken", minutes=60)]
        ),
        members=[
            member("broken", created_at=NOW - timedelta(days=2)),
            member("healthy", created_at=NOW - timedelta(days=1)),
        ],
    )
    pool = HostPool(
        hosts=[
            host("broken", launch_error="sandbox launch failed", drain_fence_active=fenced),
            host("healthy"),
        ]
    )

    await autoscaler(repository, pool).reconcile()

    assert [queued["allocation_id"] for queued in repository.scale_downs] == released


@pytest.mark.parametrize(("fenced", "released"), [(False, ["broken"]), (True, [])])
@pytest.mark.parametrize("cause", ["awaiting_host_apply", "just_recovered"])
@pytest.mark.asyncio
async def test_scale_down_keeps_a_server_that_may_soon_take_chats(
    cause: str, fenced: bool, released: list[str]
) -> None:
    """The newer server is healthy; only its slot limit is not confirmed at this pass."""
    waiting = {
        "outcome": "awaiting_host_apply",
        "blocker_code": None,
        "slots_desired": 6,
        "slots_total": 4,
    }
    repository = Repository(
        configured_policy=policy(min_hosts=1, max_hosts=4, scale_down_enabled=True),
        configured_runtime=runtime(
            idle_since=NOW - timedelta(hours=1),
            slot_status=[unready("broken", minutes=60), unready("healthy", minutes=1)],
        ),
        members=[
            member("broken", created_at=NOW - timedelta(days=2)),
            member("healthy", created_at=NOW - timedelta(days=1)),
        ],
        slot_results={"healthy": waiting} if cause == "awaiting_host_apply" else None,
    )
    pool = HostPool(
        hosts=[
            host("broken", launch_error="sandbox launch failed", drain_fence_active=fenced),
            host("healthy"),
        ]
    )

    await autoscaler(repository, pool).reconcile()

    assert slot(repository, "healthy")["readiness"] == "settling"
    assert [queued["allocation_id"] for queued in repository.scale_downs] == released


@pytest.mark.parametrize(
    ("minimum", "retained", "released"),
    [
        # The low one goes first: it takes no new chat.
        (1, 0, ["low"]),
        # It does not stand in for the one that does.
        (2, 0, []),
        # Its own chats keep it, and the pool is not idle then.
        (1, 1, []),
    ],
)
@pytest.mark.asyncio
async def test_a_server_short_of_storage_is_sized_and_goes_first_when_idle(
    minimum: int, retained: int, released: list[str]
) -> None:
    repository = Repository(
        configured_policy=policy(min_hosts=minimum, max_hosts=4, scale_down_enabled=True),
        configured_runtime=runtime(idle_since=NOW - timedelta(hours=1)),
        members=[
            member("low", created_at=NOW - timedelta(days=2)),
            member("roomy", created_at=NOW - timedelta(days=1)),
            member("full", created_at=NOW - timedelta(days=3)),
        ][: 3 if minimum == 2 else 2],
    )
    hosts = [
        host("low", new_sandbox_error="low storage", retained_groups=retained),
        host("roomy"),
    ]
    if minimum == 2:
        hosts.append(host("full", new_sandbox_error="low storage", slots_used=0))

    await autoscaler(repository, HostPool(hosts=hosts)).reconcile()

    assert slot(repository, "low")["readiness"] == "ready"
    assert slot(repository, "low")["blocker_code"] is None
    assert [queued["allocation_id"] for queued in repository.scale_downs] == released


@pytest.mark.parametrize("maximum", [1, 4])
@pytest.mark.parametrize("used_beside_it", [False, True])
@pytest.mark.asyncio
async def test_the_pool_adds_nothing_beside_an_unused_server_short_of_storage(
    maximum: int, used_beside_it: bool
) -> None:
    """It came without room for a chat, so another one would be no better."""
    repository = Repository(
        configured_policy=policy(max_hosts=maximum, scale_down_enabled=True),
        configured_runtime=runtime(pressure_since=NOW - timedelta(hours=1)),
        members=[member("a")],
    )
    pool = HostPool(hosts=[host("a", new_sandbox_error="low storage")], runnable=1, unmatched=1)
    if used_beside_it:
        repository.state["members"].append(member("b"))
        pool.hosts.append(host("b", new_sandbox_error="low storage", held_sandboxes=True))

    await autoscaler(repository, pool).reconcile()

    decision = repository.state["runtime"]["last_decision"]
    assert (decision["action"], decision["code"]) == ("hold", "server_short_of_storage")
    assert "host-a" in decision["message"] and "reserve" in decision["message"]
    assert repository.scale_ups == repository.scale_downs == []

    # It has room again, and its slots are taken.
    pool.hosts[0].update(slots_used=6, new_sandbox_error=None)
    await autoscaler(repository, pool).reconcile()
    assert len(repository.scale_ups) == (1 if maximum > 1 else 0)


class PoolSimulation:
    """Passes five minutes apart. New servers are ``short`` of storage from the start, or serve
    the chats that wait; a server that is released is gone at the next pass."""

    def __init__(self, repository: Repository, pool: HostPool, *, short: bool) -> None:
        self.repository, self.pool, self.short = repository, pool, short
        self.done = {"up": 0, "down": 0}

    async def hours(self, count: int) -> tuple[int, int]:
        repository, pool = self.repository, self.pool
        for _ in range(count * 12):
            pool.now = repository.now = pool.now + timedelta(minutes=5)
            for item in pool.hosts:
                item.update(last_heartbeat_at=pool.now, capacity_sampled_at=pool.now)
            pool.templates = [str(item["host"]) for item in pool.hosts]
            await autoscaler(repository, pool).reconcile()
            for _new in repository.scale_ups[self.done["up"] :]:
                name = f"new-{self.done['up']}"
                self.done["up"] += 1
                repository.state["members"].append(member(name, created_at=pool.now))
                if self.short:
                    pool.hosts.append(host(name, new_sandbox_error="low storage"))
                else:
                    pool.hosts.append(host(name, slots_used=1, retained_groups=1))
                    pool.runnable = pool.unmatched = 0
            for gone in repository.scale_downs[self.done["down"] :]:
                self.done["down"] += 1
                repository.state["members"] = [
                    item
                    for item in repository.state["members"]
                    if item["allocation_id"] != gone["allocation_id"]
                ]
                pool.hosts = [
                    item for item in pool.hosts if item["allocation_id"] != gone["allocation_id"]
                ]
        return self.done["up"], self.done["down"]


@pytest.mark.parametrize("used_beside_it", [False, True])
@pytest.mark.asyncio
async def test_a_pool_whose_new_servers_lack_storage_does_not_rent_one_after_another(
    used_beside_it: bool,
) -> None:
    """Hours of passes with one chat waiting: one server is added, and none released for it."""
    old = host("old", new_sandbox_error="low storage", held_sandboxes=True)
    repository = Repository(
        configured_policy=policy(max_hosts=4, scale_down_enabled=True),
        configured_runtime=runtime(),
        members=[member("old", created_at=NOW)] if used_beside_it else [],
    )
    pool = HostPool(hosts=[old] if used_beside_it else [], runnable=1, unmatched=1)
    simulation = PoolSimulation(repository, pool, short=True)

    assert await simulation.hours(6) == (1, 0)
    # Nothing waits any more: every server is released, and none added.
    pool.runnable = pool.unmatched = 0
    assert await simulation.hours(6) == (1, 2 if used_beside_it else 1)


@pytest.mark.parametrize("short", [False, True])
@pytest.mark.parametrize("maximum", [2, 3])
@pytest.mark.asyncio
async def test_a_used_server_that_filled_up_does_not_stop_the_pool(
    maximum: int, short: bool
) -> None:
    """Its last chat is gone and turns wait for the other one, whose slots are taken.

    Below the maximum the pool grows. At the maximum it first releases the server that takes
    no chat, once, whether or not the next one is any better.
    """
    repository = Repository(
        configured_policy=policy(max_hosts=maximum, scale_down_enabled=True),
        configured_runtime=runtime(),
        members=[member("busy", created_at=NOW), member("filled", created_at=NOW)],
    )
    pool = HostPool(
        hosts=[
            host("busy", slots_used=6, retained_groups=6, held_sandboxes=True),
            host("filled", new_sandbox_error="low storage", held_sandboxes=True),
        ],
        runnable=1,
        unmatched=1,
    )

    assert await PoolSimulation(repository, pool, short=short).hours(8) == (1, 3 - maximum)

    released = [(item["allocation_id"], item["decision"]) for item in repository.scale_downs]
    expected = {"action": "release_short_of_storage", "allocation_id": "filled"}
    assert released == [("filled", expected)][: 3 - maximum]


@pytest.mark.parametrize(
    ("changes", "cooldown"),
    [
        ({"scale_down_enabled": False}, None),
        # The other server alone would be below the minimum.
        ({"scale_down_enabled": True, "min_hosts": 2}, None),
        ({"scale_down_enabled": True, "scale_up_sustain_seconds": 7200}, None),
        ({"scale_down_enabled": True}, NOW + timedelta(minutes=1)),
    ],
)
@pytest.mark.asyncio
async def test_a_pool_at_its_maximum_names_the_server_it_does_not_release(
    changes: dict[str, Any], cooldown: datetime | None
) -> None:
    repository = Repository(
        configured_policy=policy(max_hosts=2, **changes),
        configured_runtime=runtime(
            pressure_since=NOW - timedelta(hours=1), cooldown_until=cooldown
        ),
        members=[member("busy"), member("filled")],
    )
    pool = HostPool(
        hosts=[
            host("busy", slots_used=6),
            host("filled", new_sandbox_error="low storage", held_sandboxes=True),
        ],
        runnable=1,
        unmatched=1,
    )

    await autoscaler(repository, pool).reconcile()

    assert repository.scale_ups == repository.scale_downs == []
    decision = repository.state["runtime"]["last_decision"]
    assert decision["code"] == "at_maximum"
    assert "host-filled runs nothing" in decision["message"]
    assert "remove it" in decision["message"]


@pytest.mark.parametrize("retrying", [False, True])
@pytest.mark.asyncio
async def test_a_restore_that_fails_again_and_again_keeps_one_server(retrying: bool) -> None:
    repository = Repository(
        configured_policy=policy(max_hosts=4, scale_down_enabled=True),
        configured_runtime=runtime(idle_since=NOW - timedelta(hours=1)),
        members=[
            member("older", created_at=NOW - timedelta(days=2)),
            member("newer", created_at=NOW - timedelta(days=1)),
        ],
    )
    pool = HostPool(hosts=[host("older"), host("newer")], repeated=0 if retrying else 1)
    if retrying:
        # The turn runs now, on the older one.
        pool.hosts[0].update(slots_used=1, retained_groups=1, repeated_restores=1)

    await autoscaler(repository, pool).reconcile()

    assert [queued["allocation_id"] for queued in repository.scale_downs] == ["newer"]
    del repository.state["members"][1], pool.hosts[1]
    await autoscaler(repository, pool).reconcile()
    assert len(repository.scale_downs) == 1
