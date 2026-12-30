"""What saving a model connection does on either side: an owner's own, or the deployment's.

A save asks the provider about what it adds, writes only while the connection is still the one it
read, and ends the processes that an older state left running. Each side is a subclass, which
names its table, its cipher and its refusals and puts the steps here in its own order:
``owner_model_connections`` and ``operator_model_connections``. An owner names the models, and all
must work. The deployment takes what the provider lists, and one is enough. So each side has saves
of its own.

The two tables stay apart, and so do the two ciphers: a save on one side can neither read nor
write a connection of the other. No step holds a database transaction while a provider is asked.
"""

from __future__ import annotations

import hmac
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, NamedTuple

from cloud_agent.application.models.model_connection_save import edited_checks
from cloud_agent.application.models.model_connections import model_connections_enabled
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.model_connections import (
    ModelConnectionConflict,
    ModelConnectionModelTaken,
    taken_model,
)
from cloud_agent.schemas.model_connections import ModelStatusView

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.application.models.model_connection_save import EditPlan
    from cloud_agent.crypto.credential_cipher import CredentialCipher

    Row = dict[str, Any]
    #: Each model's facts, as a check found them.
    Checks = dict[str, dict[str, Any]]


class Words(NamedTuple):
    """A refusal's error type, which clients read, and its sentence, which people do."""

    type: str
    sentence: str


@dataclass(frozen=True)
class RefusalWords:
    """What one side says for each refusal that both have."""

    disabled: Words
    #: The deployment has no key to seal a connection's own with.
    unconfigured: Words
    unreadable_key: Words
    not_found: Words
    #: ``{name}`` is the name asked for.
    name_taken: Words
    #: ``{model}`` is on the connection ``{name}``.
    model_taken: Words
    #: The connection moved on while the save was at the provider.
    changed: Words


def verification_refused(message: str, statuses: list[dict[str, Any]]) -> Refused:
    """The refusal of a save that found no agent for a model, listing what each check found."""
    return Refused(
        "unprocessable",
        "model_connection_verification_failed",
        message,
        details={"models": [ModelStatusView(**status).model_dump() for status in statuses]},
    )


def verification_timed_out(message: str) -> Unavailable:
    """The refusal of a save whose checks took longer than it may."""
    return Unavailable("model_connection_verification_timeout", message)


