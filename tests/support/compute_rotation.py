"""A Host moved to a replacement node by the real worker, store and enrollment.

:class:`FakeCloud` creates nodes that register their keys at once,
:class:`FakeNodes` enrolls the Host over SSH the way a real runner would, and
:func:`rig` wires them to the worker, which deploys each slot with the
:func:`deployment_profile` of its name. :func:`ready_slot` brings the first
server up with automatic moves on, :func:`run_all` runs due operations, and
:func:`rotation_of` and :func:`successor_of` read where a move stands.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from tests.support.audit import BY_ADMIN
from tests.support.deletions import OwningHost
from tests.support.saved_settings import adopt_settings
from tests.support.storage import partial_storage

from cloud_agent.application.compute.compute_reconcile import ComputeReconciler
from cloud_agent.application.compute.compute_resources import ComputeCommands
from cloud_agent.domain.compute_values import RenewalPolicy
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.ports.external.compute_provider import (
    NodeObservation,
    ProviderCapabilities,
    ProviderError,
    ProviderReceipt,
    ResourceObservation,
    ResourceRef,
    SshConnection,
)
from cloud_agent.ports.external.host_bootstrap import (
    ArchiveRoom,
    BootstrapResult,
    DeploymentProfile,
    HostInventory,
    TransferResult,
)
from cloud_agent.providers.compute.cloudlab import CloudLabProvider
from cloud_agent.providers.compute.compute_registry import (
    ComputeProviderRegistration,
    ComputeProviderRegistry,
)
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore
from cloud_agent.schemas.compute import UpdateComputePolicy
from cloud_agent.workers.compute_resources import ComputeResourceWorker

HOST_KEY = "ssh-ed25519 " + "A" * 68


def deployment_profile(name: str) -> DeploymentProfile:
    return DeploymentProfile(
        id=name,
        label=name,
        source_bundle="/test/source.tar",
        source_sha256="a" * 64,
        deployment_sha="b" * 40,
        environment_ref="stored-profile:test:environment",
        data_mount="/mydata",
    )


class FakeCloud:
    """Experiments keyed by ID; the node registers its key the moment it is created.

    A deleted experiment is no longer shown, as on CloudLab: only the DELETE's own
    answer proves that it ended.
    """

    def __init__(self, repository) -> None:
        self.repository = repository
        self.experiments: dict[str, ResourceObservation] = {}
        self.failing_types: set[str] = set()
        #: Types whose node is placed and then fails, as with a disk image that does not load.
        self.broken_types: set[str] = set()
        #: Types whose node is placed but never shown ready, until ``finish_boot``.
        self.stuck_types: set[str] = set()
        self._booting: dict[str, str] = {}
        self.created: list[str] = []
        #: Every DELETE sent, and the experiments one of them ended.
        self.released: list[str] = []
        self.deleted: set[str] = set()
        #: Allocations whose acquisition had what it set aside freed again.
        self.freed: list[str] = []

    # Registered as CloudLab, so a refusal carries CloudLab's diagnostics.
    observation_diagnostics = staticmethod(CloudLabProvider.observation_diagnostics)

    def capabilities(self) -> ProviderCapabilities:
        return ProviderCapabilities(
            acquisition_modes=("attach", "provision"),
            can_extend=True,
            can_release=True,
            places_after_accepting=True,
            lists_resources=True,
        )

    def validate_config(self, mode, config):
        return dict(config)

    async def acquire(self, request, intent):
        external_id = str(uuid4())
        node_type = (request.config.get("bindings") or {}).get("phystype", "first")
        self.created.append(node_type)
        ref = ResourceRef(
            external_id=external_id, config={**request.config, "external_id": external_id}
        )
        if node_type in self.failing_types:
            observation = ResourceObservation(
                ref=ref,
                state="failed",
                raw_state="failed",
                observed_at=datetime.now(UTC),
                scope_complete=False,
            )
        else:
            node = NodeObservation(
                provider_node_id="node0",
                instance_identity=external_id + ":node0",
                display_name=f"{node_type}-node",
                connection=SshConnection(
                    address=f"{node_type}.example.org", username="agent", credential_ref="ssh"
                ),
            )
            # The complete node scope is known only once the experiment is ready.
            observation = ResourceObservation(
                ref=ref,
                state="pending",
                raw_state="provisioning",
                observed_at=datetime.now(UTC),
                expires_at=datetime.now(UTC) + timedelta(hours=16),
                lease_known=True,
                nodes=(node,),
                scope_complete=False,
            )
            assert request.registration is not None
            if node_type in self.broken_types:
                observation = observation.model_copy(
                    update={"state": "failed", "raw_state": "failed"}
                )
            else:
                self._booting[external_id] = request.registration.token.get_secret_value()
        self.experiments[external_id] = observation
        if external_id in self._booting and node_type not in self.stuck_types:
            await self.finish_boot(external_id)
        return ProviderReceipt(
            outcome="confirmed", resource=ref, observation=self.experiments[external_id]
        )

    async def finish_boot(self, external_id: str) -> None:
        """The node's boot script registers its host key with the one-time token."""
        outcome = await self.repository.complete_node_registration(
            token_hash=hash_secret(self._booting.pop(external_id)), host_keys=[HOST_KEY]
        )
        assert outcome == "registered"
        self.experiments[external_id] = self.experiments[external_id].model_copy(
            update={
                "state": "ready",
                "raw_state": "ready",
                "observed_at": datetime.now(UTC),
                "scope_complete": True,
            }
        )

    async def inspect(self, ref):
        if ref.external_id in self.deleted:
            # CloudLab answers 404, which by itself does not prove the deletion.
            raise ProviderError(
                "resource_visibility_unknown",
                "CloudLab cannot confirm this experiment's existence or visibility",
            )
        return self.experiments[ref.external_id]

    async def still_lists(self, ref):
        return ref.external_id in self.experiments and ref.external_id not in self.deleted

    async def recover_acquire(self, intent):
        raise AssertionError("no acquisition is recovered in these tests")

    async def release(self, ref, intent):
        self.released.append(ref.external_id)
        if ref.external_id in self.deleted:
            # The 404 for a repeated DELETE confirms nothing either.
            return ProviderReceipt(outcome="unknown", resource=ref)
        self.deleted.add(ref.external_id)
        return ProviderReceipt(
            outcome="confirmed",
            resource=ref,
            observation=ResourceObservation(
                ref=ref,
                state="terminated",
                raw_state="delete_acknowledged",
                observed_at=datetime.now(UTC),
                provider_http_status=204,
                lease_known=True,
                scope_complete=True,
            ),
        )

    async def extend(self, ref, request):
        raise AssertionError("no extension is requested in these tests")

    async def release_unacquired(self, intent):
        self.freed.append(intent.allocation_id)


