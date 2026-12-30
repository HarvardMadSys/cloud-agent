"""A new connection saved with its first verified model, and given each other one as it passes.

Setting up a provider's models verifies several at once, and one that is slow to answer, or
asleep, can take a minute or more. The owner needs only one to start, so the connection is
saved as soon as one is usable. Nothing is listed unverified: a model joins once its own checks
have found an agent that can use it.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

from cloud_agent.application.models.model_connection_save import (
    VerificationRefused,
    VerificationTimedOut,
    kept_checks,
    verify_endpoint,
)
from cloud_agent.application.models.model_connection_status import verification_status
from cloud_agent.domain.model_connections import ModelConnectionModelTaken
from cloud_agent_shared.model_connections import MAX_MODELS

if TYPE_CHECKING:
    from cloud_agent.application.models.model_connection_check import ReportProgress
    from cloud_agent.storage.assembly import Storage

#: How often a change of the owner's own may come between reading the connection and adding to it.
_ATTEMPTS = 4


class ConnectionDeleted(Exception):
    """The owner deleted the connection while its models were being added."""


class GrowingConnection:
    """One new connection, from nothing saved to every usable model listed."""

    def __init__(
        self,
        store: Storage,
        *,
        user_id: str,
        values: dict[str, Any],
        models: list[str],
        report: ReportProgress | None = None,
    ) -> None:
        """``values`` is the connection without its models, which are to be some of ``models``."""
        self._store = store
        self._user_id = user_id
        self._values = values
        self._models = models
        self._report = report
        self._checking: dict[str, Any] = {}
        #: Models never to be added: listed here before, or on another connection by now.
        self._done: set[str] = set()
        #: The facts this setup wrote, as stored. The owner may have checked a model again since.
        self._written: dict[str, dict[str, Any]] = {}
        self._closed = False
        #: The connection as last written or read, once it is saved.
        self.row: dict[str, Any] | None = None
        self._saved_at: float | None = None

    def first_saved_ms(self, since: float) -> int | None:
        """How long after ``since`` (``time.monotonic``) the connection was first there."""
        return None if self._saved_at is None else round((self._saved_at - since) * 1000)

    async def fill(self, *, base_url: str, api_key: str) -> dict[str, Any]:
        """Verify every model, saving the usable ones as they are found; the connection as it ends.

        Raises as ``verify_endpoint`` does, and as creating a connection does, only while
        nothing is saved, and ``ConnectionDeleted``.
        """
        entries: dict[str, dict[str, Any]] = {}
        news = asyncio.Event()

        def found(model: str, entry: dict[str, Any]) -> None:
            entries[model] = entry
            news.set()

        verifying = asyncio.create_task(
            verify_endpoint(
                base_url=base_url,
                api_key=api_key,
                models=self._models,
                every=False,
                report=self._progress,
                found=found,
            )
        )
        verifying.add_done_callback(lambda _: news.set())
        try:
            await self._save_as_found(verifying, entries, news)
            if not self._closed:
                try:
                    entries.update(await verifying)
                except (VerificationTimedOut, VerificationRefused):
                    if self.row is None:
                        raise
                await self._hold(entries)
        finally:
            verifying.cancel()
            await asyncio.gather(verifying, return_exceptions=True)
        assert self.row is not None
        if not await self._reread(self.row):
            raise ConnectionDeleted
        return self.row

    async def _save_as_found(
        self,
        verifying: asyncio.Task[dict[str, dict[str, Any]]],
        entries: dict[str, dict[str, Any]],
        news: asyncio.Event,
    ) -> None:
        """Write what is usable at each change, until the verification ends or is no use."""
        while not self._closed:
            await news.wait()
            news.clear()
            if verifying.done():
                return
            if self.row is not None or self._usable(entries):
                await self._hold(entries)

    def _usable(self, entries: dict[str, dict[str, Any]]) -> list[str]:
        """The models of ``entries`` that some agent can use, in the operator's order."""
        return [
            model
            for model in self._models
            if model in entries and verification_status(model, entries[model])["runtimes"]
        ]

    async def _hold(self, entries: dict[str, dict[str, Any]]) -> None:
        """Have the connection list every usable model of ``entries``, with these facts."""
        usable = self._usable(entries)
        before = self.row
        if self.row is None:
            self.row = await self._store.model_connections.create_model_connection(
                user_id=self._user_id,
                values={
                    **self._values,
                    "models": usable,
                    "model_checks": {model: entries[model] for model in usable},
                },
            )
            self._saved_at = time.monotonic()
            self._note_written(usable)
        else:
            await self._add(usable, entries)
        if self.row is not before:
            self._tell()

    async def _add(self, usable: list[str], entries: dict[str, dict[str, Any]]) -> None:
        """Add to the saved connection as it is now, never undoing what the owner did to it."""
        for _ in range(_ATTEMPTS):
            row = self.row
            assert row is not None
            if self._closed:
                return
            listed = list(row["models"])
            self._done.update(listed)
            added = [model for model in usable if model not in self._done and model not in listed]
            added = added[: max(0, MAX_MODELS - len(listed))]
            models = self._ordered([*listed, *added])
            kept = kept_checks(row, listed)
            mine = [
                model
                for model in usable
                if model in added
                or (model in self._written and kept.get(model) == self._written[model])
            ]
            checks = {**kept, **{model: entries[model] for model in mine if model in models}}
            if not added and checks == kept:
                return
            try:
                written = await self._store.model_connections.commit_verified_update(
                    user_id=self._user_id,
                    connection_id=row["id"],
                    expected=row,
                    changes={"models": models} if added else {},
                    model_checks=checks,
                )
            except ModelConnectionModelTaken as taken:
                self._done.add(taken.model)
                continue
            if written is not None:
                self.row = written
                self._note_written(mine)
                return
            await self._reread(row)

    def _note_written(self, models: list[str]) -> None:
        assert self.row is not None
        self._done.update(self.row["models"])
        self._written.update(kept_checks(self.row, models))

    async def _reread(self, row: dict[str, Any]) -> bool:
        """Take up what the owner changed; whether the connection is still there.

        Nothing more is added to one that is gone, or that has another key or endpoint.
        """
        now = await self._store.model_connections.get_model_connection(
            user_id=self._user_id, connection_id=row["id"]
        )
        if now is None or now.get("deleted_at") is not None:
            self._closed = True
            return False
        if any(now.get(column) != row.get(column) for column in ("base_url", "api_key_ciphertext")):
            self._closed = True
        self.row = now
        return True

    def _ordered(self, models: list[str]) -> list[str]:
        """``models`` in the operator's order, any the owner added after them."""
        place = {model: index for index, model in enumerate(self._models)}
        return sorted(models, key=lambda model: place.get(model, len(place)))

    def _progress(self, checking: dict[str, Any]) -> None:
        self._checking = checking
        self._tell()

    def _tell(self) -> None:
        if self._report is not None:
            saved = [] if self.row is None else list(self.row["models"])
            self._report({"stage": "models", **self._checking, "saved": saved})