class ModelConnections(ABC):
    """The model connections of one side, and the steps that both sides' saves are made of."""

    words: ClassVar[RefusalWords]

    # -- what a side brings ------------------------------------------------------------------

    @staticmethod
    @abstractmethod
    def _new_cipher() -> CredentialCipher:
        """The cipher this side's keys are stored under; raises ``CredentialCipherError``."""

    @abstractmethod
    async def _rows(self) -> list[Row]:
        """Every live connection."""

    @abstractmethod
    async def _row(self, connection_id: str) -> Row | None:
        """One connection, a deleted one included; ``None`` for an id of the other side."""

    @abstractmethod
    async def _insert(self, values: Row) -> Row: ...

    @abstractmethod
    async def _update(self, connection_id: str, changes: Row) -> Row | None:
        """Write what needs no check; ``None`` once the connection is deleted."""

    @abstractmethod
    async def _update_if_unchanged(self, row: Row, changes: Row, checks: Checks) -> Row | None:
        """Write ``changes`` and ``checks`` while the connection is as in ``row``, or ``None``."""

    @abstractmethod
    async def _erase(self, connection_id: str) -> None: ...

    @abstractmethod
    async def _end_older_processes(self, connection_id: str) -> None:
        """End every process that still runs on an older state of the connection."""

    # -- the steps ---------------------------------------------------------------------------

    @classmethod
    def require_enabled(cls) -> None:
        """Refuse while the deployment has model connections switched off."""
        if not model_connections_enabled():
            raise Refused("forbidden", *cls.words.disabled)

    @classmethod
    def cipher(cls) -> CredentialCipher:
        """The cipher to seal a key with, or refuse while the deployment has no key for it."""
        try:
            return cls._new_cipher()
        except CredentialCipherError:
            raise Unavailable(*cls.words.unconfigured) from None

    def key_of(self, row: Row) -> str:
        """The connection's stored key, or refuse when it cannot be read."""
        cipher = self.cipher()
        try:
            return cipher.decrypt(str(row["api_key_ciphertext"]))
        except CredentialCipherError:
            raise Unavailable(*self.words.unreadable_key) from None

    def _new_key(self, row: Row, entered: str | None) -> str | None:
        """``entered``, unless it is the stored key: entering that again rotates nothing."""
        if entered is None:
            return None
        try:
            stored = self._new_cipher().decrypt(str(row["api_key_ciphertext"]))
        except CredentialCipherError:
            return entered
        return None if hmac.compare_digest(stored.encode(), entered.encode()) else entered

    async def live(self, connection_id: str) -> Row:
        """The connection, or refuse: one that was deleted reads as one that never was."""
        row = await self._row(connection_id)
        if row is None or row.get("deleted_at") is not None:
            raise Refused("not_found", *self.words.not_found)
        return row

    def _name_refused(self, name: str) -> Refused:
        kind, sentence = self.words.name_taken
        return Refused("conflict", kind, sentence.format(name=name))

    def _model_refused(self, model: str, name: str) -> Refused:
        kind, sentence = self.words.model_taken
        return Refused(
            "conflict",
            kind,
            sentence.format(model=model, name=name),
            details={"taken": {"model": model, "connection": name}},
        )

    async def _refuse_taken_name(self, name: str, *, other_than: str = "") -> None:
        """Refuse another live connection's name before a provider is asked.

        The write refuses it too, for one that was taken meanwhile.
        """
        for row in await self._rows():
            if row["name"].lower() == name.lower() and row["id"] != other_than:
                raise self._name_refused(name)

    async def _refuse_taken_models(self, models: list[str], *, other_than: str = "") -> None:
        """Refuse a model that another live connection lists, as the write does."""
        taken = taken_model(models, await self._rows(), other_than=other_than)
        if taken is not None:
            raise self._model_refused(*taken)

    async def _add(self, *, api_key: str, cipher: CredentialCipher, **values: Any) -> Row:
        """Store a connection whose models were verified."""
        try:
            return await self._insert({**values, "api_key_ciphertext": cipher.encrypt(api_key)})
        except ModelConnectionConflict:
            raise self._name_refused(values["name"]) from None
        except ModelConnectionModelTaken as taken:
            raise self._model_refused(taken.model, taken.name) from None

    async def _save_verified(
        self, row: Row, plan: EditPlan, verify: Callable[[str, str], Awaitable[Checks]]
    ) -> Row:
        """Have ``verify`` ask the endpoint that ``plan`` would use, then write if unchanged.

        ``verify`` is given its Base URL and key. A stored key goes only to its own Base URL: both
        sides refuse a new one that comes without a key.
        """
        base_url = str(plan.changes.get("base_url", row["base_url"]))
        fresh = await verify(
            base_url, plan.new_key if plan.new_key is not None else self.key_of(row)
        )
        changes = dict(plan.changes)
        if plan.new_key is not None:
            changes["api_key_ciphertext"] = self.cipher().encrypt(plan.new_key)
        return await self._commit(row, changes, edited_checks(row, plan, fresh))

    async def _commit(self, row: Row, changes: Row, checks: Checks) -> Row:
        """Write what was verified while the connection is still ``row``, or refuse."""
        try:
            updated = await self._update_if_unchanged(row, changes, checks)
        except ModelConnectionConflict:
            raise self._name_refused(str(changes.get("name"))) from None
        except ModelConnectionModelTaken as taken:
            raise self._model_refused(taken.model, taken.name) from None
        return await self._written(row["id"], updated)

    async def _save_unverified(self, connection_id: str, changes: Row) -> Row:
        """Write a new name, fewer models, or on or off: nothing a provider is asked about."""
        try:
            updated = await self._update(connection_id, changes)
        except ModelConnectionConflict:
            raise self._name_refused(str(changes.get("name"))) from None
        return await self._written(connection_id, updated)

    async def _written(self, connection_id: str, updated: Row | None) -> Row:
        """``updated``, or the refusal of a write that found the connection deleted or changed."""
        if updated is None:
            await self.live(connection_id)
            raise Refused("conflict", *self.words.changed)
        return updated

    async def delete(self, connection_id: str) -> Row:
        """Erase the key and end what runs on it; answers the connection as it was."""
        row = await self.live(connection_id)
        await self._erase(connection_id)
        await self._end_older_processes(connection_id)
        return row