class FakeNodes:
    """SSH effects: deployment enrolls the Host the way a real runner would.

    As on a real node, a stop ends Docker itself: until a deployment, a wipe or
    :meth:`start_docker` starts it again, nothing there can be stopped or listed. A test that adds
    a node to ``holding`` puts stopped sandboxes on it, which every copy takes along.
    """

    def __init__(self, hosts) -> None:
        self.hosts = hosts
        self.calls: list[tuple[str, str]] = []
        self.fail_final_copy = False
        self.room = ArchiveRoom(needed_bytes=0, free_bytes=0)
        self.fail_start_on: set[str] = set()
        self.stopped: set[str] = set()
        self.enrolled: set[str] = set()
        #: Nodes whose Docker does not run, and nodes that hold stopped sandboxes.
        self.docker_stopped: set[str] = set()
        self.holding: set[str] = set()
        #: The sandboxes on a node of ``holding``.
        self.container_ids: tuple[str, ...] = ("container-sandbox",)

    def start_docker(self, name: str) -> None:
        """An administrator starts Docker, which starts none of the containers it was stopped with."""
        self.docker_stopped.discard(name)

    async def deploy(self, node, profile, intent, token, *, prerequisites=None, reenroll=False):
        self.calls.append(("deploy-reenroll" if reenroll else "deploy", node.display_name))
        if node.display_name in self.fail_start_on:
            self.fail_start_on.discard(node.display_name)
            return BootstrapResult(
                ready=False,
                host=intent.host,
                deployment_sha=profile.deployment_sha,
                blocked_reasons=("host_deployment_failed",),
            )
        # As a runner does: it enrolls only on a node that keeps no credential.
        credential = hash_secret("credential-" + node.display_name)
        if token is not None and (reenroll or node.display_name not in self.enrolled):
            await self.hosts.register_host(
                host=intent.host, credential_hash=credential, slots_total=2
            )
            self.enrolled.add(node.display_name)
        await self.hosts.record_host_heartbeat(host=intent.host, credential_hash=credential)
        self.stopped.discard(node.display_name)
        self.docker_stopped.discard(node.display_name)
        return BootstrapResult(ready=True, host=intent.host, deployment_sha=profile.deployment_sha)

    async def readiness(self, node, profile, intent):
        return BootstrapResult(
            ready=node.display_name not in self.stopped,
            host=intent.host,
            deployment_sha=profile.deployment_sha,
        )

    async def inventory(self, node, profile, intent, recorded=None):
        self.calls.append(("inventory", node.display_name))
        assert node.display_name not in self.docker_stopped
        if node.display_name in self.holding:
            return HostInventory(
                complete=True,
                retained_containers=len(self.container_ids),
                container_ids=self.container_ids,
                blocked_reasons=("retained_containers_present",),
            )
        return HostInventory(complete=True)

    async def quiesce(self, node, profile, intent):
        self.calls.append(("quiesce", node.display_name))
        if node.display_name in self.docker_stopped:
            raise ProviderError("host_quiesce_failed", "Docker does not answer", retryable=True)
        return 0

    async def stage(self, node, profile, intent):
        self.calls.append(("stage", node.display_name))
        assert profile.data_mount == "/mydata"
        return BootstrapResult(ready=True, host=intent.host, deployment_sha=profile.deployment_sha)

    async def stop(self, node, profile, intent):
        self.calls.append(("stop", node.display_name))
        self.stopped.add(node.display_name)
        self.docker_stopped.add(node.display_name)

    async def transfer(
        self,
        source,
        target,
        profile,
        intent,
        *,
        final,
        first=False,
        room=None,
        keep=(),
        deleted=(),
    ):
        kind = "final" if final else ("first" if first else "again")
        self.calls.append((f"transfer-{kind}", f"{source.display_name}->{target.display_name}"))
        if final and self.fail_final_copy:
            self.fail_final_copy = False
            raise ProviderError("transfer_failed", "copy broke", retryable=True)
        # The target's Docker is stopped for the copy, and a deployment starts it.
        self.docker_stopped.add(target.display_name)
        if source.display_name in self.holding:
            self.holding.add(target.display_name)
        return TransferResult(bytes_transferred=1024, seconds=1.5, streams=6)

    async def containers_aside(self, node):
        return {}

    async def archive_room(self, source, target, *, host):
        return self.room

    async def revoke_transfer(self, source, target):
        origin, end = (node.display_name if node else "gone" for node in (source, target))
        self.calls.append(("revoke", f"{origin}->{end}"))

    async def wipe(self, node, profile, intent):
        self.calls.append(("wipe", node.display_name))
        self.holding.discard(node.display_name)
        self.docker_stopped.discard(node.display_name)


