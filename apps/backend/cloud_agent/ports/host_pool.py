"""Port: the runner-host pool and its enrollment.

Enrollment, heartbeats, status transitions, and the placement pool the
scheduler draws from.

Declared here, beside the code that calls it, so a caller depends on the
operations it needs rather than on the whole persistence surface.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence
    from datetime import datetime
    from uuid import UUID

    from cloud_agent.domain.host_pool import ForceReason
    from cloud_agent.domain.turn_wait import WaitingTurn
    from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy


class HostPoolRepository(Protocol):
    """Port: the runner-host pool and its enrollment."""

    async def autoscaling_observation(
        self,
        *,
        expected_deployment_sha: str,
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
    ) -> dict[str, Any]:
        """Observe new-group demand and capacity without claiming work.

        The queue count deliberately excludes jobs whose thread already owns
        a retained sandbox: another machine cannot serve those turns. Free
        slots include only fresh, enrolled hosts that may create a new group
        under the same durable compute fences as the claim path. Unmatched
        demand is the exact capability/profile matching against those slots;
        once an owned fresh template exists, work that no such template can
        run is omitted from scale-up pressure. No job identifiers or job
        requirements leave this projection. The result also carries raw host
        telemetry for conservative per-host slot sizing; callers must not
        treat a stale sample as evidence for an increase.

        A turn in claim backoff is not in the queue count either: no claim
        hands it out until the backoff ends. ``backoff_new_group_jobs`` counts
        those apart, because the pool is not idle while one waits.

        A sandbox to restore counts once, however many of its chats wait, and not
        against the slots of the host whose container it still names. Restores that
        failed several times in a row are left out of both counts, since they may be
        retried for ever: ``repeated_restores`` counts them, and each host's the ones
        it runs now. They are still unmatched demand when due.

        ``held_sandboxes`` of a host of the pool is whether a turn got as far as a sandbox
        there since the host's server joined the pool: it finished, or its runner reported
        the sandbox's context. A turn that was handed back before that does not count.

        With ``max_running_turns_per_user`` above zero, or while
        ``running_turn_exceptions`` says an account may have a cap of its own,
        each owner's waiting turns count, in either number, only up to the
        places the owner's cap leaves them: another host could not start the
        rest. Places go to the oldest turns first, including those of chats
        with a sandbox that a host could start now. The caller reads the first
        from the ``turns.max_running_per_user`` setting.

        ``fresh_effective_slots`` is what the hosts behind the free slots hold in all,
        used or free: with the free slots it says how much of the pool is taken.
        ``placeable_new_group_jobs`` is how many of the waiting turns and tests those free
        slots hold at once, so how many of them are as good as taken.

        Capacity is the effective claim ceiling (the lower of reported and
        desired slots), after liveness, placement, release and rotation holds,
        deployment attestation and archive-policy gates have all been applied.
        The shared topology lock stabilizes bindings but stays compatible with
        claims; repeatable read keeps a claim committed between the job and
        host queries from combining pre-claim demand with post-claim capacity
        into a state that never existed.
        """
        ...

    async def waits_for_sandbox_storage(
        self, *, job_id: str, user_id: str, expected_deployment_sha: str
    ) -> bool:
        """Whether hosts could run this owner's queued turn, but none that has storage for it.

        That is a turn that ``storage_low`` of :meth:`queue_health` counts, whatever its age.
        """
        ...

    async def waits_for_removed_host(self, *, job_id: str, user_id: str) -> bool:
        """Whether this owner's queued turn can run only on a host that was removed from the pool.

        That is a turn that ``host_removed`` of :meth:`queue_health` counts, whatever its age.
        """
        ...

    async def removed_hosts_waited_for(self, *, queue_alert_after_s: float) -> list[str]:
        """The names of the hosts of the turns that ``host_removed`` of :meth:`queue_health` counts."""
        ...

    async def waiting_turn(
        self, *, job_id: str, expected_deployment_sha: str, max_running_turns_per_user: int
    ) -> WaitingTurn | None:
        """What a claim reads of this turn, in one snapshot; ``None`` for no such turn.

        Of a queued turn also the hosts that could run it: the one it is bound to, or each that
        may take its sandbox. It takes no lock and names no other owner's turn.
        """
        ...

    async def hosts_waited_for(self, *, job_id: str | None = None) -> list[dict[str, Any]]:
        """The hosts that queued turns can only run on, by name; with ``job_id``, that turn's.

        That is the host of the chat's sandbox, or the one that new chats are pinned to. A
        ``cold`` or ``restoring`` sandbox names none, as another host may restore it.
        """
        ...

    async def queue_health(
        self,
        *,
        expected_deployment_sha: str,
        queue_alert_after_s: float,
        max_running_turns_per_user: int = 0,
        running_turn_exceptions: bool = False,
        refusing_hosts: Sequence[str] = (),
    ) -> dict[str, int]:
        """Observe configured queue stalls without claiming or changing jobs.

        Occupied slots are ordinary backpressure. Missing/stale/disabled hosts,
        lost deployment markers and a wrong placement pin are not. Retained
        members use their owner, independent of the pin for new conversations.
        A ``cold`` group lives in its checkpoint instead: any host that
        restores may take it, except the one it left while that one still
        names its container, as the claim's cold branch reads it.
        No user content, job identifiers or credentials leave this projection.

        ``unavailable`` are the waiting turns no host could run even with every
        slot free. Their owner's cap on running turns does not hide them: a
        free place would not start them. Of the others, ``queued`` leaves out
        those whose owner is at their cap, or was within
        ``queue_alert_after_s``: they have not waited that long for a host.

        ``host_removed`` are the waiting turns of chats whose sandbox only a host
        that was removed can run. No other count includes them: they say
        nothing about the pool.

        ``update_outstanding`` are the turns of ``queued`` that can only run on
        one of ``refusing_hosts``, which take none until they are updated,
        without those that ``storage_low`` or ``unavailable`` counts. It is
        absent without such hosts.

        ``queue_alert_after_s`` is how long a turn waits before it counts; the
        caller reads it from the ``queue_alert_after_s`` setting. The two
        arguments about the cap are those of :meth:`autoscaling_observation`.
        """
        ...

    async def issue_enroll_token(
        self, *, token_hash: str, host: str, ttl_seconds: float, issued_by: str | None = None
    ) -> dict[str, Any]:
        """Record a one-time enrollment token by hash and return its expiry.

        Only the hash is stored. An operator who loses the token issues another
        one; nobody — including anyone who can read this table — can recover
        the value that was handed out.

        ``host`` is the name this token may register, and it is stored in
        clear: it is not a secret, it is the authenticated decision the token
        carries. See :meth:`consume_enroll_token`.
        """
        ...

    async def consume_enroll_token(self, *, token_hash: str, host: str) -> bool:
        """Spend an enrollment token, exactly once and only under its own name.

        Single-use is the UPDATE's own ``consumed_at IS NULL`` predicate rather
        than a read followed by a write: two machines booting from the same
        pasted token race here, and only one row update can win.

        **The name is part of the predicate, not a check after the fact.**
        ``register_host`` upserts, so registering under a live host's name
        revokes that host's credential and resets its row to ``enrolling`` —
        one typo during a setup takes a working machine out of the pool. The
        name therefore comes from the token an admin issued rather than from
        the machine presenting it. Because it is a predicate, a mismatch also
        does not *spend* the token: the typo is retried, not re-issued.
        """
        ...

    async def get_host(self, *, host: str) -> dict[str, Any] | None:
        """Return one host row, without its credential hash."""
        ...

    async def register_host(
        self,
        *,
        host: str,
        credential_hash: str,
        enrollment_token_hash: str | None = None,
        capabilities: list[str] | None = None,
        slots_total: int | None = None,
        sandbox_manager_url: str | None = None,
        runner_version: str | None = None,
        labels: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Enrol a machine, or re-enrol one that was rebuilt.

        Starts at ``enrolling``, not ``online``: registration proves somebody
        held a valid enrollment token, not that the machine is up. The first
        heartbeat is what says that, and it is one round trip away.

        Re-enrollment resets ``slots_used`` to the number of attempts actually
        running on this host rather than to zero. A machine that was rebuilt
        mid-job has a stale counter, and zero would over-subscribe it while the
        old attempts are still leased; counting is the only answer that is
        right in both the rebuilt and the merely-re-registered case.

        The upsert is what makes a rebuild possible, and it is also what makes
        a mistyped name destructive — it revokes whatever credential the name
        currently holds. It stays an upsert; what changed is who chooses the
        name. :meth:`consume_enroll_token` will only spend a token under the
        name an admin bound to it, so reaching this method under a live host's
        name is an operator's decision rather than a machine's.

        Re-enrollment also **rotates the capacity epoch and clears the stored
        observation**. A rebuilt machine keeps its name, so nothing else
        distinguishes the new box from the one it replaced; without the
        rotation the admin chart would join the two machines' histories into
        one line that no machine ever drew.

        And it **ends the leases the replaced credential's machine holds**, in
        the same transaction, as revoking a credential does
        (:func:`~cloud_agent.storage._sql.hosts.end_host_leases`). The worker
        tokens and residency credentials of its turns name no machine, and
        the name stays enrolled, so without this the old machine kept its turns
        alive, and minted fresh credentials for them, until each was cancelled.
        Its groups stay bound to the name: the machine that holds it now may
        be the same one, rebuilt in place, and a group it no longer has is
        found missing when it is next used, as after any restart.
        """
        ...

    async def authenticate_host(self, *, host: str, credential_hash: str) -> dict[str, Any] | None:
        """Return the host iff this credential is the one it currently holds.

        Fails closed on every other reading: an unknown host, a revoked
        credential (``credential_hash`` nulled), a superseded one, or a
        disabled row all answer ``None``. Compared in SQL so a revocation that
        commits mid-request is seen by the next call rather than by the next
        restart.
        """
        ...

    async def record_host_heartbeat(
        self,
        *,
        host: str,
        credential_hash: str | None = None,
        capacity: Mapping[str, Any] | None = None,
        capacity_sample_age_ms: int | None = None,
        physical_host: str | None = None,
        slots_total: int | None = None,
        launch_error: str | None = None,
        new_sandbox_error: str | None = None,
        runner_version: str | None = None,
        sandbox_manager_url: str | None = None,
        capabilities: list[str] | None = None,
        sandbox_runtime: str | None = None,
        sandbox_image_digest: str | None = None,
        runtime_versions: dict[str, str] | None = None,
        runtime_versions_available: dict[str, list[str]] | None = None,
        settings_applied: Mapping[str, int | float] | None = None,
        settings_local: Mapping[str, int | float] | None = None,
        sandbox_archive_settings_applied_revision: int | None = None,
        runtime_downloads: Sequence[Mapping[str, Any]] | None = None,
        config_reports: Mapping[str, str] | None = None,
        host_loops: Mapping[str, int | None] | None = None,
    ) -> dict[str, Any] | None:
        """Record a heartbeat, promoting the host to ``online`` when it may.

        ``enrolling → online`` and ``offline → online`` both happen here: a
        machine that comes back after a network partition needs no operator to
        put it back to work. ``draining`` and ``disabled`` deliberately do
        **not** — a heartbeat is the host saying "I am here", not "I should be
        taking work", and letting it re-promote itself would make drain a
        suggestion.

        Returns ``None`` for an unknown host, and for one whose credential is
        no longer the one this request authenticated with. Every field is
        optional and only overwrites when supplied, so a heartbeat that
        carries nothing but liveness does not blank out what enrollment
        declared.

        **The capacity block is written by a second statement, deliberately.**
        Its acceptance conditions are not the heartbeat's: the credential must
        still be the one this request authenticated with, the sample must not
        be one already stored, and an older observation must not overwrite a
        younger one. They are enforced in SQL rather than here because the
        sequence they guard against is a race — credential A authenticates, an
        operator re-enrolls the name under credential B, and A's delayed
        request arrives afterwards. Checking "is this still the right
        credential" outside the write would let exactly that request through.
        That second statement runs in its own savepoint, so a block the
        database refuses costs the host nothing but the block: the liveness
        half of the same call still commits. A third, in a savepoint of its
        own again, keeps an accepted observation in the history the chart
        reads — this request is the only place that sample is known to exist,
        because the row it was just written into holds one observation and the
        next heartbeat replaces it.

        Args:
            host: The authenticated host name.
            credential_hash: Digest the request authenticated with. The
                whole beat — liveness, archive revision, capacity write and
                settings import — is refused unless the row still holds it.
            capacity: The validated, normalized capacity block to store.
            capacity_sample_age_ms: How old the observation was when sent.
            physical_host: Admin grouping label; never an identity.
            slots_total: The concurrency limit this host currently applies.
            launch_error: Why it is not claiming, or ``""`` when nothing is
                wrong. ``None`` is a host that does not report this at all and
                leaves whatever is stored in place, the same way an unreported
                runtime does.
            new_sandbox_error: Why it takes only turns of sandboxes it holds.
                Every beat replaces it: ``None`` and ``""`` both say that it
                takes new sandboxes too.
            runner_version: Runner build the host is running.
            sandbox_manager_url: Address the control plane reaches this host's sandbox manager.
            capabilities: What this host can run.
            sandbox_runtime: Attested container runtime.
            sandbox_image_digest: Digest of the sandbox image it launches.
            runtime_versions: Default CLI version per runtime.
            runtime_versions_available: Every CLI version its image holds.
            settings_applied: The runtime settings the host is applying now.
            settings_local: The host's own values (its environment or the
                defaults), imported once as per-host overrides. Either ``None``
                leaves the report in place.
            sandbox_archive_settings_applied_revision: The archive-policy
                revision the host's sandbox manager confirmed, ``None`` for none.
            runtime_downloads: This host's progress on each agent version it
                was asked to hold, already validated. ``None`` leaves it.
            config_reports: Non-numeric configuration the host says it uses
                now, such as its npm registry. ``None`` leaves the report.
            host_loops: Whole seconds since the last success of each loop of the
                host, ``None`` for a loop without one since its process started.
                Stored as this clock's time less the age. A loop left out keeps
                its time, and so does one with ``None``; without a time, that one
                gets the time of this heartbeat.

        Returns:
            The updated host row, or ``None`` when the host no longer exists
            or no longer holds ``credential_hash``. The row also carries
            ``runner_policy``, what the heartbeat answer needs of the policy
            it read under the shared policy lock (``heartbeat_policy``): the global
            ``host_settings``, the ``sandbox_archive_settings``, the
            ``runtime_download_targets`` and ``runtime_upgrade_waiting``, each
            ``None`` when its stored value does not decode.
        """
        ...

    async def set_host_status(self, *, host: str, status: str, force: bool = False) -> str:
        """Move a host to ``status``, refusing transitions the table forbids.

        Returns ``"ok"``, ``"unknown"``, ``"invalid"`` or ``"fenced"``. The table is consulted
        inside the transaction that writes, on a locked row: checking it in the
        caller means an admin draining a host and the reaper marking it offline
        can both read ``online`` and both write, and the loser's decision is the
        one that sticks.

        Leaving ``draining`` cancels a pending removal: putting a host back to
        work is the operator taking that request back.
        """
        ...

    async def acquire_host_drain_fence(
        self,
        *,
        host: str,
        expected_fence_token: UUID | None,
        expected_fence_epoch: UUID | None,
        fence_token: UUID,
    ) -> tuple[str, str | None, UUID | None]:
        """CAS an expected deployment-drain owner and epoch to ``fence_token``.

        Exact requested-token retries are resolved before the expected owner
        and epoch are compared. The row lock covers observation and mutation.
        ``status_before`` is returned only for ``"ok"``; other outcomes
        are ``"unknown"``, ``"invalid"``, ``"manual"``, ``"stale"``
        and ``"released"``. The epoch is absent only for an unknown host.
        """
        ...

    async def release_host_drain_fence(
        self, *, host: str, fence_token: UUID
    ) -> tuple[str, UUID | None]:
        """Put the exact active drain owner online, retaining its receipt.

        Returns the outcome and current post-update epoch. Outcomes are
        ``"ok"``, ``"unknown"``, ``"invalid"`` or ``"stale"``.
        """
        ...

    async def set_host_slots_desired(
        self, *, host: str, slots: int | None, actor_id: str, admin_ip: str
    ) -> str:
        """Ask a host to run ``slots`` turns at once, or with ``None`` its default; record it.

        Returns ``"ok"``, ``"unknown"`` or ``"autoscaling_managed"``. Nothing
        here starts or stops anything: the host reads the value off its next heartbeat answer,
        serves it as its limit, and reports it back as ``slots_total``. The
        claim honours the lower of the two from the next poll on, so a number
        the host has not confirmed admits nothing extra and a lowered one takes
        effect at once. Turns already running are never touched.

        The value survives heartbeats and re-enrollment on purpose. It is a
        decision about the named machine, and neither the heartbeat's
        ``COALESCE`` nor the registration upsert names this column. Bounds are
        the request schema's business; the column refuses only a non-positive
        size, which is not a size.
        """
        ...

    async def set_runner_host_settings(
        self, *, host: str, changes: Mapping[str, int | None], actor_id: str, admin_ip: str
    ) -> bool:
        """Set or clear runtime settings for one server, over the global values.

        ``changes`` names only the settings to change, and ``None`` clears one
        so the global value, or the built-in default, applies again. Settings it does
        not name keep their values. The host applies the result from its next
        heartbeat answer.

        Like ``slots_desired``, the values survive heartbeats and
        re-enrollment: they are a decision about the named machine. Validation
        is the caller's (``cloud_agent_shared.host_settings``). The row is
        locked for the read-modify-write, so two admins changing different
        settings on the same server both land. A change is recorded in the
        same transaction, with the values it replaced.

        Returns ``False`` for an unknown host.
        """
        ...

    async def remove_host(
        self,
        *,
        host: str,
        force: bool = False,
        reason: ForceReason | None = None,
        allow_unmoved: bool = False,
    ) -> str:
        """Take a host out of the pool, moving its groups out first when they can.

        Returns ``"ok"``, ``"unknown"``, ``"fenced"``, ``"moving_out"``,
        ``"draining"``, ``"no_move_target"``, ``"checkpoints_off"``,
        ``"settings_not_applied"``, ``"cannot_move"``, ``"busy"``, or for a refused
        ``force`` ``"still_reporting"``, ``"not_removing"`` or ``"not_held"``.

        A stopped group its checkpoint covers moves on revocation. When other
        groups can move -- checkpoints work, another host would restore them,
        and each can still stop into a checkpoint (``MOVABLE_GROUP_SQL``) --
        the host moves to ``draining`` and moves out (``"moving_out"``): it
        claims nothing, its idle groups stop into checkpoints and are handed
        over one at a time, and :meth:`finish_host_removals` revokes it once
        none is left and its last turn and environment run have ended. Nothing
        running is interrupted. A host that still runs either moves out whenever it can,
        even with no group to stop yet: a turn restoring a group, or one that
        claimed a covered group before the removal, leaves that group running
        here once it ends, and a covered group is handed over without waiting
        for an environment run.

        A removal that would leave groups bound to the host needs
        ``allow_unmoved``: ``"no_move_target"`` when groups could move but no
        other host is there to take them, also when their checkpoints cover them
        already (no host restores a group it still has the container of, so
        enrolling this one again is no help) or when they left another host and
        this is the last that could restore them; ``"checkpoints_off"`` when
        archives or checkpoints are; ``"settings_not_applied"`` while this host
        still works with older archive settings; ``"cannot_move"`` when some
        never can (``UNMOVABLE_GROUP_SQL``: a stopped group whose checkpoint
        failed, say) or cannot stop now, as on a silent host. With it, whatever
        can move still moves first; then a host still running turns or
        environment runs drains (``"draining"``) and is revoked once they end,
        and an idle one is revoked now. A group that
        stops moving during the move, as when its checkpoint fails, holds the
        removal until the administrator repeats it with ``allow_unmoved``.
        ``"busy"`` is left for the busy host that cannot drain at all.

        ``force`` ends that work now instead of waiting for it — lease expiry
        *is* the recovery path, and the revocation brings it forward to now
        (see ``revoke_host_credentials``): the attempts' worker tokens name no
        host, so a lease left to run would let the removed machine keep
        renewing it. A retained activation cannot be replayed safely after its
        host disappears, so its expiry marks that chat LOST and fails
        already-queued descendants instead. An environment run fails once its
        lease lapses, which only its host's credential renews. Covered stopped
        groups still move.

        ``reason`` says why, and is checked under the host's lock, since the host may
        have changed after the administrator looked: ``"gone"`` needs a host that has
        not reported for ``RECLAIMED_QUIET_SECONDS``, ``"now"`` a removal under way and
        ``"deployment"`` an active drain fence. Without one, either of the first two.

        A removal deletes the enrollment tokens issued for the host's name
        (``cancel_enroll_tokens``), when it is requested and again when the
        host is revoked. Registering upserts and clears a pending removal, so
        a token left over from before would otherwise cancel a waiting
        removal, or enrol a removed machine again. A token issued while the
        removal waits enrols the machine until the removal completes; after
        that, enrolling it again takes a new one.

        Disabling rather than deleting. The row is what
        ``agent_attempts.host_id`` points at, and what an operator reads when
        asking where a job ran; #1158's ``forget`` is still there for the
        machine that is genuinely gone. Removing or forgetting the host row is
        administrative bookkeeping; it is not by itself proof that a retained
        Docker writable layer was deleted.
        """
        ...

    async def finish_host_removals(self) -> list[str]:
        """Revoke every host whose requested removal has no running work left.

        The second half of a deferred :meth:`remove_host`. Each host is
        decided in its own transaction, with the locks taken in the order
        ``remove_host`` takes them, and its count read again under the row
        lock: an attempt the reaper is ending at this moment must either be
        finished first or keep the host for the next pass.

        Each pass then hands on any group of an already revoked host whose
        checkpoint arrived with a beat still in flight at the revocation
        (``release_late_covered_sandboxes``).

        Returns the hosts it revoked.
        """
        ...

    async def reap_offline_hosts(
        self, *, interval_seconds: float, missed_intervals: int
    ) -> list[str]:
        """Mark enrolled hosts that stopped heartbeating as ``offline``.

        Only *enrolled* hosts — ones holding a credential — are candidates.
        A compute node's placeholder row has none until its machine enrolls:
        it is waiting for a machine, not missing heartbeats.

        Silence counts from the last heartbeat or, without one, from the last
        registration, so a machine that registered and then never came up ages
        out of ``enrolling`` too, instead of sitting there looking like it is
        mid-setup forever.

        **``draining`` is not a candidate, and that is the point.** Were it
        one, an operator's drain would undo itself: this pass would move
        ``draining → offline``, and the next heartbeat ``offline → online``,
        because a machine returning from a partition is supposed to come back
        without an operator. A drained host that goes quiet and
        returns would silently rejoin the claim pool — quietly taking work the
        operator had just decided it must not take. Drain is an instruction,
        not an observation, so nothing here overwrites it; ``remove`` is what
        ends a drained host's life.
        A released drain receipt survives too: the next rollout finds its
        predecessor by that token, and the status change rotates the epoch.

        Returns the hosts it changed.
        """
        ...

    async def offline_hosts(self, *, hosts: Collection[str]) -> dict[str, bool]:
        """Those of ``hosts`` that are ``offline`` now, and whether each is silent by plan.

        It is while a move has stopped it to start it on another server, once the provider has
        ended a server that is being released, and once the lease of a server of the auto-scaling
        pool has ended.
        """
        ...

    async def host_for_attempt(self, *, attempt_id: int) -> dict[str, Any] | None:
        """The host row an attempt ran on, or ``None`` when it has none.

        The enrolled host that claimed an attempt is named on it; ``None``
        means that host has since been forgotten (the FK is ``ON DELETE SET
        NULL``), and there is no sandbox manager left to reach for it.
        """
        ...

    async def host_for_job(self, *, job_id: str) -> dict[str, Any] | None:
        """The job's running attempt's host, else its retained thread's durable host."""
        ...

    async def active_runner_host(self) -> str | None:
        """The new-chat placement host, or ``None`` when any may materialize."""
        ...

    async def runner_pool(
        self,
    ) -> tuple[list[dict[str, Any]], str | None, dict[str, str], datetime]:
        """The pool, the pinned host and the version selection, read together.

        One transaction because all three are shown side by side: read
        separately, a switch landing between them renders a page whose list and
        whose header name different hosts, which reads as a bug in the thing
        the operator is using to fix a bug. The version selection is read with
        them for the same reason — a page offering a menu that no longer
        contains the selection it displays is the same failure wearing a
        different hat.

        **Repeatable read, and read-only.** The pool is the page an operator
        reads while changing things, so a claim, a pin and a drain landing
        between the policy read and the host read could produce a list that
        never existed: slots already spent shown against a pin not yet
        switched. One snapshot for all of it removes that class of answer,
        and ``observed_at`` is the database's own instant for the same
        snapshot, so the ages the page renders are measured from the moment the
        data was taken rather than from whenever the client's clock says.

        Returns:
            ``(hosts, active_host, selected_versions, observed_at)``. A host's
            ``slots_used`` is what a claim counts: the slots of its running
            turns and of its environment runs.
        """
        ...

    async def deployment_runner_pool(
        self,
    ) -> tuple[list[dict[str, Any]], str | None, dict[str, str], set[str]]:
        """Read placement policy, hosts, and retained owners for rollout fencing.

        The admin pin governs only chats with no sandbox. A control-plane
        rollout must also know which other hosts still own shared-live Docker
        layers so it can reverse-probe their sandbox managers. Read the policy under a
        shared lock and the owners in the same transaction: a concurrent host
        switch cannot make the snapshot describe two different placement
        policies, and any newly claimed group while this lock is held belongs
        to one of the placement hosts this snapshot already includes.

        ``release_follows_control_plane`` marks a Host the control plane rolls
        forward itself once it runs the new release, so the rollout cannot wait
        for it first: one of a present compute allocation that it manages, or
        that it only observes (an attached SSH server) but installed, which
        its deployment profile naming a commit shows. An observation-only
        import has no such profile and is waited for like any other Host.
        ``is_being_released`` marks a Host whose compute allocation is leaving or gone.
        """
        ...

    async def list_runner_hosts(self) -> list[dict[str, Any]]:
        """Return every host in the pool, the one heard from most recently first."""
        ...

    async def set_runtime_version(
        self, *, runtime: str, version: str | None, actor_id: str, admin_ip: str
    ) -> bool:
        """Choose the CLI version this deployment runs for one runtime, and record it.

        ``version=None`` clears the choice, which returns that runtime to
        whatever its claiming host reports as the image default.

        Returns ``False`` when no host in the pool offers ``version``. Storing a
        selection nothing can serve is not harmless: the claim would fall back
        silently, so the admin page would show a version that never runs — the
        pin's "switching to a typo" failure, one layer along.

        Same lock order as ``set_active_runner_host`` — policy row first, then
        the host rows it is checked against — so the two admin writes and the
        claim's shared read serialize with no cycle to deadlock on.

        A choice made here also replaces that runtime's update, in progress or
        done: the admin picked a version by hand, and an update finishing
        afterwards must not switch new chats away from it. A version an agent
        can download stays a target, so a host that joins later, or lost its
        copy, downloads it too instead of starting new chats on its default.
        Roll back is this call with the version the update replaced, and keeps
        the dependency cutoff that version was first downloaded with.
        """
        ...

    async def runtime_download_targets(self) -> list[dict[str, str]]:
        """What every heartbeat answer tells hosts to hold, per runtime.

        The record's version, and the downloaded version an update replaced.
        Until the update switches new chats, they still use that one: a host
        that joins while the update is downloading, or after it failed, must
        run what every other host runs. After the switch it is what Roll back
        returns to, so rolling back is instant on every host, one that joins
        later included. The switch waits only for the record's own version.
        The version new chats use comes first. Done targets stay, so a host
        that joins later, or restarts on a new sandbox image, downloads and
        checks the version again.

        A selection record, Roll back's included, replaced nothing to hold:
        the version rolled back from stays only where chats still run it.
        """
        ...

    async def request_runtime_upgrade(
        self, *, runtime: str, version: str, requested_by: str
    ) -> dict[str, Any]:
        """Ask every host to download ``version``, replacing any earlier update.

        Asking again for the record's own version is how a failed download is
        retried: only the nonce changes. The dependency cutoff stays, because a
        host that already holds the version keeps the tree it installed, and a
        host retrying must resolve the same one. What Roll back returns to, and
        whether new chats were switched, stay as they were.

        For another version, ``previous_version`` is the selection this
        replaces — what Roll back returns to — or ``None`` for the image
        default, and ``previous_download`` is how that version was downloaded,
        so hosts keep holding it until the switch.
        """
        ...

    async def activate_ready_runtime_upgrades(self) -> list[str]:
        """Switch new chats to each update every online host now holds.

        Called after every heartbeat, so the cheap case — nothing waiting —
        is one unlocked read. "Every online host" is every enrolled host the
        claim would hand a new chat to; with none online, nothing switches,
        because nothing has shown the version runs here.

        Returns the runtimes switched.
        """
        ...

    async def runtime_upgrade_snapshot(
        self,
    ) -> tuple[dict[str, Any], dict[str, str], list[dict[str, Any]]]:
        """Targets, the selection and every host's versions and progress, together.

        One read-only snapshot, so the progress the page shows and the
        selection it shows beside it are the same moment's.
        """
        ...

    async def host_settings(self) -> tuple[int, dict[str, Any]]:
        """The runtime settings set for every server, as stored, and their revision.

        The revision counts every change of a value here or of the server for
        new sandboxes, whoever makes it. The record of each change holds it. A
        change whose record could not be written stands and is counted too, so
        its number is then missing among the records.
        A server's own values win over these, and a setting set nowhere falls
        back to the built-in default. Read through
        ``cloud_agent_shared.host_settings.admin_values``, which drops anything
        a release can no longer apply.
        """
        ...

    async def set_host_settings(
        self, *, changes: Mapping[str, int | None], actor_id: str, admin_ip: str
    ) -> None:
        """Set or clear runtime settings for every server.

        ``changes`` names only the settings to change, and ``None`` clears one.
        Every host applies the result from its next heartbeat answer, except
        where a value set for that server wins. The policy row is locked for
        the read-modify-write, the same first lock every other policy writer
        takes, so this serializes with them and with a concurrent change to
        another setting. A change is recorded in the same transaction, with the
        values it replaced.
        """
        ...

    async def sandbox_archive_settings(self) -> dict[str, Any]:
        """Return the normalized deployment-wide archive policy and its timestamp."""
        ...

    async def sandbox_archive_policy(self) -> SandboxArchivePolicy:
        """The stored archive policy, its access key opened.

        Raises:
            SandboxArchivePolicyError: The stored policy does not parse, or its
                key does not open.
        """
        ...

    async def set_sandbox_archive_settings(
        self,
        *,
        expected_revision: int,
        settings: Mapping[str, Any],
        actor_id: str,
        admin_ip: str,
    ) -> dict[str, Any] | None:
        """Atomically replace the archive policy, or return ``None`` on a stale revision.

        A change is recorded in the same transaction, without the access key's
        secret.

        The bucket is set once. A change raises ``Refused`` (``conflict``,
        ``archive_bucket_locked``) while the bucket holds a checkpoint of a
        group that is not lost and whose deletion has not completed, or an
        environment snapshot that is being built, offered or being deleted.
        """
        ...

    # -- What a host may reach in the archive bucket, read when it asks.

    async def pin_archive_namespace(self, *, host: str, namespace_sha256: str) -> bool:
        """Whether ``namespace_sha256`` is ``host``'s lifecycle namespace, recording a first one.

        The namespace is the SHA-256 digest of the host deployment's Compose
        project name, which is not secret and which hosts may share. The first
        lifecycle request granted after enrollment records the one it names,
        and every later request must name the same, so the host's credential
        is held to that one namespace. It is asked only once a request has
        passed every other check, so a refused request records nothing. What
        keeps a host out of another host's lifecycle archives is
        :meth:`holds_sandbox`. Of two first requests that race, the second
        waits on the row lock, writes nothing, and is answered from what the
        first recorded. Re-enrollment clears it.
        """
        ...

    async def holds_sandbox(self, *, host: str, sandbox_sha256: str, generation: int) -> bool:
        """Whether ``host`` holds the sandbox hashing to ``sandbox_sha256`` at ``generation``.

        A group's host and generation change together when another host
        claims it to restore, so the host that held an earlier generation has
        no group to write for. The group's own index on ``host`` keeps the
        digest comparison to that host's rows.
        """
        ...

    async def restoring_checkpoint(self, *, host: str, key: str, version_id: str | None) -> bool:
        """Whether ``host`` restores a group from the checkpoint at ``key``, under a live lease.

        No version matches nothing: a read is signed only for a recorded version.
        """
        ...

    async def building_snapshot(self, *, host: str, owner_sha256: str, snapshot_id: str) -> bool:
        """Whether ``host`` builds the environment snapshot ``snapshot_id`` under a live lease.

        Writes are signed only while the build could still make the snapshot
        ready. Once its run is cancelled, ends, loses its lease or outlasts
        the longest a run may last, none are, even while the snapshot still
        reads ``building``. An upload the host leaves behind is reaped by the
        bucket's ``AbortIncompleteMultipartUpload`` rule, as for a host that
        vanishes mid-upload.
        """
        ...

    async def usable_snapshot(
        self, *, host: str, snapshot_id: str, key: str, version_id: str | None
    ) -> bool:
        """Whether a live attempt on ``host`` may start from the environment snapshot at ``key``.

        No version matches nothing, as for :meth:`restoring_checkpoint`.
        """
        ...

    async def deleting_snapshot(
        self, *, host: str, snapshot_id: str, key: str, version_id: str | None
    ) -> bool:
        """Whether the deletion of the environment snapshot at ``key`` is leased to ``host``."""
        ...

    async def set_active_runner_host(
        self, *, host: str | None, actor_id: str, admin_ip: str
    ) -> bool:
        """Pin new-chat placement to one host, or unpin with ``None``, and record it.

        Returns ``False`` when ``host`` names a machine the pool does not know,
        or one compute admission does not admit — pinning to one would park
        every chat without a sandbox on a host that may not exist. Existing
        groups remain on their owning hosts.

        Takes the policy lock exclusively *first*, with the policy row, then the
        host row it is about to point at. Every writer here uses that order, and
        the claim holds the policy lock shared, so the paths serialize with no
        cycle to deadlock on:
        a claim past its own read finishes before this commits, one that has
        not reached it waits and then sees this value, and a concurrent removal
        of the host being pinned cannot slip in between the check and the write.
        """
        ...

    async def forget_runner_host(self, *, host: str) -> str:
        """Drop a host and its enrollment tokens from the pool.

        The removed credential and old enrollment tokens cannot restore it;
        registering it again requires a freshly issued admin enrollment token.

        Returns ``"deleted"`` or ``"unknown"``; refuses ``"active"``,
        ``"fenced"``,
        ``"retained_groups_present"``, ``"resource_bound"``,
        ``"active_attempts_present"`` and ``"pending_compute_operations"``.
        A sandbox whose deletion has completed is an audit row: it keeps the
        host name and does not block forgetting. Nor does a ``cold`` group,
        which any restore-capable host may claim; it keeps naming this host as
        the last it ran on until a claim moves it (``HOST_RETAINED_GROUP``).
        A live or stopped group, or one whose deletion failed or is still in
        progress, does block. A disabled attached machine without external
        release capability may be deregistered after dependency checks; this
        never shuts it down.

        The active-host refusal lives here rather than in the caller because
        checking there is a read the switch can outrun: the endpoint sees the
        host idle, an admin pins it, and the delete then removes the row the
        new-chat placement gate is pointing at — silently unpinning that
        policy. Same policy row, same order as the switch, so the two serialize.
        """
        ...
