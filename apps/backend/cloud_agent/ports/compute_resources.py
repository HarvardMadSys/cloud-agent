"""Persistence boundary for durable compute inventory and fenced operations."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection
    from datetime import datetime


@dataclass(frozen=True)
class ComputeSchedulingSnapshot:
    """One inventory snapshot and its independently bounded operation histories."""

    allocations: list[dict[str, Any]]
    operations: dict[str, list[dict[str, Any]]]
    lifecycle_operations: dict[str, list[dict[str, Any]]]
    #: As ``ComputeResourceRepository.taken_as_gone`` returns it, for every server.
    taken_as_gone: list[dict[str, Any]] = field(default_factory=list)
    #: Moves that are blocked and keep a replacement that may hold the last copy of a Host's files.
    kept_moves: list[dict[str, Any]] = field(default_factory=list)
    #: The servers that an ended move left with files of a ``host``: ``id``, ``host`` and ``since``.
    kept_copies: list[dict[str, Any]] = field(default_factory=list)


class ComputeResourceRepository(Protocol):
    """Local state only; no provider calls or plaintext credentials."""

    async def list_deployment_profiles(self) -> list[dict[str, Any]]:
        """List profile metadata without bundles, plaintext inputs or ciphertext."""
        ...

    async def get_deployment_profile(self, profile_id: str) -> dict[str, Any] | None:
        """Read one trusted profile including its bundle and encrypted inputs."""
        ...

    async def save_deployment_profile(
        self,
        *,
        profile_id: str,
        label: str,
        configuration: dict[str, Any],
        source_bundle: bytes,
        source_sha256: str,
        secret_ciphertext: str,
    ) -> dict[str, Any]:
        """Create one profile. A host release may later advance its commit and bundle."""
        ...

    async def advance_host_release(
        self,
        *,
        allocation_id: str,
        previous_sha: str,
        previous_digest: str,
        deployment_sha: str,
        source_sha256: str,
        source_bundle: bytes,
        release_bundle_path: str,
        operation_id: str,
        generation: int,
        worker_id: str,
    ) -> None:
        """Move one release's stored bundles and live snapshots onto a new commit.

        Profiles and allocations that another deployment is already using stay
        on their current bytes. Tunnel credentials and install directories stay.
        An autoscaling route's snapshot moves with its stored profile, and the
        calling allocation must end on the new revision.
        """
        ...

    async def provider_defaults(self, provider_id: str) -> dict[str, Any]:
        """Return the saved non-secret form defaults for one provider."""
        ...

    async def activate_automatic_profiles(
        self,
        *,
        profile_ids: list[str],
        request_id: str,
        request_fingerprint: str,
    ) -> None:
        """Atomically admit provisioned slots while keeping release inputs immutable.

        The saved setup request is marked completed in the same transaction, when it is
        the one these slots belong to.
        """
        ...

    async def sign_in_key(self) -> str | None:
        """The saved SSH key every server signs in with, if one is named."""
        ...

    async def compute_defaults_revision(self) -> int:
        """How often a saved compute default changed: a provider's form, the SSH key, Server setup.

        A change whose record could not be written stands and is counted too.
        Read it before the values: they may be newer than the revision, never older.
        """
        ...

    async def set_sign_in_key(self, connection_id: str, *, actor_id: str, admin_ip: str) -> int:
        """Name the saved SSH key every server signs in with; return the defaults' revision.

        A change raises the revision and is recorded in the same transaction.

        A removal holds the runner policy shared while it checks that nothing
        names the key, so it either finishes first and this refuses, or sees
        the key named here and refuses itself. While autoscaling is on, only a
        verified key is named: its next acquisition would refuse any other, and
        the key it names cannot be edited, so checked, until autoscaling is
        paused. A policy save holds the runner policy shared too, so it either
        sees the key named here or saves first and is seen.
        """
        ...

    async def set_provider_defaults(
        self,
        provider_id: str,
        defaults: dict[str, Any],
        *,
        actor_id: str,
        admin_ip: str,
        expected_revision: int | None = None,
    ) -> int:
        """Replace one provider's defaults without disturbing others; return their revision.

        A change raises the revision and is recorded in the same transaction. With
        ``expected_revision``, it is a conflict to replace one that somebody else changed since.
        """
        ...

    async def compare_setup_request(self, saved: dict[str, Any], *, reviewed_revision: int) -> None:
        """Refuse a request that ``save_setup_request`` would refuse for a change by somebody else.

        The run asks before it signs in to a machine. The save compares again.
        """
        ...

    async def save_setup_request(
        self,
        saved: dict[str, Any],
        *,
        reviewed_revision: int | None = None,
        actor_id: str,
        admin_ip: str,
    ) -> None:
        """Keep Server setup's request, under ``automatic_setup``, as the next run's defaults.

        A changed input raises the defaults' revision and is recorded in the same transaction.
        The id of the run and the commit it installs are no inputs. With ``reviewed_revision``
        it raises ``ConfigurationChanged`` where somebody else changed an input since.

        The request names the control-plane machine's SSH key, and is saved
        only while that key exists. A removal holds the runner policy shared
        (through ``lock_compute_entry``) while it checks that nothing names
        the key, so it either finishes first and this refuses, or sees this
        request. The key is read at the path the removal checks.
        """
        ...

    async def list_connections(self) -> list[dict[str, Any]]:
        """Return metadata only; ciphertext is restricted to trusted get_connection."""
        ...

    async def get_connection(self, connection_id: str) -> dict[str, Any] | None:
        """Read the trusted connection record, including encrypted secret material."""
        ...

    async def save_connection(
        self,
        *,
        connection_id: str,
        name: str,
        provider_id: str,
        configuration: dict[str, Any],
        secret_ciphertext: str,
        masked_summary: str,
        status: str | None = "unverified",
        entered: bool = False,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        """Create or compare-and-swap encrypted connection metadata.

        ``entered`` says that the credential was entered with this save. It is then for the saved
        address, where the provider's address is a setting. ``status`` None leaves what the
        provider last said.
        """
        ...

    async def accounts_to_report(self, connection_ids: Collection[str]) -> list[dict[str, Any]]:
        """The ``id`` and ``name`` of those that need their token for ``address``.

        Each is listed until :meth:`account_reported`, and again after its token was for the
        present address.
        """
        ...

    async def account_reported(self, *, connection_id: str, address: str) -> None:
        """Keep that administrators were told that the account needs its token for ``address``."""
        ...

    async def remove_connection(self, *, connection_id: str, expected_revision: int) -> None:
        """Delete an account or SSH key nothing names, and its encrypted credential with it.

        A server names its accounts until its records are removed, whether or
        not it has ended, and the autoscaling policy names its account
        whether or not it is enabled. Either keeps the account. The fence is
        the one new servers and autoscaling changes take to name an account.
        Server setup's saved request names the control-plane machine's SSH key,
        which a setup that has not finished needs to resume; that keeps the
        key too, and so does naming it as the SSH key every server signs in
        with. Saving either takes the runner policy exclusively, so it waits
        for this check, and this check for it.
        """
        ...

    async def remove_deployment_profile(
        self, *, profile_id: str, expected_revision: int
    ) -> dict[str, Any]:
        """Delete a setup nothing uses or may still deploy from; return its metadata.

        A server's snapshot names the stored setup rather than holding its
        bundle, inputs and keys, so nothing deploys from a removed setup
        again. A server keeps its setup until it has ended and no acquisition,
        upgrade or rotation of it is in flight (the deploys
        ``advance_host_release`` waits for). A setup the saved automatic
        setup request is still preparing stays until that run activates it or
        a new request replaces it. The fence is the one that admits a server
        or an autoscaling reservation to a setup, so none can take it
        meanwhile.
        """
        ...

    async def reject_connection(self, *, connection_id: str, revision: int) -> bool:
        """Record that the provider refused the credential saved at ``revision``.

        This is an observation, not an edit, so the revision stays: an
        administrator already replacing the credential saves without a
        conflict, and a credential saved since (a newer revision) is never
        marked by its predecessor's failure.
        """
        ...

    async def accept_connection(self, *, connection_id: str, revision: int) -> bool:
        """Record that the provider accepted the rejected credential saved at ``revision``.

        The refusal was passing (during a portal outage, for example), so the
        account is verified again. Like a refusal this keeps the revision, and
        only a rejected credential changes: an unverified one still waits for
        its own check.
        """
        ...

    async def create_allocation_operation(
        self,
        *,
        request_id: str,
        fingerprint: str,
        kind: str,
        allocation: dict[str, Any],
        parameters: dict[str, Any],
        requested_by: str | None,
    ) -> dict[str, Any]:
        """Atomically persist resource identity and its first operation intent."""
        ...

    async def create_operation(
        self,
        *,
        request_id: str,
        fingerprint: str,
        kind: str,
        allocation_id: str | None,
        parameters: dict[str, Any],
        requested_by: str | None,
    ) -> dict[str, Any]:
        """Persist an idempotent operation with immutable execution parameters."""
        ...

    async def get_allocation(self, allocation_id: str) -> dict[str, Any] | None:
        """Read one allocation and its stable node and Host bindings."""
        ...

    async def record_allocation_gone(
        self, *, allocation_id: str, expected_revision: int, quiet_seconds: int
    ) -> int | None:
        """Record an administrator's statement that a server's machine is gone.

        Nothing asks the provider: this is for a machine its provider cannot
        confirm gone, because it now refuses the account's credential, say.
        The server ends as a provider's terminal answer ends it
        (``observe_allocation``): a stopped group its checkpoint covers goes
        cold, and the reconciler's reclaim marks the rest lost
        (``lose_reclaimed_groups``). Its operations that are not running are
        cancelled, so nothing calls the provider for it again, and a node that
        has not registered yet never can. An ended server is never reopened
        (``terminal_proof_stands``).

        A server that was never created has no machine. Its records wait for the
        ``discard`` that frees what its acquisition set aside, which may never
        succeed. That one is cancelled, and nothing else of the server changes:
        a public IP or a lease may stay allocated at the provider.

        Refused, changing nothing, while a Host of the server reported within
        ``quiet_seconds`` or something else still uses it.
        Returns the server's revision, or ``None`` when it had already ended and
        no ``discard`` was left to cancel.
        """
        ...

    async def remove_allocation(self, *, allocation_id: str, expected_revision: int) -> None:
        """Forget an unused server and its inventory after rechecking dependencies.

        This performs no provider or filesystem action. A releasable resource
        must already be confirmed absent; an acquisition that never submitted
        and a disabled attached machine can instead be deregistered locally.
        User jobs and deleted sandbox audit rows survive the inventory cleanup,
        and so do ``cold`` groups, which no longer need the machine: any
        restore-capable host may claim them (``HOST_RETAINED_GROUP``). Once the
        provider confirms the machine gone, ``lost`` groups survive it too
        (``GONE_MACHINE_RETAINED_GROUP``).
        """
        ...

    async def list_allocations(self) -> list[dict[str, Any]]:
        """Read all managed inventory from one local snapshot."""
        ...

    async def scheduling_inventory(self) -> ComputeSchedulingSnapshot:
        """Read allocations and both operation histories from one consistent snapshot.

        The histories hold no ended inspection.
        """
        ...

    async def server_inventory(self) -> dict[str, Any]:
        """Read global placement and resource/Host distribution in one snapshot."""
        ...

    async def get_cloudlab_autoscaling(self) -> dict[str, Any]:
        """Read the singleton policy, fenced runtime, owned members and reservations."""
        ...

    async def update_cloudlab_autoscaling(
        self,
        *,
        expected_revision: int,
        policy: dict[str, Any],
        profile_snapshots: dict[str, dict[str, Any]],
        actor_id: str,
        admin_ip: str,
    ) -> dict[str, Any]:
        """Compare-and-swap policy and its profile reservations atomically, and record it."""
        ...

    async def retry_autoscaling(self, *, actor_id: str, admin_ip: str) -> dict[str, Any]:
        """Let the pool add servers again after it stopped or waited because of failures.

        Raises:
            StorageConflict: The pool is off, or none of its servers failed.
        """
        ...

    async def list_reserved_deployment_profiles(self) -> list[str]:
        """List profile IDs reserved from administrator-created allocations."""
        ...

    async def create_autoscale_allocation_operation(
        self,
        *,
        expected_revision: int,
        expected_generation: int,
        request_id: str,
        fingerprint: str,
        name: str,
        parameters: dict[str, Any],
        requested_by: str | None,
        decision: dict[str, Any],
        cooldown_seconds: int,
    ) -> dict[str, Any]:
        """Reserve one free policy profile and queue its acquire, as the saved policy describes it."""
        ...

    async def assert_autoscale_acquire_connections_verified(
        self,
        *,
        allocation_id: str,
        operation_id: str,
        generation: int,
        worker_id: str,
    ) -> None:
        """Fence the final credential-health check before an owned provider acquire."""
        ...

    async def queue_autoscale_retire(
        self,
        *,
        expected_revision: int,
        expected_generation: int,
        allocation_id: str,
        request_id: str,
        fingerprint: str,
        parameters: dict[str, Any],
        requested_by: str | None,
        decision: dict[str, Any],
        cooldown_seconds: int,
    ) -> dict[str, Any]:
        """Queue retirement only for an owned allocation and advance runtime fencing."""
        ...

    async def update_cloudlab_autoscaling_runtime(
        self,
        *,
        expected_generation: int,
        runtime: dict[str, Any],
    ) -> dict[str, Any]:
        """Compare-and-swap hysteresis, observations and a non-action decision."""
        ...

    async def record_observation_error(
        self,
        *,
        allocation_id: str,
        message: str,
        operation_id: str | None = None,
        generation: int | None = None,
        worker_id: str | None = None,
    ) -> None:
        """A read failure preserves the last measured deadline and its age."""
        ...

    async def record_inventory(
        self,
        *,
        allocation_id: str,
        hosts: list[str],
        verified_node_ids: list[str] | None = None,
        operation_id: str,
        generation: int,
        worker_id: str,
    ) -> bool:
        """Accept a trusted sandbox manager scan only against the exact fenced topology.

        Retirement closes bindings first. A scan must cover every node and its
        Host execution environments; an unbound node is unknown, never empty.
        """
        ...

    async def get_operation(self, operation_id: str) -> dict[str, Any] | None:
        """Read the durable state and recovery receipt of one operation."""
        ...

    async def list_operations(
        self,
        *,
        allocation_id: str | None = None,
        request_id: str | None = None,
        kinds: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Find recent operation state, including recovery by request ID.

        Newest first: the 200 newest matches, every match not yet settled
        however old, every failed or blocked acquisition of a server not
        confirmed gone, the newest renewal of each such server whatever came of
        it, and what failed or was blocked last of each other kind on it, except
        an inspection, until an update or a replacement of it succeeds later. A
        renewal that stopped before such a success is listed with that success,
        which says that nobody has to act on it.

        Each live server is inspected every few minutes, so newer rows soon push
        an acquisition out of the window. One whose outcome is unknown holds its
        server until an administrator adopts or retries it, and one that stopped
        past its first step holds it until a retry or "Nothing was created"
        settles it; the Servers page reaches either only through this listing. A
        renewal that was refused leaves the server to end with its lease, and
        the server's page says when its lease was last asked for. A server has
        one acquisition and a few kinds of operation, so this stays small,
        unlike its stream of inspections.
        """
        ...

    async def update_policy(
        self,
        *,
        allocation_id: str,
        expected_revision: int,
        policy: dict[str, Any],
        management_mode: str | None = None,
        actor_id: str,
        admin_ip: str,
    ) -> dict[str, Any]:
        """Compare-and-swap policy without bypassing a committed release."""
        ...

    async def observe_allocation(
        self,
        *,
        allocation_id: str,
        observation: dict[str, Any],
        operation_id: str | None = None,
        generation: int | None = None,
        worker_id: str | None = None,
    ) -> dict[str, Any]:
        """Save a fenced observation, keeping any terminal proof.

        A known deadline is kept when renewal is unknown.
        """
        ...

    async def create_node_registration(
        self,
        *,
        allocation_id: str,
        token_hash: str,
        ttl_seconds: float,
        operation_id: str,
        generation: int,
        worker_id: str,
    ) -> dict[str, Any]:
        """Open the one registration a new node may complete; only the hash is kept."""
        ...

    async def complete_node_registration(self, *, token_hash: str, host_keys: list[str]) -> str:
        """Record a node's host keys once: registered, replayed, conflict or invalid.

        Only the newest registration of a live allocation is open. The same
        keys again get the same answer; a different set is never swapped in.
        """
        ...

    async def node_registration(self, *, allocation_id: str) -> dict[str, Any] | None:
        """Read the newest registration of an allocation, without its token."""
        ...

    async def reopen_node_registration(
        self,
        *,
        allocation_id: str,
        ttl_seconds: float,
        operation_id: str,
        generation: int,
        worker_id: str,
    ) -> bool:
        """Give an allocation's newest, never-completed registration another window.

        The node received its one token when it was created, so only that
        token's validity moves. A completed or superseded registration, or one
        of a retiring allocation, is never reopened.
        """
        ...

    async def record_host_key(
        self,
        *,
        node_id: str,
        host_key: str,
        operation_id: str,
        generation: int,
        worker_id: str,
    ) -> None:
        """Pin the host key a node registered, for this exact node instance only."""
        ...

    async def taken_as_gone(self, allocation_id: str) -> list[dict[str, Any]]:
        """What this server's operations took as gone without proof and still look for.

        One row, or none: ``entries`` is the newest record of each resource, and ``looking`` says whether a look
        for them has not ended.
        """
        ...

    async def claim_operation(
        self, *, worker_id: str, kinds: tuple[str, ...] | None = None
    ) -> dict[str, Any] | None:
        """Claim one allocation at a time, recovering an expired call before newer intents.

        An expired call retains its step/result for query recovery. The lease
        cannot cancel a remote request; adapters must never blindly replay it.
        A waiting extension may coexist with recovery rotation: it only changes
        the old resource's deadline, and no local provider call is still running.
        Other mutations, especially retirement, still wait for confirmation.

        Once an allocation's release is committed, only that release, its reads,
        a discard and the cleanup of a move whose Host already runs on the
        replacement are claimed.

        ``kinds`` limits what this worker claims, not what holds an operation
        back: an allocation's unsettled operation of any kind still does. Such a
        worker may take an operation before an older queued one of its allocation.
        """
        ...

    async def renew_operation_lease(
        self, *, operation_id: str, generation: int, worker_id: str
    ) -> bool:
        """Extend only the still-current worker lease."""
        ...

    async def checkpoint_operation(
        self,
        *,
        operation_id: str,
        generation: int,
        worker_id: str,
        step: str,
        result: dict[str, Any] | None = None,
        drop: tuple[str, ...] = (),
    ) -> bool:
        """Merge a durable step receipt without releasing the external-call lease.

        ``drop`` names result keys to remove first, as if never written: checks
        that ask whether a key exists then see it absent, not null.
        """
        ...

    async def finish_operation(
        self,
        *,
        operation_id: str,
        generation: int,
        worker_id: str,
        state: str,
        step: str,
        message: str | None = None,
        result: dict[str, Any] | None = None,
        retry_after_seconds: float | None = None,
    ) -> bool:
        """Commit a fenced result and relinquish the external-call lease."""
        ...

    async def prepare_bootstrap_binding(
        self,
        *,
        node_id: str,
        host: str,
        operation_id: str,
        generation: int | None = None,
        worker_id: str | None = None,
    ) -> dict[str, Any]:
        """Bind before token issuance; no runner-supplied cloud identity is trusted."""
        ...

    async def clear_bootstrap_hold(
        self,
        *,
        node_id: str,
        host: str,
        operation_id: str,
        generation: int | None = None,
        worker_id: str | None = None,
    ) -> bool:
        """Open an exact ready binding without clearing other restrictions.

        Also ends every enrollment token issued for the Host so far, spent or not:
        one left over from its setup could replace a Host that works.
        """
        ...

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
        """Fence an owned Host's slot target and its all-claims admission hold.

        Recheck exact policy/runtime, binding, readiness and capacity sample.
        Refusals keep the sizing hold closed. While the pool is off the hold is
        only ever removed, never taken.
        """
        ...

    async def set_admission_hold(
        self,
        *,
        allocation_id: str,
        purpose: str,
        source_id: str,
        scope: str | None,
        operation_id: str | None = None,
        generation: int | None = None,
        worker_id: str | None = None,
    ) -> None:
        """Controller-owned restrictions never mutate Host status or sibling holds."""
        ...

    async def set_move_out_hold(
        self,
        *,
        allocation_id: str,
        due: bool,
        operation_id: str | None = None,
        generation: int | None = None,
        worker_id: str | None = None,
    ) -> bool:
        """Set or clear this allocation's ``move_out`` hold; return whether it holds.

        Inside its window (``due``) the Host holds every claim only while its
        groups can actually move: checkpoints are on and its Hosts capture
        them, and another Host would claim the groups now, by the claim's own
        admission rule. A started move continues without a target; it stops
        if checkpoints stop. The check and the write share one exclusive
        topology fence, so two Hosts entering their windows together cannot
        each count on the other and both stop taking work.
        """
        ...

    async def unmoved_groups(self, *, allocation_id: str) -> int:
        """Count the groups still held only by this allocation's Hosts."""
        ...

    async def move_out_report(self, *, allocation_id: str) -> dict[str, Any]:
        """Whether this allocation's groups are moving out, why not, and what stays.

        ``moving`` is whether its ``move_out`` hold is in place, ``blocker`` the
        reason code a move could not start or continue with now (``None`` when
        it can), ``unmoved`` the groups still held only by its Hosts, and
        ``unmovable`` those that will stay whatever happens: no checkpoint
        covers them, or their image cannot be pulled elsewhere.
        """
        ...

    async def lose_reclaimed_groups(self, *, allocation_id: str, quiet_seconds: int) -> list[str]:
        """Mark LOST each group that went with a machine its provider reclaimed.

        Once the provider confirms the allocation ``terminated``, its disk is
        gone, and with it the only Docker copy of every group its Hosts still
        hold. A stopped group its checkpoint covers goes ``cold`` instead, so
        that another Host can restore it: most did when the end was observed
        (``observe_allocation``), and one whose checkpoint was recorded after
        that does here. The rest can never continue. Leaving them bound to the
        Host would queue their chats' messages forever and keep the Host from
        being removed, so each becomes ``lost`` as a confirmed Docker data loss
        does, and its queued turns fail with a reason.

        No group is marked lost while its Host beat within ``quiet_seconds`` or
        it has a turn, claim or Fork in flight; the attempt reaper settles
        those first, and a later pass takes the group. Returns the groups
        marked lost.
        """
        ...

    async def authorize_superseded_removals(
        self, *, host: str, containers: list[dict[str, Any]], operation_id: str
    ) -> list[dict[str, Any]]:
        """Record which containers ``host`` reports its moved groups left behind.

        See :func:`~cloud_agent.storage._sql.hosts.authorize_superseded_removals`.
        """
        ...

    async def authorize_erased_removals(
        self, *, host: str, containers: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Record that ``host`` is to remove these containers of closed accounts' sandboxes.

        Of ``containers``, those :data:`~cloud_agent.storage._sql.hosts.ERASED_COPY_SQL` allows,
        with the ``request_id`` to send. A repeat answers the same ones.
        """
        ...

    async def record_superseded_removal(self, *, request_id: str) -> None:
        """Record that the Host confirmed an authorized removal."""
        ...

    async def superseded_removals(self, *, hosts: list[str]) -> int:
        """Count the confirmed removals of containers left behind on ``hosts``."""
        ...

    async def recorded_host_state(self, *, host: str) -> dict[str, Any]:
        """The receipts ``host`` keeps on disk that the control plane recorded.

        Each sandbox's latest checkpoint captured there, each confirmed
        removal of a container left behind there, each finished deletion of a
        sandbox there, and each request for one that ended without success. Also
        each deleted sandbox that was once there, and each erased one, wherever
        it was. See ``RecordedHostState``.
        """
        ...

    async def running_attempts(self, *, host: str) -> int:
        """Count the turns a Host is executing now."""
        ...

    async def work_beside_turns(self, *, host: str) -> int:
        """Count what else a stop of ``host`` would cut off now.

        Environment runs, sign-ins before a task, and Forks being made in its sandboxes. One
        whose lease has lapsed does not count.
        """
        ...

    async def recorded_containers(self, *, host: str) -> set[str]:
        """The ids of the containers of undeleted sandboxes that only this Host holds.

        Those of sandboxes recorded as lost are among them.
        """
        ...

    async def undeleted_sandboxes(self, sandbox_ids: Collection[str]) -> set[str]:
        """Those of ``sandbox_ids`` that are not deleted, also while a deletion is under way."""
        ...

    async def create_rotation_candidate(
        self,
        *,
        source_allocation_id: str,
        allocation: dict[str, Any],
        request_id: str,
        fingerprint: str,
        parameters: dict[str, Any],
        operation_id: str,
        generation: int,
        worker_id: str,
    ) -> dict[str, Any]:
        """Persist a replacement node's allocation and its staging acquisition together.

        Only the rotation of a live allocation whose node runs the named Host
        may create one. The replacement carries the Host identity it will take
        over and never shares a deployment profile with a live allocation.
        """
        ...

    async def abandon_candidate(
        self,
        *,
        allocation_id: str,
        request_id: str,
        fingerprint: str,
        operation_id: str,
        generation: int,
        worker_id: str,
        refused_acquisition_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Stop a replacement node's pending work and queue its release.

        Returns the release operation, or None while the candidate's own work is
        executing or its outcome is unknown and it cannot be stopped safely.
        Naming ``refused_acquisition_id`` stops it only while that acquisition,
        locked and read in the same transaction, still shows a capacity refusal
        that created nothing. The move's ``last_copy``, if it names this node, is
        dropped with it.
        """
        ...

    async def commit_candidate_release(
        self, *, allocation_id: str, operation_id: str, generation: int, worker_id: str
    ) -> dict[str, Any]:
        """Commit the release of a replacement node that never took its Host over.

        It holds only a copy of a Host that still runs elsewhere, so release
        needs no retained-state inventory — but only while no Host is bound to
        its nodes. Once a Host is bound, the normal guarded retirement applies.
        """
        ...

    async def set_rotation_hold(
        self,
        *,
        host: str,
        allocation_id: str,
        source_id: str,
        scope: str | None,
        operation_id: str,
        generation: int,
        worker_id: str,
    ) -> None:
        """Pause, or with no scope resume, claims on a Host while it changes machine.

        Keyed by the Host name: the hold moves with the Host between allocations.
        Resuming also ends every enrollment token issued for the Host so far.
        """
        ...

    async def rebind_slot_host(
        self,
        *,
        host: str,
        from_node_id: str,
        to_node_id: str,
        operation_id: str,
        generation: int,
        worker_id: str,
    ) -> None:
        """Hand a Host name from one node to the node that now holds its state.

        The one deliberate exception to "a Host name never changes node": the
        caller copied the Host's complete container state to the target and
        keeps claims paused. Only a rotation's own successor (or, to roll back,
        its predecessor) may take the name. The previous node's lease, identity
        and bootstrap holds stop applying; the rotation hold follows the Host.
        """
        ...

    async def begin_retirement(
        self,
        *,
        allocation_id: str,
        operation_id: str,
        generation: int | None = None,
        worker_id: str | None = None,
    ) -> dict[str, Any]:
        """Close new dependencies before observing retirement blockers."""
        ...

    async def retirement_impact(self, allocation_id: str) -> dict[str, Any]:
        """Read the complete allocation scope and retained-state blockers."""
        ...

    async def commit_release(
        self, *, allocation_id: str, operation_id: str, generation: int, worker_id: str
    ) -> dict[str, Any]:
        """Commit release after atomic dependency checks, or settle one already gone upstream."""
        ...

    async def copied_replacement(self, operation_id: str) -> str | None:
        """The replacement of this move that may hold files of its Host and is not given up."""
        ...

    async def record_last_copy(self, operation_id: str, *, candidate_id: str, reason: str) -> bool:
        """Save what a cancel of this move has to acknowledge; False while a worker runs it.

        It stays until the old server shows its files: a heartbeat of its Host is not enough.
        """
        ...

    async def cancel_operation(
        self,
        operation_id: str,
        *,
        acknowledged_reason: str | None = None,
        source_shows_files: bool | None = None,
    ) -> dict[str, Any]:
        """Cancel a safe pre-submit acquisition, retirement or rotation intent.

        A retirement can be cancelled until it stops its runners, and only its own
        restriction is removed. A rotation can be cancelled until the old node
        stops: its claim pause is lifted and its replacement node, if any, is
        queued for release. Once the old server has ended, a rotation can be
        cancelled only after it stopped to say what its replacement holds. When
        it stopped because that may be the last copy of the Host's files,
        ``acknowledged_reason`` must be the code of that reason.
        ``source_shows_files`` is what the old server has just answered. When it is
        False, any copy needs a reason; when nobody asked, a removed Host's does. Once the old
        server is released as well, its replacement stays as a server of its
        own. A cancelled acquisition also queues a discard, to free what the
        provider set aside for it.
        """
        ...

    async def resolve_acquisition(self, *, operation_id: str, external_id: str) -> dict[str, Any]:
        """Record explicit administrator identification of an unknown acquisition.

        This never asserts ownership or success. The same operation resumes
        through provider inspection and scope validation before any deployment.
        """
        ...

    async def confirm_acquisition_absent(self, *, operation_id: str) -> dict[str, Any]:
        """Close an acquisition an administrator confirmed created nothing.

        Nothing here asks the provider: the administrator checked its portal,
        and ``acquisition_absence_confirmable`` names the acquisitions whose
        records cannot contradict them. A node that registered can, since only
        a created machine runs one. The operation is cancelled, so nothing
        retries it into a new request, and the allocation becomes absent,
        which lets its records be removed. A discard operation is queued to
        free what the provider set aside for the acquisition.
        """
        ...

    async def retry_operation(self, operation_id: str) -> dict[str, Any]:
        """Resume an operation from its durable step and original parameters."""
        ...