async def rig(store, hosts, monkeypatch):
    repository = store.compute_resources
    cloud = FakeCloud(repository)
    registry = ComputeProviderRegistry(
        [ComputeProviderRegistration(id="cloudlab", label="Fixture", provider=cloud, fields=())]
    )
    commands = ComputeCommands(
        store=partial_storage(compute_resources=repository),
        registry=registry,
        secrets=ComputeSecretStore(repository, key="x" * 32),
    )
    adopt_settings(
        monkeypatch,
        {"compute.registration_url": "https://control.example.org/v1/compute/node-registrations"},
    )
    commands.deployment_profiles = AsyncMock(
        return_value={name: deployment_profile(name) for name in ("slot-a", "slot-b")}
    )
    nodes = FakeNodes(hosts)
    sandbox_manager = OwningHost()
    for module in (
        "compute_reconcile",
        "compute_retirement",
        "compute_rotation",
    ):
        monkeypatch.setattr(
            f"cloud_agent.application.compute.{module}.sandbox_manager_for_host",
            lambda host: sandbox_manager,
        )
    reconciler = ComputeReconciler(
        commands=commands,
        store=partial_storage(compute_resources=repository, host_pool=hosts),
        bootstrap=nodes,
    )
    request_id = str(uuid4())
    first = await repository.create_allocation_operation(
        request_id=request_id,
        fingerprint=request_id,
        kind="acquire",
        requested_by="admin",
        parameters={},
        allocation={
            "name": "lab",
            "provider_id": "cloudlab",
            "mode": "provision",
            "management_mode": "manage",
            "lease_managed": True,
            "release_supported": True,
            "configuration": {
                "project": "lab",
                "host_key_source": "registration",
                "bindings": {"phystype": "first"},
            },
            "deployment_profile": deployment_profile("slot-a").model_dump(mode="json"),
        },
    )
    r = SimpleNamespace(
        db=None,
        repo=repository,
        hosts=hosts,
        worker=ComputeResourceWorker(reconciler, autoscaler=AsyncMock()),
        reconciler=reconciler,
        commands=commands,
        cloud=cloud,
        nodes=nodes,
        allocation_id=first["allocation_id"],
    )
    return r


