"""An owner's own model connections: adding, editing, checking and deleting them.

The owner names the models, and every one a save adds must work for some agent, or nothing is
written, the key included. Each check of a model, and each listing, takes one of the owner's
hourly checks before a provider is asked.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.models.kept_models import kept_model_offers
from cloud_agent.application.models.model_connection_check import (
    CHECK_MESSAGES,
    CHECKS_PER_HOUR,
    CheckStop,
    discover_models,
)
from cloud_agent.application.models.model_connection_efforts import (
    read_effort_facts,
    refreshed_efforts,
)
from cloud_agent.application.models.model_connection_save import (
    CheckLimitReached,
    VerificationRefused,
    VerificationTimedOut,
    kept_checks,
    plan_edit,
    recheck_model,
    verify_for_save,
)
from cloud_agent.application.models.model_connection_service import (
    ModelConnections,
    RefusalWords,
    Words,
    verification_refused,
    verification_timed_out,
)
from cloud_agent.application.models.model_connections import (
    invalidate_connection,
    model_connection_cipher,
    new_connection_id,
)
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.model_connections import is_connection_id
from cloud_agent_shared.model_connections import MAX_MODELS

if TYPE_CHECKING:
    from cloud_agent.application.models.kept_models import KeptModelOffer
    from cloud_agent.application.models.model_connection_check import ReportProgress
    from cloud_agent.application.models.model_connection_efforts import EffortRead
    from cloud_agent.application.models.model_connection_service import Checks, Row
    from cloud_agent.crypto.credential_cipher import CredentialCipher
    from cloud_agent.storage.assembly import Storage

#: What a verified commit compares besides the connection being live
#: (``commit_verified_update``); a model edit raises no revision, so the list and its facts
#: count too.
_GUARDED_COLUMNS = ("credential_revision", "config_revision", "models", "model_checks")


def _check_limit(message: str) -> Refused:
    return Refused("limited", "model_connection_check_limit", message)


class OwnerModelConnections(ModelConnections):
    """The model connections of one owner."""

    words = RefusalWords(
        disabled=Words(
            "model_connections_disabled", "This deployment has not turned on model connections."
        ),
        unconfigured=Words(
            "model_connections_unconfigured",
            "Model connections need the deployment's credential encryption key.",
        ),
        unreadable_key=Words("model_connections_unconfigured", "The key cannot be read."),
        not_found=Words("model_connection_not_found", "Model connection not found."),
        name_taken=Words(
            "model_connection_name_taken", "You already have a connection named {name}."
        ),
        model_taken=Words(
            "model_connection_model_taken", "{model} is already on your connection {name}."
        ),
        changed=Words(
            "model_connection_changed",
            "The connection changed while this was being saved. Nothing was saved; try again.",
        ),
    )

    def __init__(self, store: Storage, user_id: str) -> None:
        """Read and write the connections of ``user_id`` alone."""
        self._store = store
        self._user_id = user_id

    @staticmethod
    def _new_cipher() -> CredentialCipher:
        return model_connection_cipher()

    async def _rows(self) -> list[Row]:
        return await self._store.model_connections.list_model_connections(user_id=self._user_id)

    async def _row(self, connection_id: str) -> Row | None:
        if not is_connection_id(connection_id):
            return None
        return await self._store.model_connections.get_model_connection(
            user_id=self._user_id, connection_id=connection_id
        )

    async def _insert(self, values: Row) -> Row:
        return await self._store.model_connections.create_model_connection(
            user_id=self._user_id, values=values
        )

    async def _update(self, connection_id: str, changes: Row) -> Row | None:
        return await self._store.model_connections.update_model_connection(
            user_id=self._user_id, connection_id=connection_id, changes=changes
        )

    async def _update_if_unchanged(self, row: Row, changes: Row, checks: Checks) -> Row | None:
        return await self._store.model_connections.commit_verified_update(
            user_id=self._user_id,
            connection_id=row["id"],
            expected=row,
            changes=changes,
            model_checks=checks,
        )

    async def _erase(self, connection_id: str) -> None:
        await self._store.model_connections.delete_model_connection(
            user_id=self._user_id, connection_id=connection_id
        )

    async def _end_older_processes(self, connection_id: str) -> None:
        await invalidate_connection(self._store, user_id=self._user_id, connection_id=connection_id)

    async def create(
        self,
        *,
        name: str,
        base_url: str,
        api_key: str,
        models: list[str],
        report: ReportProgress | None = None,
    ) -> Row:
        """Verify every model, then add the connection; nothing is stored if one fails."""
        cipher = self.cipher()
        await self._refuse_taken_name(name)
        await self._refuse_taken_models(models)
        checks = await self._verified(base_url, api_key, models, report=report)
        return await self._add(
            id=new_connection_id(),
            name=name,
            base_url=base_url,
            models=models,
            model_checks=checks,
            api_key=api_key,
            cipher=cipher,
        )

    async def edit(
        self,
        connection_id: str,
        *,
        requested: dict[str, Any],
        api_key: str | None,
        report: ReportProgress | None = None,
    ) -> Row:
        """Make the changes ``requested`` names, and store ``api_key`` if it is a new one.

        Written only if every model it adds passes and the connection did not change meanwhile.
        """
        row = await self.live(connection_id)
        plan = plan_edit(row, requested=requested, new_key=self._new_key(row, api_key))
        if "base_url" in plan.changes and api_key is None:
            # The saved key never goes to another endpoint. Refused before any check is reserved.
            raise Refused(
                "unprocessable",
                "model_connection_key_required",
                "Enter the API key to save a changed Base URL. Nothing was saved.",
            )
        if "models" in plan.changes:
            added = [model for model in plan.changes["models"] if model not in row["models"]]
            await self._refuse_taken_models(added, other_than=connection_id)
        if plan.verify or plan.changes.get("enabled") is True:
            # Off, nothing may make a connection usable again; disabling, deleting, renaming and
            # removing models still work.
            self.require_enabled()
        if plan.verify:
            if (name := plan.changes.get("name")) is not None:
                await self._refuse_taken_name(name, other_than=connection_id)
            updated = await self._save_verified(
                row,
                plan,
                lambda base_url, key: self._verified(base_url, key, plan.verify, report=report),
            )
        else:
            updated = await self._save_unverified(connection_id, plan.changes)
        await self._end_older_processes(connection_id)
        return updated

    async def add_model(self, connection_id: str, model: str) -> Row:
        """Add one model, verified with the saved key, to the list as it is now."""
        row = await self.live(connection_id)
        if model in row["models"]:
            return row
        self.require_enabled()
        if len(row["models"]) >= MAX_MODELS:
            raise Refused(
                "unprocessable",
                "model_connection_full",
                f"This connection already lists {MAX_MODELS} models. Remove one to add another.",
            )
        plan = plan_edit(row, requested={"models": [*row["models"], model]}, new_key=None)
        await self._refuse_taken_models(plan.verify, other_than=connection_id)
        updated = await self._save_verified(
            row, plan, lambda base_url, key: self._verified(base_url, key, plan.verify)
        )
        await self._end_older_processes(connection_id)
        return updated

    async def _verified(
        self,
        base_url: str,
        api_key: str,
        models: list[str],
        *,
        report: ReportProgress | None = None,
    ) -> Checks:
        """Every model's facts at this endpoint, or the refusal that saves nothing."""
        try:
            return await verify_for_save(
                self._store,
                user_id=self._user_id,
                base_url=base_url,
                api_key=api_key,
                models=models,
                report=report,
            )
        except CheckLimitReached:
            raise _check_limit(
                "Too many verifications in the last hour. Nothing was saved; try again later."
            ) from None
        except VerificationTimedOut:
            raise verification_timed_out(
                "Verification took too long. Nothing was saved; check the Base URL and try again."
            ) from None
        except VerificationRefused as refused:
            raise verification_refused(
                "A model could not be verified for any agent. Nothing was saved.", refused.statuses
            ) from None

    async def recheck(self, connection_id: str, model: str) -> Row:
        """Verify one saved model again, and write what was found if an agent can still use it."""
        row = await self.live(connection_id)
        if model not in row["models"]:
            raise Refused(
                "not_found",
                "model_connection_model_not_listed",
                "That model is not on this connection.",
            )
        try:
            checks = await recheck_model(
                self._store,
                user_id=self._user_id,
                row=row,
                api_key=self.key_of(row),
                model=model,
            )
        except CheckLimitReached:
            raise _check_limit(
                "Too many checks in the last hour. Nothing was changed; try again later."
            ) from None
        except VerificationTimedOut:
            raise verification_timed_out(
                "Verification took too long. Nothing was changed; try again later."
            ) from None
        except VerificationRefused as refused:
            await self._require_unchanged(row)
            raise verification_refused(
                "The model could not be verified for any agent. Nothing was changed.",
                refused.statuses,
            ) from None
        return await self._commit(row, {}, checks)

    async def refresh_efforts(self, connection_id: str) -> tuple[Row, bool]:
        """Read again which reasoning levels the provider declares for the verified models.

        Answers the connection, and whether a listing that could not be read left what it said
        before in place.
        """
        row = await self.live(connection_id)
        current = kept_checks(row, list(row["models"]))
        if not current:
            raise Refused(
                "conflict",
                "model_connection_unverified",
                "No model on this connection is verified; save it again to verify it.",
            )
        await self._reserve_one_check()
        read = await read_effort_facts(
            base_url=row["base_url"], api_key=self.key_of(row), models=list(current)
        )
        refreshed = refreshed_efforts(current, read.facts)
        if refreshed is None:
            # No commit guards this answer, so check what it would have.
            await self._require_unchanged(row)
            raise _nothing_read(read, current)
        return await self._commit(row, {}, refreshed.checks), refreshed.kept_previous

    async def listed_models(
        self, *, base_url: str, api_key: str | None, connection_id: str | None
    ) -> list[str]:
        """The provider's model ids for the form, for one hourly check.

        Without ``api_key`` it uses the key saved with ``connection_id``, only for the exact Base
        URL that is saved with it. Only a failure's category is answered, never what the provider
        sent.
        """
        if api_key is None:
            row = await self.live(str(connection_id))
            if base_url != row["base_url"]:
                raise Refused(
                    "unprocessable",
                    "model_connection_key_required",
                    "Enter the API key to list models at a changed Base URL.",
                )
            api_key = self.key_of(row)
        await self._reserve_one_check()
        try:
            return await discover_models(base_url=base_url, api_key=api_key)
        except CheckStop as stop:
            category = stop.category
        except TimeoutError:
            category = "unreachable"
        raise Refused("unprocessable", f"model_connection_{category}", CHECK_MESSAGES[category])

    async def kept_offers(self) -> list[KeptModelOffer]:
        """The models the sign-in provider keeps for this deployment that the owner could add."""
        return await kept_model_offers(
            await self._rows(),
            key_for=lambda row: str(self._new_cipher().decrypt(str(row["api_key_ciphertext"]))),
        )

    async def _reserve_one_check(self) -> None:
        reserved = await self._store.model_connections.reserve_model_connection_checks(
            user_id=self._user_id, count=1, limit=CHECKS_PER_HOUR, seconds=3600
        )
        if not reserved:
            raise _check_limit("Too many checks in the last hour. Try again later.")

    async def _require_unchanged(self, row: Row) -> None:
        """Refuse as a guarded commit would once the connection moved on from ``row``."""
        live = await self.live(row["id"])
        if any(live[column] != row[column] for column in _GUARDED_COLUMNS):
            raise Refused("conflict", *self.words.changed)


def _nothing_read(read: EffortRead, stored: Checks) -> Refused:
    """Why a refresh that could read neither listing wrote nothing, and what helps.

    "Try again later" only when a listing failed in a way that may pass: each retry spends an
    hourly check.
    """
    if read.key_refused(stored):
        return Refused(
            "unprocessable",
            "model_connection_key_refused",
            "The provider refused this connection's key. Nothing was changed; update the "
            "key to read the reasoning levels again.",
        )
    if read.lasting():
        return Refused(
            "unprocessable",
            "model_connection_listing_unusable",
            "The provider's model list cannot be read at this Base URL. Nothing was "
            "changed; trying again will not help.",
        )
    return Refused(
        "unprocessable",
        "model_connection_listing_unavailable",
        "Could not read the provider's model list. Nothing was changed; try again later.",
    )
