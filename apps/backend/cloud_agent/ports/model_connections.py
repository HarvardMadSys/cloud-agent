"""Port: an owner's own model connections, and the residencies started on them."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime

    from cloud_agent.domain.model_sign_in import ModelAccountClaim


class ModelConnectionRepository(Protocol):
    """Persist model connections per owner.

    Rows are plain dictionaries carrying ``api_key_ciphertext``; encrypting and
    decrypting is the caller's job, and a row is never answered to an owner
    as-is. Every read and write is scoped to ``user_id``: another owner's
    connection reads as missing.
    """

    async def create_model_connection(
        self, *, user_id: str, values: dict[str, Any]
    ) -> dict[str, Any]:
        """Insert a verified connection; raise ``ModelConnectionConflict`` on a taken name.

        ``ModelConnectionModelTaken`` refuses a model that another of the owner's live
        connections has come to list since the save began, here and in
        :meth:`commit_verified_update`. The owner's saves take turns for that.

        ``values["model_checks"]`` maps every model to the verification the
        saving request made; nothing else creates a connection. Each is stamped
        with revision 1, the new row's. Local account admission is checked
        under its row lock through commit, so a successful verification cannot
        outlive a completed revocation: ``ModelConnectionAccessEnded`` refuses a
        revoked or suspended owner.
        """
        ...

    async def list_model_connections(self, *, user_id: str) -> list[dict[str, Any]]:
        """Every connection the owner has not deleted, oldest first."""
        ...

    async def get_model_connection(
        self, *, user_id: str, connection_id: str
    ) -> dict[str, Any] | None:
        """One of the owner's connections, deleted ones included; ``None`` otherwise.

        A tombstone is answered so a turn naming it is refused as deleted rather
        than as never having existed.
        """
        ...

    async def update_model_connection(
        self, *, user_id: str, connection_id: str, changes: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Rename, remove models from, enable or disable a live connection; ``None`` otherwise.

        Only a value that actually differs counts; disabling raises the
        credential revision, and a removed model's verification goes with it.
        A Base URL, a key or an added model is refused (``ValueError`` for the
        field, ``None`` for a model list that is not a subset): those need
        :meth:`commit_verified_update`.
        """
        ...

    async def commit_verified_update(
        self,
        *,
        user_id: str,
        connection_id: str,
        expected: Mapping[str, Any],
        changes: dict[str, Any],
        model_checks: dict[str, dict[str, Any]],
    ) -> dict[str, Any] | None:
        """Apply an edit whose new models or endpoint were verified, if nothing moved meanwhile.

        ``expected`` is the row the verification started from. The update
        lands only while the connection is live and still at that row's
        ``credential_revision``, ``config_revision``, model list and stored
        facts: a rotation, Base URL change, disable, delete or model edit made
        during the verification wins, and ``None`` is answered with nothing
        written. The facts are compared too because a model edit raises no
        revision: removing a model and adding it back, freshly verified,
        restores the list but not the facts, and a late save must not put the
        old ones back.
        A concurrent rename does not conflict, since only ``changes`` are
        written. ``model_checks`` is the whole verified map for the new state;
        a new endpoint raises both revisions and stamps it with the new
        ``config_revision``.
        The local owner's account lock and a fresh admission check also fence
        the commit: ``ModelConnectionAccessEnded`` refuses a local owner whose
        admission was revoked or suspended during verification.
        """
        ...

    async def delete_model_connection(
        self, *, user_id: str, connection_id: str
    ) -> dict[str, Any] | None:
        """Tombstone a connection and erase its key; ``None`` when there was none.

        The row stays as a tombstone for the turns that name it.
        """
        ...

    async def reserve_model_connection_checks(
        self, *, user_id: str, count: int, limit: int, seconds: int
    ) -> bool:
        """Atomically count ``count`` provider calls against the owner's hourly limit, or none.

        Taken before anything dials out, in one transaction under a per-owner
        advisory lock, so two replicas, or two requests on one, cannot both
        take the last slots; a request that is cancelled after this still
        counts. Owner-level: a connection is verified before it exists.
        """
        ...

    async def claim_model_account(
        self, *, user_id: str, handle: str, seconds: int
    ) -> ModelAccountClaim | None:
        """Take the owner's account setup for ``seconds``, or ``None`` while it is taken.

        The claim carries the owner's handle, which stands for them at a
        provider that makes accounts: the first claim stores ``handle``, and
        every later one answers the stored one. A claim already held and not
        yet expired answers ``None``.
        """
        ...

    async def record_model_account(
        self, *, user_id: str, until: datetime, identity_key: str | None, connection_id: str | None
    ) -> None:
        """Keep the provider account and the connection of the claim that ends at ``until``."""
        ...

    async def model_account_identity(self, *, user_id: str) -> str | None:
        """The provider account the owner's handle stands for, where that is known."""
        ...

    async def replace_model_account_key(
        self, *, user_id: str, connection_id: str, base_url: str, api_key_ciphertext: str
    ) -> bool:
        """Give a live connection to ``base_url`` another key of the same provider.

        For a key the provider just issued itself, so nothing is verified and no revision
        rises: a turn that is running goes on, its next request with the new key.
        """
        ...

    async def release_model_account(self, *, user_id: str, until: datetime) -> None:
        """Give back the owner's claim that ends at ``until``, so that the next setup may start.

        A claim with another end is a later setup's, taken after this one
        expired, and stays.
        """
        ...

    async def bind_residency(
        self,
        *,
        user_id: str,
        connection_id: str,
        revision: int,
        thread_id: str,
        generation: int,
    ) -> bool:
        """Record that a residency's process runs on this connection revision.

        Only for a hot, unexpired generation, and only while the connection is
        still the owner's, enabled, and at ``revision``, read under a lock a
        change to the connection waits for: either the change commits first and
        this refuses, or this commits first and the change's
        :meth:`~cloud_agent.storage.repositories.residency.PostgresResidencyRepository.end_stale_residencies`
        finds it.

        A local owner whose access has ended gets no binding, and so no key:
        the statement is the fence, as for establishing the residency itself,
        so a revocation that commits between the two hands the key to nobody.
        """
        ...

    async def operator_connection(self, *, connection_id: str) -> dict[str, Any] | None:
        """A connection the deployment provides, deleted ones included; ``None`` otherwise.

        Not scoped to an owner: it is every admitted owner's.
        """
        ...

    async def operator_context_length(self, *, connection_id: str, model: str) -> int | None:
        """The context size in tokens that a provided model's provider lists, if any."""
        ...

    async def bind_operator_residency(
        self,
        *,
        user_id: str,
        connection_id: str,
        revision: int,
        thread_id: str,
        generation: int,
    ) -> bool:
        """Record that a residency's process runs on this provided connection revision.

        Fenced as :meth:`bind_residency` is. Nothing is kept for scanning: no
        key of the connection ever enters the sandbox.
        """
        ...