async def heartbeats(db) -> None:
    """The next heartbeat of every Host that still sends them, as during any wait."""
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at=clock_timestamp() "
            "WHERE last_heartbeat_at > NOW() - INTERVAL '90 seconds'"
        )


async def run_all(r, db, *, limit: int = 80) -> None:
    """Run due operations; only when none is due, let every wait elapse."""
    for _ in range(limit):
        claimed = await r.repo.claim_operation(worker_id="rotation-test")
        if claimed is None:
            async with db.acquire() as conn:
                waited = await conn.execute(
                    "UPDATE agent_compute_operations SET next_attempt_at=NOW() WHERE state='waiting'"
                )
            if waited == "UPDATE 0":
                return
            await heartbeats(db)
            continue
        await r.worker.execute_claimed(claimed)
    raise AssertionError("operations did not settle")


async def ready_slot(r, db) -> tuple[dict, str]:
    """Bring the first server up and enable automatic moves for it."""
    await run_all(r, db)
    allocation = await r.repo.get_allocation(r.allocation_id)
    assert allocation["observed_state"] == "ready", allocation
    host = allocation["hosts"][0]["host"]
    policy = RenewalPolicy(
        enabled=True,
        reason="Keep the evaluation sandboxes",
        renew_before_seconds=3 * 3600,
        extend_to_horizon_seconds=8 * 3600,
        rotation_enabled=True,
        node_types=["t1", "t2"],
    )
    await r.commands.update_policy(
        r.allocation_id,
        UpdateComputePolicy(expected_revision=allocation["revision"], policy=policy),
        **BY_ADMIN,
    )
    return await r.repo.get_allocation(r.allocation_id), host


async def rotation_of(r, allocation_id: str) -> dict:
    rows = await r.repo.list_operations(allocation_id=allocation_id, kinds=["rotate"])
    assert rows, "no rotation"
    return rows[0]


async def successor_of(db, allocation_id: str) -> list[dict]:
    async with db.acquire() as conn:
        rows = await conn.fetch(
            "SELECT * FROM agent_compute_allocations WHERE predecessor_id=$1 ORDER BY created_at",
            allocation_id,
        )
    return [dict(row) for row in rows]
