"""Acquire a server, register its node and deploy its Host: the acquire and import steps.

Every provider mutation is preceded by a checkpoint, and a recovered acquisition is
queried, never blindly recreated. A node that registers its own SSH host keys is
reached only once its key is pinned.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, cast

from pydantic import SecretStr

from cloud_agent.application.compute.compute_clock import moment as _moment, now as _now
from cloud_agent.application.compute.compute_creation_progress import (
    BOOT_TIMEOUT,
    HOST_NOT_ANSWERING,
    UNLISTED_SINCE,
    boot_look,
    boot_overdue,
    boot_retried,
    boot_wait_begins,
    booting_message,
    host_look,
    host_overdue,
    provider_name,
)
from cloud_agent.application.compute.compute_diagnostic_values import (
    provider_diagnostic_result,
    provider_receipt_diagnostic_result,
)
from cloud_agent.application.compute.compute_gone import (
    NOT_SHOWN,
    SHOWN_TO,
    gone_observation,
    shown_to,
)
from cloud_agent.application.compute.compute_release import acknowledged_release
from cloud_agent.application.compute.compute_steps import name_at_provider, server_name
from cloud_agent.application.compute.host_commands import HostCommands
from cloud_agent.domain.compute import (
    OBSERVATION_FRESH_SECONDS,
    chosen_node_type,
    observation_error_blocks,
    prefers_node_types,
)
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import (
    NodeObservation,
    NodeRegistration,
    ProviderError,
    ProviderReceipt,
    ResourceObservation,
    ResourceRef,
)
from cloud_agent.ports.external.host_bootstrap import DeploymentProfile
from cloud_agent.providers.compute import compute_config
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError

if TYPE_CHECKING:
    from cloud_agent.application.compute.compute_reconcile import ComputeReconciler
    from cloud_agent.ports.external.compute_provider import ComputeProvider, DiagnosticReason
    from cloud_agent.ports.external.host_bootstrap import BootstrapIntent

# A node registers at first boot; provisioning plus boot fit well inside this.
_REGISTRATION_TTL_SECONDS = 2 * 3600
_HOST_KEY_PREFERENCE = (
    "ssh-ed25519",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "ssh-rsa",
)


def _preferred_host_key(keys: list[str]) -> str:
    """Pin the strongest key type the node registered."""
    ranked = sorted(
        keys,
        key=lambda key: (
            _HOST_KEY_PREFERENCE.index(key.split()[0])
            if key.split()[0] in _HOST_KEY_PREFERENCE
            else len(_HOST_KEY_PREFERENCE)
        ),
    )
    if not ranked or ranked[0].split()[0] not in _HOST_KEY_PREFERENCE:
        raise ProviderError("registration_invalid", "The node registered no supported host key")
    return ranked[0]


def _create_unconfirmed(diagnostics: dict[str, str | int | bool] | None = None) -> ProviderError:
    return ProviderError(
        "create_unconfirmed",
        "The provider did not confirm the create in time. Cloud Agent checks whether it "
        "went through, and creates the server again if it did not.",
        retryable=True,
        diagnostics=diagnostics,
    )


def _provider_observation_is_fresh(observation: ResourceObservation) -> bool:
    """Reject stale provider snapshots before using them to authorize bootstrap."""
    observed_at = observation.observed_at
    if observed_at.tzinfo is None:
        return False
    age = (_now() - observed_at.astimezone(UTC)).total_seconds()
    return -30 <= age <= 300


#: A ready node did not register its SSH host keys while it could.
REGISTRATION_EXPIRED: Final = "registration_expired"


#: In the result once the Host passed every check and its hold is about to end.
_HOST_OPENED = "host_opened"
#: What a release impact says of a server whose Host was not read. No work is behind them.
_UNREAD_REASONS = frozenset({"inventory_unverified", "host_observation_stale"})


def _pool_gives_up(operation: dict[str, Any], allocation: dict[str, Any]) -> bool:
    """Whether this is the auto-scaling pool's server, on which no Host was deployed yet."""
    deployed = (operation.get("result") or {}).get("deployed")
    return bool(allocation.get("autoscaling_owned")) and not deployed


def registers_host_keys(allocation: dict[str, Any]) -> bool:
    """Whether this allocation's node supplies its own SSH host keys at first boot."""
    return (allocation.get("configuration") or {}).get("host_key_source") == "registration"


#: How long the same acquisition skips a node type the provider could not place:
#: reservations hold nodes for hours, and each try fails another experiment.
_UNPLACED_TYPE_SKIP = timedelta(hours=1)
#: Between deleting an experiment that was not placed and submitting the next type.
_NEXT_TYPE_SECONDS = 5
_PLACEMENT_POLL_SECONDS = 15


def picks_node_type(allocation: dict[str, Any], provider: ComputeProvider) -> bool:
    """Whether the provider picks this server's node type from its preference list."""
    return (
        allocation.get("mode") == "provision"
        and allocation.get("management_mode") == "manage"
        and prefers_node_types(allocation.get("configuration") or {})
        # The others refuse at once a type they cannot place.
        and provider.capabilities().places_after_accepting
    )


def unplaced_types(operation: dict[str, Any], now: datetime) -> list[dict[str, str]]:
    """The node types this acquisition could not place within the last hour."""
    recent: list[dict[str, str]] = []
    for entry in (operation.get("result") or {}).get("unplaced_node_types") or []:
        at = _moment(entry.get("at")) if isinstance(entry, dict) else None
        if at is not None and now - at < _UNPLACED_TYPE_SKIP:
            recent.append(entry)
    return recent


