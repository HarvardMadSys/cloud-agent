"""The model connections the deployment provides: adding, editing, refreshing and deleting them.

The models are what the provider lists for the key, with the prices it gives, so an administrator
names none. A save is refused only when no model it adds works for some agent. No hourly limit
applies: only administrators ask.

What a save answers never holds the plaintext key: the audit trail is written from it.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent.application.models.model_connection_check import (
    CHECK_MESSAGES,
    CheckStop,
    discover_listing,
)
from cloud_agent.application.models.model_connection_save import (
    VerificationRefused,
    VerificationTimedOut,
    plan_edit,
    repeated_checks,
    unfinished_models,
    verify_endpoint,
)
from cloud_agent.application.models.model_connection_service import (
    ModelConnections,
    RefusalWords,
    Words,
    verification_refused,
    verification_timed_out,
)
from cloud_agent.application.models.model_connection_status import verification_status
from cloud_agent.application.models.model_connections import operator_connection_cipher
from cloud_agent.application.models.operator_models import (
    invalidate_operator_connection,
    new_operator_connection_id,
)
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.operator_models import listed_prices, model_notes
from cloud_agent_shared.model_connections import MAX_MODELS, is_operator_connection_id

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.application.models.model_connection_check import ListedModel
    from cloud_agent.application.models.model_connection_save import EditPlan
    from cloud_agent.application.models.model_connection_service import Checks, Row
    from cloud_agent.crypto.credential_cipher import CredentialCipher
    from cloud_agent.storage.assembly import Storage

#: How long a listing is read for a request that may verify its models next: with
#: ``SILENT_TIMEOUT_S``, less than proxies commonly wait for an answer.
_LISTING_TIMEOUT_S = 15.0


@dataclass(frozen=True)
class SavedEdit:
    """The connection an edit left, and what the edit changed."""

    row: dict[str, Any]
    #: The columns that differ from before, except the key.
    changes: dict[str, Any]
    key_rotated: bool


class OperatorModelConnections(ModelConnections):
    """The model connections that the deployment provides."""

    words = RefusalWords(
        disabled=Words(
            "model_connections_disabled", "This deployment has model connections switched off."
        ),
        unconfigured=Words(
            "operator_model_connections_unconfigured",
            "Provided models need the deployment's settings encryption key.",
        ),
        unreadable_key=Words(
            "operator_model_connections_unconfigured", "The stored key cannot be read."
        ),
        not_found=Words(
            "operator_model_connection_not_found", "Provided model connection not found."
        ),
        name_taken=Words(
            "operator_model_connection_name_taken",
            "A provided connection is already named {name}.",
        ),
        model_taken=Words("operator_model_model_taken", "{model} is already provided by {name}."),
        changed=Words(
            "operator_model_connection_changed",
            "The connection changed while this was being saved. Nothing was saved; try again.",
        ),
    )

    def __init__(self, store: Storage) -> None:
        """Read and write the connections of the deployment."""
        self._store = store

    @staticmethod
    def _new_cipher() -> CredentialCipher:
        return operator_connection_cipher()

    async def _rows(self) -> list[Row]:
        return await self._store.operator_models.list_operator_connections()

    async def _row(self, connection_id: str) -> Row | None:
        if not is_operator_connection_id(connection_id):
            return None
        return await self._store.operator_models.get_operator_connection(
            connection_id=connection_id
        )

    async def _insert(self, values: Row) -> Row:
        return await self._store.operator_models.create_operator_connection(values=values)

    async def _update(self, connection_id: str, changes: Row) -> Row | None:
        return await self._store.operator_models.update_operator_connection(
            connection_id=connection_id, changes=changes
        )

    async def _update_if_unchanged(self, row: Row, changes: Row, checks: Checks) -> Row | None:
        return await self._store.operator_models.commit_verified_operator_update(
            connection_id=row["id"], expected=row, changes=changes, model_checks=checks
        )

    async def _erase(self, connection_id: str) -> None:
        await self._store.operator_models.delete_operator_connection(connection_id=connection_id)

    async def _end_older_processes(self, connection_id: str) -> None:
        await invalidate_operator_connection(self._store, connection_id=connection_id)

    async def create(self, *, name: str, base_url: str, api_key: str) -> Row:
        """Read what the key lists, verify it, then add the connection, disabled."""
        cipher = self.cipher()
        await self._refuse_taken_name(name)
        listed = await _listing(base_url=base_url, api_key=api_key)
        models = [entry.id for entry in listed]
        await self._refuse_taken_models(models)
        checks = await _verified(base_url=base_url, api_key=api_key, models=models)
        row = await self._add(
            id=new_operator_connection_id(),
            name=name,
            base_url=base_url,
            models=models,
            model_checks=checks,
            api_key=api_key,
            cipher=cipher,
        )
        await self._store_listing(row["id"], listed)
        return row

    async def edit(
        self, connection_id: str, *, requested: dict[str, Any], api_key: str | None
    ) -> SavedEdit:
        """Make the changes ``requested`` names, and store ``api_key`` if it is a new one.

        A new key or Base URL verifies every model it lists before anything is written.
        """
        row = await self.live(connection_id)
        base_url = requested.get("base_url") or row["base_url"]
        if base_url != row["base_url"] and api_key is None:
            # Checked before any provider call: the stored key is never sent to an endpoint it was
            # not saved with.
            raise Refused(
                "unprocessable",
                "operator_model_connection_key_required",
                "Enter the API key to save a changed Base URL.",
            )
        new_key = self._new_key(row, api_key)
        listed: list[ListedModel] | None = None
        if new_key is not None or base_url != row["base_url"]:
            self.require_enabled()
            listed = await self._listing_for(
                row, base_url=base_url, api_key=new_key if new_key is not None else self.key_of(row)
            )
            requested = {**requested, "models": [entry.id for entry in listed]}
        plan = plan_edit(row, requested=requested, new_key=new_key)
        if plan.changes.get("enabled") is True:
            self.require_enabled()
        if (name := plan.changes.get("name")) is not None:
            await self._refuse_taken_name(name, other_than=connection_id)
        updated = await self._save(row, plan)
        if listed is not None:
            await self._store_listing(connection_id, listed)
        await self._end_older_processes(connection_id)
        return SavedEdit(updated, plan.changes, key_rotated=new_key is not None)

    async def refresh_models(self, connection_id: str) -> SavedEdit:
        """Read the provider's listing again with the stored key, and follow it.

        Models whose last check could not finish are checked again.
        """
        row = await self.live(connection_id)
        listed = await self._listing_for(row, base_url=row["base_url"], api_key=self.key_of(row))
        models = [entry.id for entry in listed]
        plan = plan_edit(row, requested={"models": models}, new_key=None)
        again = [model for model in unfinished_models(row) if model in models]
        updated = await self._save(row, plan, again=again)
        await self._store_listing(connection_id, listed)
        return SavedEdit(updated, plan.changes, key_rotated=False)

    async def set_notes(
        self, connection_id: str, notes: dict[str, dict[str, Any]]
    ) -> tuple[Row, bool]:
        """Replace every model's note; answers the connection, and whether a note changed."""
        row = await self.live(connection_id)
        unknown = sorted(set(notes) - set(row["models"]))
        if unknown:
            raise Refused(
                "unprocessable",
                "operator_model_note_unknown_model",
                f"{unknown[0]} is not a model this connection lists.",
            )
        kept = model_notes(notes, list(row["models"]))
        if kept == model_notes(row.get("model_notes"), list(row["models"])):
            return row, False
        updated = await self._store.operator_models.set_operator_model_notes(
            connection_id=connection_id, notes=kept
        )
        return await self._written(connection_id, updated), True

    async def _listing_for(self, row: Row, *, base_url: str, api_key: str) -> list[ListedModel]:
        """What the provider lists for a connection, unless another provides a model it adds."""
        listed = await _listing(base_url=base_url, api_key=api_key)
        added = [entry.id for entry in listed if entry.id not in row["models"]]
        await self._refuse_taken_models(added, other_than=row["id"])
        return listed

    async def _save(self, row: Row, plan: EditPlan, *, again: Sequence[str] = ()) -> Row:
        """Apply an edit in one write: what it adds is verified first, the rest asks no provider.

        The listed models of ``again`` are checked again too, after those it adds.
        """

        async def verified(base_url: str, api_key: str) -> Checks:
            fresh = await _verified(
                base_url=base_url, api_key=api_key, models=plan.verify, again=again
            )
            return repeated_checks(row, list(again), fresh) if again else fresh

        if plan.verify or again:
            return await self._save_verified(row, plan, verified)
        if not plan.changes:
            return row
        return await self._save_unverified(row["id"], plan.changes)

    async def _store_listing(self, connection_id: str, listed: list[ListedModel]) -> None:
        """Keep the prices and context size the provider's listing gives each model."""
        await self._store.operator_models.set_operator_prices(
            connection_id=connection_id,
            prices={entry.id: listed_prices(entry.pricing) for entry in listed},
            context_lengths={entry.id: entry.context_length for entry in listed},
        )


