"""Installation snapshot records: matching, build queueing, receipts and cleanup."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    import builtins
    from collections.abc import Iterable, Mapping


class EnvironmentSnapshotRepository(Protocol):
    """The snapshot queries exposed to the API and maintenance."""

    async def enabled(self) -> bool:
        """Whether this deployment stores snapshots at all."""
        ...

    async def snapshot_for_claim(
        self, *, user_id: str, binding_id: str, base_image: str | None
    ) -> dict[str, Any] | None:
        """The newest usable snapshot for a binding on a host with ``base_image``."""
        ...

    async def queue_prebuild(
        self,
        *,
        user_id: str,
        binding_id: str,
        repo: str,
        base_sha: str,
        requested: bool = False,
    ) -> str | None:
        """Queue one build of a binding's installation unless one is pending or failed lately.

        Returns the snapshot id, or ``None`` when nothing was queued: snapshots
        are off, the binding has no setup to snapshot, its environment is
        archived, a build of the same installation is already waiting, or one
        failed recently and the owner did not ask (``requested``) for another.
        """
        ...

    async def capture_target(self, run: Mapping[str, Any], host: str) -> dict[str, Any] | None:
        """What a host that just claimed ``run`` should save, if anything (prebuilds only).

        Only a prebuild saves a snapshot: the one it was queued for, unless
        that was deleted since. A test runs the start and verify scripts with
        runtime values, so its container is never saved; a passing one queues
        a prebuild instead (:meth:`queue_after_test`).
        """
        ...

    async def queue_after_test(self, run_id: str) -> str | None:
        """Queue a prebuild of the installation a test just passed with.

        Nothing is queued when the installation already has a ready snapshot
        of the tested commit. The owner asked for the test, so a recent failed
        build does not hold this one back.
        """
        ...

    async def record_capture(
        self, *, run_id: str, host: str, generation: int, receipt: Mapping[str, Any]
    ) -> bool:
        """Make a building snapshot ready from its own run's host receipt.

        The receipt is checked against what the control plane decided: the
        run, its live lease, the snapshot it builds, and the one object key
        that snapshot may have. A host can only report the snapshot it was
        handed, and only while its run may still report at all: the run row is
        locked with the snapshot, so a cancel or an expired lease cannot slip
        between this check and the snapshot becoming ready. The owner's
        snapshot lock comes first, as for a deletion of the same snapshots;
        for a team environment, every owner's of its snapshots.
        """
        ...

    async def fail_capture(self, *, run_id: str, detail: str) -> None:
        """Mark the snapshot a finished run did not save as failed."""
        ...

    async def record_use(
        self,
        *,
        job_id: str,
        attempt_id: int,
        lease_generation: int,
        snapshot_id: str | None,
        outcome: str,
        base_sha: str | None,
    ) -> bool:
        """Account for a new workspace's snapshot and queue a build when it had none.

        ``base_sha`` is the commit the workspace checked out; a build is queued
        for it, so the next task on that commit finds a snapshot.

        Only the attempt that holds the job's live lease, on a host still
        enrolled, is heard: a worker token names its attempt's fence and
        outlives both its turn and its host, and an invalid report deletes a
        snapshot every workspace of the environment starts from. Any other
        report changes nothing and returns ``False``.
        """
        ...

    async def summaries(
        self, user_id: str, fingerprints: Mapping[str, str | None]
    ) -> dict[str, dict[str, Any] | None]:
        """The latest snapshot of each environment's current installation.

        Each environment is matched with its own fingerprint: a copy installs
        what the original did, so one environment's earlier snapshot can carry
        another's current fingerprint. A team environment's is whichever
        member's built it; a personal one's, the owner's own. ``fingerprints``
        names only environments the caller may use.
        """
        ...

    async def discard(self, user_id: str, environment_id: str, *, team: bool = False) -> int:
        """Delete an environment's snapshots and cancel their pending prebuilds.

        A prebuild is cancelled the way an owner cancels a test: a queued one
        is never claimed, and a running one's host is refused at its next
        report and stops. ``team`` deletes every member's snapshots of a team
        environment; the caller has checked that ``user_id`` may change it.
        """
        ...

    async def maintain(self) -> None:
        """Expire, retire and abandon snapshots.

        Snapshots already due for deletion go first, so a stale one that is
        also expired or unused is deleted now rather than after the grace a
        retired one gets. A queued prebuild whose snapshot is no longer pending
        is failed with it: no claim takes it, so it would otherwise wait for
        good, counted as queued work by the autoscaler.
        """
        ...

    async def deletions(self, host: str, limit: int = 20) -> builtins.list[dict[str, Any]]:
        """Stored objects ``host`` should delete, those waiting longest first.

        Handing one out counts as an attempt and moves it to the back, so
        objects a bucket refuses to delete (the permission is optional) never
        hold back the rest. It also names ``host`` as the one whose
        confirmation closes it (:meth:`confirm_deleted`), and leases it to that
        host for :data:`DELETION_LEASE_S`: another host's pass skips it, so two
        hosts never delete one object at once and the first one's confirmation
        is not voided mid-delete. An object still stored when the lease ends is
        handed out again.
        """
        ...

    async def retired_images(self, snapshot_ids: Iterable[str]) -> builtins.list[dict[str, Any]]:
        """Which of the snapshot images a host holds it should drop.

        The host names the images it has, so each host clears all of its own
        however many snapshots were retired elsewhere. An image this
        deployment has no record of is left alone.
        """
        ...

    async def confirm_deleted(self, snapshot_id: str, host: str) -> bool:
        """Record that ``host``, the one it was handed to, deleted a snapshot's object.

        Only the host the deletion was last handed to may close it: another
        host's word would end the retries while the object stays stored.
        """
        ...