def deletes_failed_server(operations: list[dict[str, Any]]) -> bool:
    """Whether a server's failed acquisition deletes it, or could not confirm that it did."""
    return any(
        op["kind"] == "acquire"
        and op.get("step") == "releasing_failed"
        and op["state"] not in {"succeeded", "failed", "cancelled"}
        for op in operations
    )


class ComputeAcquisition:
    """The acquire and import workflows, executed by the compute reconciler."""

    def __init__(self, reconciler: ComputeReconciler) -> None:
        self.reconciler = reconciler
        self.steps = reconciler.steps
        self.commands = reconciler.commands
        self.repository = reconciler.repository
        self.store = reconciler.store
        self.bootstrap = reconciler.bootstrap

    def _diagnostics(
        self,
        allocation: dict[str, Any],
        observation: ResourceObservation,
        reason_code: DiagnosticReason,
    ) -> dict[str, str | int | bool]:
        """What the allocation's provider adds, from its own read, to a refusal of it."""
        provider = self.commands.registry.get(allocation["provider_id"]).provider
        return provider.observation_diagnostics(observation, reason_code=reason_code)

    def _require_one_node(
        self, allocation: dict[str, Any], observation: ResourceObservation
    ) -> None:
        if len(observation.nodes) != 1:
            raise ProviderError(
                "unsupported_node_count",
                "This deployment profile supports one node; the full allocation remains visible for review",
                diagnostics=self._diagnostics(allocation, observation, "unsupported_node_count"),
            )

    async def acquire(self, operation: dict[str, Any], allocation: dict[str, Any]) -> None:
        """Acquire or import the resource, then deploy and verify its Host."""
        provider = self.commands.registry.get(allocation["provider_id"]).provider
        observation = await self._current_observation(operation, allocation, provider)
        if observation is None:
            return
        if (
            not allocation.get("external_id")
            and picks_node_type(allocation, provider)
            and await self.await_placement(operation, allocation, observation)
        ):
            return
        if not await self._resource_ready(operation, allocation, observation):
            return
        confirmed = await self._confirmed_resource(operation, allocation, provider)
        if confirmed is None:
            return
        allocation, observation = confirmed
        node = allocation["nodes"][0]
        observed_node = await self._reachable_node(operation, allocation, observation)
        if observed_node is None:
            return
        profile = DeploymentProfile.model_validate(allocation["deployment_profile"])
        intent = self.reconciler.bootstrap_intent(operation, allocation, node)
        await self._note_opened_host(operation, allocation)
        if operation.get("parameters", {}).get("rotation_operation_id"):
            # A replacement node: staged and filled with a copy, never started here.
            await self.reconciler.rotation.stage_candidate(
                operation, allocation, observed_node, profile, intent
            )
            return
        await self.repository.prepare_bootstrap_binding(
            node_id=node["id"], host=intent.host, **self.steps.fence(operation)
        )
        blocked_reasons = await self._deploy_host(operation, observed_node, profile, intent)
        if blocked_reasons is None:
            readiness = await self.bootstrap.readiness(observed_node, profile, intent)
            blocked_reasons = None if readiness.ready else readiness.blocked_reasons
        if blocked_reasons is not None:
            await self.reconciler.bootstrap_blocked(
                operation,
                blocked_reasons,
                diagnostics=self._diagnostics(allocation, observation, "experiment_ready"),
            )
            return
        if not await self._host_answers(operation, allocation, observation, intent):
            return
        # From here chats may reach the Host, whether or not this run gets to its end.
        await self.steps.checkpoint(operation, operation["step"], {_HOST_OPENED: True})
        if not await self.repository.clear_bootstrap_hold(
            node_id=node["id"], host=intent.host, **self.steps.fence(operation)
        ):
            raise StorageConflict(ConflictCode.BOOTSTRAP_BINDING_CHANGED)
        await self.steps.finish(
            operation,
            "succeeded",
            "ready",
            "Server is ready. It can now be selected as the global sandbox location.",
            result={"nodes_ready": 1, "external_pending": False, "blocked_reasons": []},
        )

    async def _current_observation(
        self, operation: dict[str, Any], allocation: dict[str, Any], provider: ComputeProvider
    ) -> ResourceObservation | None:
        """Read the resource, creating it first only when no create can be in flight.

        None when the experiment was not placed and gave way to the next node type.
        """
        observation: ResourceObservation | None
        if allocation.get("external_id"):
            ref = self.reconciler.resource_ref(allocation)
            acknowledged = acknowledged_release(operation, ref)
            if acknowledged is not None:
                # An earlier run deleted this failed resource and stopped before it recorded
                # the end. The provider may no longer show it, so it is not read again.
                await self.release_failed_acquisition(operation, allocation)
                raise self._released_error(operation, allocation, acknowledged)
            if operation.get("step") == "releasing_failed":
                observation = await self._inspect_deleted(operation, allocation, ref)
            else:
                observation = await self._read_new(operation, allocation, provider, ref)
        elif operation.get("result", {}).get("resource_ref"):
            ref = ResourceRef.model_validate(operation["result"]["resource_ref"])
            if operation.get("step") == "releasing_unplaced":
                await self.release_unplaced(operation, allocation, ref)
                return None
            observation = await self._read_new(operation, allocation, provider, ref)
        else:
            if operation.get("step") != "pending":
                receipt = await self._recovered_receipt(operation, allocation, provider)
            else:
                receipt = await self._create(operation, allocation, provider)
            observation = await self.receipt_observation(operation, allocation, receipt)
        if observation is None:
            raise ProviderError(
                "result_unknown", "The provider did not return an identifiable resource"
            )
        return observation

    async def _read_new(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        provider: ComputeProvider,
        ref: ResourceRef,
    ) -> ResourceObservation:
        """Read a server being acquired; one that never had a node and is not shown has failed.

        CloudLab removes an experiment that it could not place, perhaps before its failure was
        read. A failed one is deleted, whether or not it is still there. A server with a fixed type
        that an administrator added has no other type or server after it, so it stops instead, and
        Retry reads it again.
        """
        try:
            observation = await provider.inspect(ref)
        except ProviderError as exc:
            replaced = (
                allocation.get("autoscaling_owned")
                or (operation.get("parameters") or {}).get("rotation_operation_id")
                or picks_node_type(allocation, provider)
            )
            if (
                exc.code != NOT_SHOWN
                or not replaced
                or not await self.reconciler.gone.never_placed(operation, allocation, provider, ref)
            ):
                raise
            return ResourceObservation(
                ref=ref, state="failed", raw_state="not_found", observed_at=_now()
            )
        shown = shown_to(allocation, ref)
        if not observation.nodes and (operation.get("result") or {}).get(SHOWN_TO) != shown:
            await self.steps.checkpoint(operation, operation["step"], {SHOWN_TO: shown})
        return observation

    async def _create(
        self, operation: dict[str, Any], allocation: dict[str, Any], provider: ComputeProvider
    ) -> ProviderReceipt:
        """Record that a create is being sent, send it once, and return its receipt."""
        await self._submitting(operation)
        return await self._answered(
            operation, provider, await self.submit_acquisition(operation, allocation)
        )

    async def _recovered_receipt(
        self, operation: dict[str, Any], allocation: dict[str, Any], provider: ComputeProvider
    ) -> ProviderReceipt:
        """Find an earlier run's create; send it again only if it is known never to have happened."""
        resolution = await provider.recover_acquire(
            self.reconciler.operation_intent(operation, allocation)
        )
        if resolution.outcome == "not_created":
            return await self._create(operation, allocation, provider)
        if resolution.receipt is not None:
            return resolution.receipt
        if provider.capabilities().recovers_unanswered_create:
            raise _create_unconfirmed()
        raise ProviderError(
            "result_unknown", "The provider cannot identify the previous acquisition"
        )

    async def _resource_ready(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
    ) -> bool:
        """Save the observation; whether it shows one complete ready node to deploy to."""
        await self._save_live_observation(operation, allocation, observation)
        if operation.get("step") == "releasing_failed":
            await self._release_unready(operation, allocation, observation)
        if (
            operation["kind"] == "acquire"
            and boot_retried(operation)
            and registers_host_keys(allocation)
        ):
            # The window its node has to register its keys may have ended meanwhile, whether
            # the node is up by now or not.
            await self.repository.reopen_node_registration(
                allocation_id=allocation["id"],
                ttl_seconds=_REGISTRATION_TTL_SECONDS,
                **self.steps.fence(operation),
            )
        if observation.state != "ready":
            await self._wait_for_boot(operation, allocation, observation)
            return False
        if operation["kind"] == "import":
            await self.steps.checkpoint(operation, "resource_ready", {"external_pending": False})
            await self.steps.finish(
                operation,
                "succeeded",
                "observed",
                "Resource imported for observation; no Host was deployed.",
            )
            return False
        if not observation.scope_complete:
            # A provider may show a server as ready a moment before it lists its nodes.
            await self._wait_for_boot(operation, allocation, observation)
            return False
        await self.steps.checkpoint(
            operation,
            "resource_ready",
            {"external_pending": False, **boot_wait_begins(_now())},
            drop=("gave_up", UNLISTED_SINCE),
        )
        self._require_one_node(allocation, observation)
        return True

    async def _wait_for_boot(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
    ) -> None:
        """Let the provider take the server's next step, or give up once it had its time."""
        if operation["kind"] == "acquire":
            unlisted = observation.state == "ready"
            earlier = (operation.get("result") or {}).get(UNLISTED_SINCE)
            await self.steps.checkpoint(
                operation,
                operation["step"],
                {
                    **boot_look(operation, _now()),
                    **({UNLISTED_SINCE: earlier or _now().isoformat()} if unlisted else {}),
                },
                drop=() if unlisted else (UNLISTED_SINCE,),
            )
            if boot_overdue(operation):
                await self._give_up_boot(operation, allocation, observation)
        await self.advance(operation, allocation, observation)
        if observation.state != "ready":
            await self._wait_for_resource(operation, booting_message(allocation.get("provider_id")))
            return
        await self.steps.wait(
            operation,
            "waiting_for_resource",
            f"{provider_name(allocation.get('provider_id'))} shows this server as ready, and has "
            "not listed all its nodes yet.",
            result={
                "external_pending": True,
                **provider_diagnostic_result(
                    ProviderError(
                        "resource_scope_incomplete",
                        "The provider has not reported the complete resource inventory.",
                        diagnostics=self._diagnostics(
                            allocation, observation, "incomplete_resource_scope"
                        ),
                    ),
                    operation,
                    outcome="waiting",
                ),
            },
        )

    async def _give_up_boot(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
    ) -> None:
        """Stop waiting for a server that does not become ready; always raises.

        No Host took work on it. The auto-scaling pool's server is released, so that the pool
        can add another. Any other is left as it is for its administrator, who may know that it
        boots slowly. So is one whose Host was deployed: it booted before, and something else is
        wrong with it.
        """
        if _pool_gives_up(operation, allocation):
            await self._give_up(operation, allocation, observation, BOOT_TIMEOUT)
        unlisted = observation.state == "ready"
        if not (operation.get("parameters") or {}).get("rotation_operation_id"):
            # The move that asked for a replacement node has its own limit and alert.
            await self.steps.notify(
                "compute_server_boot_timeout",
                allocation,
                "nodes not listed after 2 hours" if unlisted else "not ready after 2 hours",
            )
        # Release needs the complete node scope, which a provider shows only once it is ready.
        raise ProviderError(
            BOOT_TIMEOUT,
            f"{provider_name(allocation.get('provider_id'))} "
            + (
                "shows this server as ready, but has not listed all its nodes within 2 hours. Look "
                "it up there. Retry to wait 2 more hours. If they do not appear, delete "
                if unlisted
                else "has not made this server ready for 2 hours. Look it up there. Retry to wait "
                "2 more hours. If it will not boot, delete "
            )
            + "it there, then choose Remove server here and tick that the machine is gone.",
            diagnostics=self._diagnostics(allocation, observation, BOOT_TIMEOUT),
        )

    async def _reachable_node(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
    ) -> NodeObservation | None:
        """The ready node with the host key it registered, or None while waiting for that.

        A node that never registers is of no use to the auto-scaling pool. Its boot script has
        stopped trying by then, so the server is released as one that does not boot is.
        """
        try:
            return await self.registered_node(
                operation, allocation, allocation["nodes"][0], observation.nodes[0]
            )
        except ProviderError as exc:
            if exc.code != REGISTRATION_EXPIRED or not _pool_gives_up(operation, allocation):
                raise
        await self._give_up(operation, allocation, observation, REGISTRATION_EXPIRED)
        return None

    async def _give_up(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
        reason: str,
    ) -> None:
        """Release the auto-scaling pool's server and keep why; always raises."""
        await self.steps.checkpoint(operation, operation["step"], {"gave_up": reason})
        await self._release_unready(operation, allocation, observation)

    async def _release_unready(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
    ) -> None:
        """Release a server that was never set up, or go on releasing it; always raises."""
        await self.release_failed_acquisition(operation, allocation)
        raise self._released_error(operation, allocation, observation)

    def _released_error(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
    ) -> ProviderError:
        """Why an acquisition ended whose resource was released again."""
        gave_up = str((operation.get("result") or {}).get("gave_up") or "")
        return ProviderError(
            "resource_failed",
            f"{self._why_released(operation, allocation)}; it was released",
            # A stored reason the vocabulary lacks is dropped before it is saved.
            diagnostics=self._diagnostics(
                allocation,
                observation,
                cast("DiagnosticReason", gave_up or "experiment_failed_no_provider_reason"),
            ),
        )

    @staticmethod
    def _why_released(operation: dict[str, Any], allocation: dict[str, Any]) -> str:
        result = operation.get("result") or {}
        gave_up = str(result.get("gave_up") or "")
        provider = provider_name(allocation.get("provider_id"))
        return {
            BOOT_TIMEOUT: f"{provider} did not list this server's nodes within 2 hours"
            if result.get(UNLISTED_SINCE)
            else f"{provider} did not make this server ready within 2 hours",
            REGISTRATION_EXPIRED: "This server did not register its SSH host keys in time",
            HOST_NOT_ANSWERING: "The control plane did not reach this server's Host within 30 "
            "minutes of its deployment",
        }.get(gave_up, "The provider could not set up this resource")

    async def _confirmed_resource(
        self, operation: dict[str, Any], allocation: dict[str, Any], provider: ComputeProvider
    ) -> tuple[dict[str, Any], ResourceObservation] | None:
        """Read the ready resource again; return its stored allocation and this observation."""
        allocation = await self.steps.allocation(allocation["id"])
        # Read again immediately before the Host binding, and store that snapshot so the
        # repository can guard the commit against it under its compute-entry lock.
        latest = await provider.inspect(self.reconciler.resource_ref(allocation))
        if not _provider_observation_is_fresh(latest):
            await self._wait_for_resource(
                operation, "Waiting for a fresh provider observation before bootstrapping the host."
            )
            return None
        await self._save_live_observation(operation, allocation, latest)
        if latest.state != "ready" or not latest.scope_complete:
            await self._wait_for_resource(
                operation,
                "Waiting for the provider to report one complete ready node before bootstrapping.",
            )
            return None
        self._require_one_node(allocation, latest)
        allocation = await self.steps.allocation(allocation["id"])
        if (
            not allocation.get("scope_complete")
            or allocation.get("observed_state") != "ready"
            or observation_error_blocks(allocation.get("observation_error"))
            or len(allocation.get("nodes", [])) != 1
            or allocation.get("observed_at") is None
            or (_now() - allocation["observed_at"]).total_seconds() > OBSERVATION_FRESH_SECONDS
        ):
            await self._wait_for_resource(
                operation,
                "Waiting for the current allocation snapshot to become complete and ready.",
            )
            return None
        return allocation, latest

    async def _save_live_observation(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
    ) -> None:
        """Save an observation; refuse a resource that ended, or failed and is now released."""
        await self.reconciler.save_observation(operation, allocation, observation)
        if observation.state == "terminated":
            if operation.get("step") == "releasing_failed":
                await self.steps.checkpoint(
                    operation, "failed_resource_released", {"external_pending": False}
                )
                raise self._released_error(operation, allocation, observation)
            raise ProviderError("resource_terminated", "The allocated resource has terminated")
        if observation.state == "failed":
            await self._release_unready(operation, allocation, observation)

    async def _wait_for_resource(self, operation: dict[str, Any], message: str) -> None:
        """Read the provider again in 30 seconds."""
        await self.steps.wait(
            operation, "waiting_for_resource", message, result={"external_pending": True}
        )

    async def _deploy_host(
        self,
        operation: dict[str, Any],
        node: NodeObservation,
        profile: DeploymentProfile,
        intent: BootstrapIntent,
    ) -> tuple[str, ...] | None:
        """Deploy the Host unless an earlier run did; return what blocked it, or None."""
        host = await self.store.host_pool.get_host(host=intent.host)
        if operation.get("result", {}).get("deployed"):
            return None
        await self.steps.checkpoint(operation, "deploying")
        enrollment: SecretStr | None = None
        # A Host that never sent a heartbeat may not have its credential: the answer to
        # its registration can be lost after the control plane stored it. A node that
        # does have the credential uses that one and leaves the token unspent.
        if host is None or not host.get("enrolled") or host.get("last_heartbeat_at") is None:
            token, _ = await HostCommands(self.store).enroll_token(
                host=intent.host,
                ttl_seconds=profile.deploy_seconds + 300,
                actor=operation.get("requested_by"),
            )
            enrollment = SecretStr(token)
        deployed = await self.bootstrap.deploy(node, profile, intent, enrollment)
        if not deployed.ready:
            return deployed.blocked_reasons
        await self.steps.checkpoint(operation, "verifying_host", {"deployed": True})
        return None

    async def _host_answers(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
        intent: BootstrapIntent,
    ) -> bool:
        """Whether the Host is online and its sandbox manager answers; False while waiting for it.

        Raises once it was waited for as long as ``HOST_LIMIT``.
        """
        host = await self.store.host_pool.get_host(host=intent.host)
        refusal: ProviderError | None = None
        if host is not None and host.get("status") == "online" and host.get("enrolled"):
            try:
                await self.reconciler.require_fresh_host(host)
                return True
            except ProviderError as exc:
                refusal = exc
        await self.steps.checkpoint(operation, operation["step"], host_look(operation, _now()))
        if host_overdue(operation):
            await self._give_up_host(operation, allocation, observation)
        if refusal is not None:
            raise refusal
        await self.steps.wait(
            operation,
            "waiting_for_heartbeat",
            "Waiting for the deployed Host to register and heartbeat.",
            retry=15,
        )
        return False

    async def _give_up_host(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
    ) -> None:
        """Stop waiting for a deployed Host that the control plane does not reach; always raises.

        The auto-scaling pool's server is released, so that the pool can add another, if it is
        shown to hold no chat. Any other stops for its administrator, with an alert.
        """
        if allocation.get("autoscaling_owned") and await self._never_had_a_chat(
            operation, allocation["id"]
        ):
            await self._give_up(operation, allocation, observation, HOST_NOT_ANSWERING)
        await self.steps.alert(
            operation,
            "compute_operation_failing",
            host=server_name(allocation),
            reason=f"{operation['kind']} stopped: {HOST_NOT_ANSWERING}",
            mark=f"compute_operation_failing:{HOST_NOT_ANSWERING}",
        )
        raise ProviderError(
            HOST_NOT_ANSWERING,
            "The Host is installed, but the control plane has not reached it for 30 minutes. "
            "Check its tunnel settings and the network between the two. Retry to wait 30 more "
            "minutes, or release the server.",
            diagnostics=self._diagnostics(allocation, observation, HOST_NOT_ANSWERING),
        )

    async def _note_opened_host(
        self, operation: dict[str, Any], allocation: dict[str, Any]
    ) -> None:
        """Record that the auto-scaling pool's Host, bound by an earlier run, is not held any more.

        Read before this run binds the Host again, because that puts the hold back.
        """
        if not allocation.get("autoscaling_owned"):
            return
        held = {
            hold["host"]
            for hold in allocation.get("holds") or []
            if hold["purpose"] == "bootstrap"
            and hold["source_id"] == operation["id"]
            and hold["scope"] == "all_claims"
        }
        if any(host["host"] not in held for host in allocation.get("hosts") or []):
            await self.steps.checkpoint(operation, operation["step"], {_HOST_OPENED: True})

    async def _never_had_a_chat(self, operation: dict[str, Any], allocation_id: str) -> bool:
        """Whether the records show that no work ever reached this acquisition's server.

        Its Host is held from all work from before it first registered until this acquisition
        opens it, and nothing else ends that hold. ``_HOST_OPENED`` says whether it ever ended. The
        records must show none of the Host's own work either: no chat, turn, copy or environment
        run may name it.
        """
        if (operation.get("result") or {}).get(_HOST_OPENED):
            return False
        impact = await self.repository.retirement_impact(allocation_id)
        return (
            bool(impact["hosts"])
            and all(
                not host["slots_used"] and not host["retained_groups"] for host in impact["hosts"]
            )
            and set(impact["blocked_reasons"]) <= _UNREAD_REASONS
        )

    async def advance(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
    ) -> None:
        """Let the provider take the next step of a pending server this control plane creates."""
        if (
            observation.state != "pending"
            or allocation.get("mode") != "provision"
            or allocation.get("management_mode") != "manage"
            or operation["kind"] != "acquire"
        ):
            return
        provider = self.commands.registry.get(allocation["provider_id"]).provider
        if not provider.capabilities().can_advance:
            return
        await self.steps.checkpoint(operation, "advancing", {"external_pending": True})

        async def registration() -> NodeRegistration:
            return await self.open_registration(operation, allocation)

        recorded = operation.get("result", {}).get("advance_unconfirmed_at")
        sent = False

        async def before_create() -> None:
            # Saved before the request, so that no lost answer, error or crash can leave a
            # create unrecorded: the next polls must find its result, not repeat it.
            nonlocal sent
            await self.steps.checkpoint(
                operation, "advancing", {"advance_unconfirmed_at": datetime.now(UTC).isoformat()}
            )
            sent = True

        try:
            await provider.advance(
                observation.ref,
                registration=registration if registers_host_keys(allocation) else None,
                unconfirmed_since=datetime.fromisoformat(recorded) if recorded else None,
                before_create=before_create,
            )
        except ProviderError as exc:
            if sent and exc.code != "result_unknown":
                # A definite refusal created nothing, so the next poll may ask again.
                await self.steps.checkpoint(
                    operation, "advancing", drop=("advance_unconfirmed_at",)
                )
            raise

    async def open_registration(
        self, operation: dict[str, Any], allocation: dict[str, Any]
    ) -> NodeRegistration:
        """Mint the one-time token this acquisition's node registers its host keys with."""
        url = compute_config.registration_url()
        if not url:
            raise ProviderError(
                "registration_unavailable",
                "Set the public API address before nodes can register their host keys",
            )
        token = secrets.token_urlsafe(32)
        await self.repository.create_node_registration(
            allocation_id=allocation["id"],
            token_hash=hash_secret(token),
            ttl_seconds=_REGISTRATION_TTL_SECONDS,
            **self.steps.fence(operation),
        )
        return NodeRegistration(url=url, token=SecretStr(token))

    async def registered_node(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        node: dict[str, Any],
        observed: NodeObservation,
    ) -> NodeObservation | None:
        """Return the node with the host key it registered, or None while waiting.

        A registering node is reached over SSH only once its key is pinned.
        """
        connection = observed.connection
        if connection is None or not registers_host_keys(allocation):
            return observed
        pinned = (node.get("connection") or {}).get("host_key")
        if not pinned:
            registration = await self.repository.node_registration(allocation_id=allocation["id"])
            missed = (
                registration is not None
                and not registration.get("registered_at")
                and registration.get("expired")
            )
            retried = any(
                reason.get("code") == REGISTRATION_EXPIRED
                for reason in operation.get("result", {}).get("blocked_reasons") or []
            )
            # An administrator retried after the node missed its window. The node posts the
            # same token at every boot, so the same registration gets another window.
            if (
                missed
                and retried
                and await self.repository.reopen_node_registration(
                    allocation_id=allocation["id"],
                    ttl_seconds=_REGISTRATION_TTL_SECONDS,
                    **self.steps.fence(operation),
                )
            ):
                registration = {**(registration or {}), "expired": False}
            if registration is None or (
                not registration.get("registered_at") and registration.get("expired")
            ):
                raise ProviderError(
                    REGISTRATION_EXPIRED,
                    "The node did not register its SSH host keys in time. Retry to give it "
                    "two more hours, then restart the node; or release the server.",
                )
            if not registration.get("registered_at"):
                await self.steps.wait(
                    operation,
                    "waiting_for_registration",
                    "Waiting for the node to register its SSH host keys.",
                    result={"blocked_reasons": []},
                    retry=15,
                )
                return None
            pinned = _preferred_host_key(registration["host_keys"])
            await self.repository.record_host_key(
                node_id=node["id"], host_key=pinned, **self.steps.fence(operation)
            )
        return observed.model_copy(
            update={"connection": connection.model_copy(update={"host_key": pinned})}
        )

    async def await_placement(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        observation: ResourceObservation,
    ) -> bool:
        """Keep a new experiment off the server until the provider places a node in it.

        CloudLab accepts an experiment before placing it, and fails one it cannot place
        within a minute, with no reason in its API. One that shows neither for the boot
        limit gives way to the next type as well. Until a node is placed only this
        operation holds its identity. True when this run is over.
        """
        if observation.nodes:
            return False
        if observation.state not in {"pending", "unknown", "failed", "terminated"}:
            return False
        if observation.state in {"pending", "unknown"}:
            await self.steps.checkpoint(operation, operation["step"], boot_look(operation, _now()))
        if observation.state in {"failed", "terminated"} or boot_overdue(operation):
            await self.release_unplaced(operation, allocation, observation.ref)
            return True
        node_type = chosen_node_type(observation.ref.config)
        await self.steps.wait(
            operation,
            "awaiting_placement",
            f"Waiting for CloudLab to place a {node_type} node."
            if node_type
            else "Waiting for CloudLab to place the node.",
            result={"external_pending": True, "blocked_reasons": []},
            retry=_PLACEMENT_POLL_SECONDS,
        )
        return True

    async def release_unplaced(
        self, operation: dict[str, Any], allocation: dict[str, Any], ref: ResourceRef
    ) -> None:
        """Delete an experiment the provider failed before placing it; then try the next type.

        Once the provider no longer shows it after a DELETE it is gone. A DELETE
        rejected meanwhile is sent again, after a read that still shows the experiment.
        """
        provider = self.commands.registry.get(allocation["provider_id"]).provider
        gone = operation.get("step") == "releasing_unplaced" and await self._no_longer_shown(
            operation, allocation, provider, ref
        )
        if not gone:
            await self.steps.checkpoint(operation, "releasing_unplaced", {"external_pending": True})
            deleted = await self.reconciler.release.send_delete(
                provider, operation, allocation, ref
            )
            gone = (
                deleted is not None and deleted.state == "terminated"
            ) or await self._no_longer_shown(operation, allocation, provider, ref)
        if not gone:
            raise ProviderError(
                "release_pending",
                "Waiting for CloudLab to delete the experiment it could not place",
                retryable=True,
            )
        now = _now()
        node_type = chosen_node_type(ref.config)
        unplaced = unplaced_types(operation, now)
        if node_type is not None:
            unplaced.append({"node_type": node_type, "at": now.isoformat()})
        await self.steps.checkpoint(
            operation,
            "pending",
            {"external_pending": False, "unplaced_node_types": unplaced},
            drop=("resource_ref", "external_id", "release_evidence"),
        )
        skipped = {entry["node_type"] for entry in unplaced}
        remaining = [
            candidate
            for candidate in (allocation.get("configuration") or {}).get("node_types") or []
            if candidate not in skipped
        ]
        await self.steps.wait(
            operation,
            "pending",
            f"CloudLab could not place a {node_type or 'preferred'} node now: other projects "
            "have reserved its free nodes, or none is free. "
            + (f"Trying {remaining[0]} next." if remaining else "No preferred type is left."),
            result={"blocked_reasons": []},
            retry=_NEXT_TYPE_SECONDS,
        )

    async def _no_longer_shown(
        self,
        operation: dict[str, Any],
        allocation: dict[str, Any],
        provider: ComputeProvider,
        ref: ResourceRef,
    ) -> bool:
        """Whether the provider shows an experiment it never placed as ended, or not at all.

        One that is not shown is looked for afterwards (``ComputeGone``), which may also refuse to
        take it as ended.
        """
        try:
            return (await provider.inspect(ref)).state == "terminated"
        except ProviderError as exc:
            if exc.code != NOT_SHOWN or not await self.reconciler.gone.accept(
                operation, allocation, provider, ref
            ):
                raise
            return True

    async def release_failed_acquisition(
        self, operation: dict[str, Any], allocation: dict[str, Any]
    ) -> None:
        """Delete a resource that was never set up, on which no Host ever took work."""
        if allocation["mode"] != "provision" or allocation.get("management_mode") != "manage":
            return
        provider = self.commands.registry.get(allocation["provider_id"]).provider
        if not provider.capabilities().can_release:
            return
        # The caller's copy predates the identity this acquisition just saved.
        allocation = await self.steps.allocation(allocation["id"])
        ref = self.reconciler.resource_ref(allocation)
        observation = acknowledged_release(operation, ref)
        if observation is None:
            await self.steps.checkpoint(
                operation,
                "releasing_failed",
                {
                    "external_pending": True,
                    # The auto-scaling pool counts the failure from here, once.
                    "server_failed": (operation.get("result") or {}).get("server_failed")
                    or {
                        "at": _now().isoformat(),
                        "reason": self._why_released(operation, allocation),
                    },
                },
            )
            observation = await self.reconciler.release.send_delete(
                provider, operation, allocation, ref
            ) or await self._inspect_deleted(operation, allocation, ref)
        await self.reconciler.save_observation(operation, allocation, observation)
        if observation.state != "terminated":
            raise ProviderError(
                "release_pending",
                "Waiting for the provider to remove the failed resource",
                retryable=True,
            )
        await self.steps.checkpoint(
            operation, "failed_resource_released", {"external_pending": False}
        )

    async def _inspect_deleted(
        self, operation: dict[str, Any], allocation: dict[str, Any], ref: ResourceRef
    ) -> ResourceObservation:
        """Read a failed server after its DELETE; stop with an alert if it is not found.

        Not found does not prove it gone: what the account sees can change. The server keeps its
        place in the auto-scaling pool's maximum until its lease has ended or an administrator
        says that it is gone. One that never had a node ends here instead, and is looked for
        afterwards (``ComputeGone``).
        """
        source = self.commands.registry.get(allocation["provider_id"]).provider
        try:
            return await source.inspect(ref)
        except ProviderError as exc:
            if exc.code != NOT_SHOWN:
                raise
            if await self.reconciler.gone.accept(operation, allocation, source, ref):
                return gone_observation(ref)
            provider = provider_name(allocation.get("provider_id"))
            if not (operation.get("parameters") or {}).get("rotation_operation_id"):
                # The move that asked for a replacement node has its own alert.
                await self.steps.alert(
                    operation,
                    "compute_operation_failing",
                    host=server_name(allocation),
                    reason=f"acquire stopped: {exc.code}. Look for {name_at_provider(allocation)}, "
                    "and delete it if it is still there: it may cost money until then",
                    mark=f"compute_operation_failing:{exc.code}",
                )
            raise ProviderError(
                exc.code,
                f"This server failed. {provider} did not confirm that it deleted it, and does not "
                f"show it now. Look for {name_at_provider(allocation)}, and delete it if it is "
                "still there. Then choose Remove server here and tick that the machine is gone. "
                "Until then, or until its lease ends, it counts as a server.",
                diagnostics=exc.diagnostics,
            ) from None

    async def _submitting(self, operation: dict[str, Any]) -> None:
        """Record, before a create is sent, when it went and that it is unresolved.

        A create in flight when the worker stops is then still counted, so nothing may
        cancel the acquisition as if it never reached the provider.
        """
        count = int((operation.get("result") or {}).get("unresolved_creates") or 0) + 1
        await self.steps.checkpoint(
            operation,
            "acquiring",
            {
                "submitted_at": _now().isoformat(),
                "unresolved_creates": count,
                "external_pending": True,
                **boot_wait_begins(_now()),
            },
        )

    async def _create_refused(self, operation: dict[str, Any]) -> None:
        """Reset the step after a definite refusal, taking back its create's count."""
        count = int((operation.get("result") or {}).get("unresolved_creates") or 0) - 1
        await self.steps.checkpoint(
            operation,
            "pending",
            {"external_pending": count > 0, **({"unresolved_creates": count} if count > 0 else {})},
            drop=() if count > 0 else ("unresolved_creates", "unresolved_names_vary"),
        )

    async def _answered(
        self, operation: dict[str, Any], provider: ComputeProvider, receipt: ProviderReceipt
    ) -> ProviderReceipt:
        """Wait, rather than stop as ``unknown``, when recovery can identify an unanswered create.

        The create may have happened, so the wait still holds the server.
        """
        if (
            receipt.outcome == "unknown"
            and receipt.resource is None
            and provider.capabilities().recovers_unanswered_create
        ):
            await self.steps.checkpoint(operation, "acquiring", {"external_pending": True})
            raise _create_unconfirmed(receipt.diagnostics)
        return receipt

    async def submit_acquisition(
        self, operation: dict[str, Any], allocation: dict[str, Any]
    ) -> ProviderReceipt:
        """Submit the acquisition once; a definite refusal resets the step for a retry."""
        provider = self.commands.registry.get(allocation["provider_id"]).provider
        try:
            request = self.reconciler.acquire_request(allocation)
            unplaced = unplaced_types(operation, _now())
            if unplaced:
                skip = tuple(dict.fromkeys(entry["node_type"] for entry in unplaced))
                preferred = (allocation.get("configuration") or {}).get("node_types") or []
                if picks_node_type(allocation, provider) and set(preferred) <= set(skip):
                    oldest = min(datetime.fromisoformat(entry["at"]) for entry in unplaced)
                    retry_at = oldest + _UNPLACED_TYPE_SKIP
                    raise ProviderError(
                        "capacity_unavailable",
                        "CloudLab could not place any preferred node type in the last hour: "
                        "other projects have reserved their free nodes, or none is free. "
                        f"The first is tried again at {retry_at:%H:%M} UTC.",
                        retryable=True,
                    )
                request = request.model_copy(update={"skip_node_types": skip})
            if registers_host_keys(allocation):
                request = request.model_copy(
                    update={"registration": await self.open_registration(operation, allocation)}
                )
            await self.repository.assert_autoscale_acquire_connections_verified(
                allocation_id=allocation["id"], **self.steps.fence(operation)
            )
        except (ProviderError, ComputeSecretError, ValueError) as exc:
            if isinstance(exc, StorageConflict) and exc.code is ConflictCode.OPERATION_LEASE_LOST:
                raise
            # Nothing has reached the provider yet: safe to release an autoscaling slot.
            await self._create_refused(operation)
            raise
        if request.skip_node_types and not operation["result"].get("unresolved_names_vary"):
            # Its name may be suffixed, so CloudLab would not refuse a second one: such a
            # create is never sent again automatically.
            await self.steps.checkpoint(operation, "acquiring", {"unresolved_names_vary": True})
        try:
            return await provider.acquire(
                request, self.reconciler.operation_intent(operation, allocation)
            )
        except (ProviderError, ComputeSecretError) as exc:
            if isinstance(exc, ProviderError) and exc.diagnostics:
                # The rejection resets the step below: keep where this attempt failed.
                exc.diagnostics["_failure_stage"] = str(operation.get("step") or "unknown")
            if getattr(exc, "code", "credential_unavailable") != "result_unknown":
                # Ambiguous submissions keep the fence.
                await self._create_refused(operation)
            raise

    async def receipt_observation(
        self, operation: dict[str, Any], allocation: dict[str, Any], receipt: ProviderReceipt
    ) -> ResourceObservation | None:
        """Checkpoint the identity a receipt names, then return what the provider shows of it."""
        if receipt.resource is not None:
            await self.steps.checkpoint(
                operation,
                "resource_identified",
                {
                    "resource_ref": receipt.resource.model_dump(mode="json"),
                    "external_id": receipt.resource.external_id,
                    SHOWN_TO: shown_to(allocation, receipt.resource),
                    **provider_receipt_diagnostic_result(receipt, operation),
                },
                # The create is identified, so nothing is unresolved.
                drop=("unresolved_creates", "unresolved_names_vary", "external_pending"),
            )
        if receipt.observation is not None:
            return receipt.observation
        if receipt.resource is not None:
            provider = self.commands.registry.get(allocation["provider_id"]).provider
            return await self._read_new(operation, allocation, provider, receipt.resource)
        if receipt.outcome == "unknown" and receipt.diagnostics:
            raise ProviderError(
                "result_unknown",
                "The provider did not return an identifiable resource",
                diagnostics=receipt.diagnostics,
            )
        return None