async def _listing(*, base_url: str, api_key: str) -> list[ListedModel]:
    """What the provider lists for this key, or the refusal that saves nothing."""
    unread = ""
    listed: list[ListedModel] = []
    try:
        async with asyncio.timeout(_LISTING_TIMEOUT_S):
            listed = await discover_listing(base_url=base_url, api_key=api_key)
    except CheckStop as stop:
        unread = stop.category
    except TimeoutError:
        unread = "unreachable"
    if unread:
        raise Refused(
            "unprocessable",
            "operator_model_listing_failed",
            "The provider's model list could not be read with this key: " + CHECK_MESSAGES[unread],
        )
    if not listed:
        raise Refused(
            "unprocessable",
            "operator_model_listing_empty",
            "The provider lists no model for this key.",
        )
    if len(listed) > MAX_MODELS:
        raise Refused(
            "unprocessable",
            "operator_model_listing_too_long",
            f"The provider lists {len(listed)} models for this key, and a provided "
            f"connection offers at most {MAX_MODELS}. Limit the key at the provider to "
            "the models this deployment should provide.",
        )
    return listed


async def _verified(
    *, base_url: str, api_key: str, models: list[str], again: Sequence[str] = ()
) -> Checks:
    """Every model's facts at this endpoint, or the refusal that saves nothing.

    It is refused if no agent can use any of ``models``, whatever the check of ``again``, which
    are listed already, finds.
    """
    try:
        results = await verify_endpoint(
            base_url=base_url, api_key=api_key, models=[*models, *again], every=False
        )
    except VerificationTimedOut:
        raise verification_timed_out(
            "Verification took too long. Nothing was saved; check the Base URL and try again."
        ) from None
    except VerificationRefused as refused:
        results = refused.results
    statuses = [verification_status(model, results[model]) for model in models]
    if statuses and not any(status["runtimes"] for status in statuses):
        raise verification_refused(
            "No model this key lists could be verified for any agent. Nothing was saved."
            if not again
            else "No model this key lists anew could be verified for any agent. Nothing was saved.",
            statuses,
        )
    return results
