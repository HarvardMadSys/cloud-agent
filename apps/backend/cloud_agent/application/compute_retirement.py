"""Retire a server: wait out its dependencies, prove its Hosts empty, commit the release."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.compute_acquisition import registers_host_keys
from cloud_agent.application.compute_release import recorded_evidence, release_evidence
from cloud_agent.application.release_inventory import quiesce_and_scan
from cloud_agent.application.superseded_removal import superseded_refusal
from cloud_agent.domain.compute import provider_resource_absent, retirement_cancellable
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.ports.external.host_bootstrap import DeploymentProfile
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_host

if TYPE_CHECKING:
    from cloud_agent.application.compute_reconcile import ComputeReconciler

logger = get_logger("cloud_agent.application.compute_reconcile")

#: The provider answered, but not with the server's whole node list.
RESOURCE_SCOPE_INCOMPLETE = "resource_scope_incomplete"
# So many reads of a release in a row without the server's whole node list, about 45 minutes,
# need an administrator: a restart takes less, and a deleted instance is never listed again.
_INCOMPLETE_READS = 9


class ComputeRetirement:
    """The retire workflow, executed by the compute reconciler."""

    def __init__(self, reconciler: ComputeReconciler) -> None:
        self.reconciler = reconciler
        self.steps = reconciler.steps
        self.commands = reconciler.commands
        self.repository = reconciler.repository
        self.bootstrap = reconciler.bootstrap

    async def settle_terminal_retirement(
        self, operation: dict[str, Any], allocation: dict[str, Any], evidence: dict[str, Any] | None
    ) -> None:
        """Commit local fencing after the provider is already terminal."""
        await self.repository.commit_release(
            allocation_id=allocation["id"], **self.steps.fence(operation)
        )
        await self.reconciler.release.released(operation, evidence)

    async def retire(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Commit the release once nothing depends on the server, then release its resource."""
        try:
            await self._retire(operation, allocation)
        except ProviderError as exc:
            if exc.code != RESOURCE_SCOPE_INCOMPLETE or not exc.retryable:
                raise
            raise await self._node_list_incomplete(operation, exc) from exc

    async def _node_list_incomplete(
        self, operation: dict[str, Any], exc: ProviderError
    ) -> ProviderError:
        """Count one more read without the whole node list; return the refusal to record.

        The release waits for as long as it takes, because the list may come back, as after
        maintenance at the provider. From the ``_INCOMPLETE_READS``-th read in a row on it says
        what an administrator can do, and alerts once.
        """
        reads = int((operation.get("result") or {}).get("incomplete_reads") or 0) + 1
        await self.steps.checkpoint(operation, operation["step"], {"incomplete_reads": reads})
        if reads < _INCOMPLETE_READS:
            return exc
        await self.reconciler.report_failing(operation, exc.code, f"waits: {exc.code}")
        result = operation["result"]
        cancellable = retirement_cancellable(
            operation["kind"], "waiting", result
        ) and not result.get("external_pending")
        return ProviderError(
            exc.code,
            "The provider still does not list every node of this server. The release goes on by "
            "itself once it does. Check the server at the provider. "
            + ("To keep the server, cancel the release. " if cancellable else "")
            + "If the machine is gone, remove the server by force.",
            retryable=True,
            diagnostics=exc.diagnostics,
        )

    async def node_list_was_whole(self, operation: dict[str, Any]) -> None:
        """End the run of incomplete lists: the next one counts, waits and alerts from the start."""
        result = operation.get("result") or {}
        alert_again = self.reconciler.untold(operation, RESOURCE_SCOPE_INCOMPLETE)
        if not result.get("incomplete_reads") and not alert_again:
            return
        ended = ["incomplete_reads"]
        if (result.get("retry_streak") or {}).get("code") == RESOURCE_SCOPE_INCOMPLETE:
            ended.append("retry_streak")
        await self.steps.checkpoint(operation, operation["step"], alert_again, drop=tuple(ended))

    async def _retire(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        if not allocation.get("release_committed_at"):
            if allocation.get("desired_state") == "absent" and allocation.get("observed_state") in {
                "terminated",
                "absent",
            }:
                await self.settle_terminal_retirement(
                    operation, allocation, recorded_evidence(operation, allocation)
                )
                return
            self.commands._require_managed(allocation, "release")
            await self.repository.begin_retirement(
                allocation_id=allocation["id"], **self.steps.fence(operation)
            )
            allocation = await self.steps.allocation(allocation["id"])
            await self.steps.checkpoint(
                operation, "checking_retention", {"external_pending": False}
            )
            if allocation.get("external_id"):
                observation = await self.reconciler.inspect(operation, allocation)
                if observation.state == "terminated":
                    await self.settle_terminal_retirement(
                        operation, allocation, release_evidence(operation, observation)
                    )
                    return
                allocation = await self.steps.allocation(allocation["id"])
            impact = await self.repository.retirement_impact(allocation["id"])
            meaningful = [
                {"code": code, "message": code.replace("_", " ")}
                for code in impact["blocked_reasons"]
                if code not in {"inventory_unverified", "host_observation_stale"}
            ]
            if meaningful:
                await self.steps.wait(
                    operation,
                    "waiting_for_retention",
                    "Resource release is waiting for its dependencies to be cleared.",
                    result={"blocked_reasons": meaningful, "external_pending": False},
                )
                return
            # The inventory scan refuses to call zero nodes empty: with no machine, skip it.
            if not provider_resource_absent(allocation):
                await self.verify_empty_inventory(operation, allocation)
            committed = await self.repository.commit_release(
                allocation_id=allocation["id"], **self.steps.fence(operation)
            )
            if committed.get("blocked_reasons"):
                reasons = [
                    {"code": code, "message": code.replace("_", " ")}
                    for code in committed["blocked_reasons"]
                ]
                await self.steps.wait(
                    operation,
                    "waiting_for_retention",
                    "Resource dependencies changed during the release checks.",
                    result={"blocked_reasons": reasons, "external_pending": False},
                )
                return
            allocation = await self.steps.allocation(allocation["id"])
        if provider_resource_absent(allocation):
            await self.reconciler.release.absent_resource(operation, allocation)
            return
        await self.reconciler.release.committed(operation, allocation)

    async def remove_superseded(
        self, operation: dict[str, Any], host: dict[str, Any], sandbox_manager: Any
    ) -> list[dict[str, Any]]:
        """Remove the containers this Host's groups left behind; return what it still holds.

        A group handed over or restored elsewhere leaves its stopped container here, and
        release refuses a Host that holds one. Only those the control plane proves
        superseded go, each by its exact id and only once that proof is recorded under the
        group's row lock: a group that became ``lost`` first keeps its container. The
        request id is kept, so a retry after a lost answer fetches the same receipt.
        """
        held = await sandbox_manager.list_sandboxes()
        stopped = [
            row
            for row in held
            if row.get("running") is False
            and type(row.get("generation")) is int
            and all(
                isinstance(row.get(key), str) and row[key]
                for key in ("sandbox_id", "container_id", "origin_thread_id")
            )
        ]
        superseded = await self.repository.authorize_superseded_removals(
            host=str(host["host"]), containers=stopped, operation_id=str(operation["id"])
        )
        if not superseded:
            return held
        refusals: list[ProviderError] = []
        for container in superseded:
            request_id = container["request_id"]
            try:
                receipt = await sandbox_manager.discard_sandbox_deletion(
                    container["origin_thread_id"],
                    {
                        "request_id": request_id,
                        "generation": container["generation"],
                        "expected_container_id": container["container_id"],
                        "sandbox_id": container["sandbox_id"],
                    },
                )
            except SandboxManagerError as exc:
                refusals.append(
                    superseded_refusal(host, container, exc, operation_id=str(operation["id"]))
                )
                continue
            if (
                receipt.get("deleted") is not True
                or receipt.get("request_id") != request_id
                or receipt.get("container_id") != container["container_id"]
            ):
                refusals.append(
                    ProviderError(
                        "superseded_container_not_removed",
                        "The Host did not confirm removing a container its groups left behind",
                    )
                )
                continue
            await self.repository.record_superseded_removal(request_id=request_id)
            logger.info(
                "superseded_container_removed",
                extra={
                    "event": "superseded_container_removed",
                    "host": host["host"],
                    "sandbox_id": container["sandbox_id"],
                    "generation": container["generation"],
                },
            )
        if refusals:
            # One that waits for an administrator outranks one that may pass.
            raise next((item for item in refusals if not item.retryable), refusals[0])
        return await sandbox_manager.list_sandboxes()

    async def count_superseded(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Report how many left-behind containers this machine's Hosts confirmed removed."""
        hosts = [str(host["host"]) for host in allocation.get("hosts", [])]
        removed = await self.repository.superseded_removals(hosts=hosts)
        if removed and operation.get("result", {}).get("superseded_removed") != removed:
            await self.steps.checkpoint(
                operation, "checking_retention", {"superseded_removed": removed}
            )

    async def verify_empty_inventory(
        self, operation: dict[str, Any], allocation: dict[str, Any]
    ) -> None:
        """Prove every Host and node of this allocation empty, or refuse the release."""
        if not allocation.get("deployment_profile"):
            raise ProviderError(
                "inventory_unavailable",
                "Attach a deployment profile and configured SSH connection before releasing this resource",
            )
        profile = DeploymentProfile.model_validate(allocation["deployment_profile"])
        for host in allocation.get("hosts", []):
            sandbox_manager = sandbox_manager_for_host(host)
            if sandbox_manager is None:
                continue  # A trusted full-node scan below must prove this host empty.
            try:
                retained = await self.remove_superseded(operation, host, sandbox_manager)
            except SandboxManagerError:
                continue  # Never infer emptiness; require the full-node scan below.
            finally:
                await self.count_superseded(operation, allocation)
            if retained:
                raise ProviderError(
                    "retained_groups_present",
                    "The sandbox manager still reports retained sandbox state",
                )
        # A node that never registered, with no key and no Host, never ran anything of
        # ours, and without a trusted key it cannot be scanned.
        never_registered = False
        if registers_host_keys(allocation):
            registration = await self.repository.node_registration(allocation_id=allocation["id"])
            never_registered = registration is None or not registration.get("registered_at")
        bound = {host.get("compute_node_id") for host in allocation.get("hosts", [])}
        scans: list[dict[str, Any]] = []
        for node in allocation["nodes"]:
            if (
                never_registered
                and not (node.get("connection") or {}).get("host_key")
                and node["id"] not in bound
            ):
                continue
            await quiesce_and_scan(
                self.bootstrap,
                lambda host: self.repository.recorded_host_state(host=host),
                lambda result: self.steps.checkpoint(operation, operation["step"], result),
                operation,
                self.reconciler.node_observation(node),
                node["id"],
                profile,
                self.reconciler.bootstrap_intent(operation, allocation, node),
                scans,
            )
        recorded = await self.repository.record_inventory(
            allocation_id=allocation["id"],
            hosts=[h["host"] for h in allocation.get("hosts", [])],
            verified_node_ids=[node["id"] for node in allocation["nodes"]],
            **self.steps.fence(operation),
        )
        if not recorded:
            raise StorageConflict(ConflictCode.INVENTORY_CHANGED)
