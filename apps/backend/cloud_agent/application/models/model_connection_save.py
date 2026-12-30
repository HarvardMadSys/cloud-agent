"""Saving an owner's model connection: verify what the save would add, then commit it.

A create, and an edit that changes the key or Base URL or adds models, verifies those
models inside the saving request, and writes nothing (not even the key) unless each has
an agent that can use it. An edit commits only while the row is still the one the
verification read. The hourly checks are reserved before any provider call, and no
database transaction is open during the calls.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from cloud_agent.application.models.model_connection_check import (
    CHECKS_PER_HOUR,
    INCONCLUSIVE_FAILURES,
    verify_models,
)
from cloud_agent.application.models.model_connection_efforts import (
    read_effort_facts,
    refreshed_efforts,
    with_efforts,
    with_kept_efforts,
)
from cloud_agent.application.models.model_connection_status import verification_status
from cloud_agent.domain.model_connections import SUPPORTED, current_check

if TYPE_CHECKING:
    from cloud_agent.application.models.model_connection_check import FoundModel, ReportProgress
    from cloud_agent.application.models.model_connection_efforts import EffortRead
    from cloud_agent.storage.assembly import Storage


#: Past it the save fails and writes nothing. A proxy in front must allow more.
SAVE_TIMEOUT_S = 240.0
#: How long the checks of a request that sends nothing until its answer may take, for proxies
#: commonly end one that is silent for 100 s. Those not finished by then count as failed.
SILENT_TIMEOUT_S = 75.0


class CheckLimitReached(Exception):
    """The owner's hourly checks cannot cover this save; no provider was called."""


class VerificationTimedOut(Exception):
    """The verification outlasted ``SAVE_TIMEOUT_S``; nothing was written."""


class VerificationRefused(Exception):
    """A model the save would list has no agent that can use it; nothing was written."""

    def __init__(
        self, statuses: list[dict[str, Any]], results: dict[str, dict[str, Any]] | None = None
    ) -> None:
        super().__init__("verification refused")
        self.statuses = statuses
        #: Each model's facts, for a caller that has something to write all the same.
        self.results = results or {}


@dataclass(frozen=True)
class EditPlan:
    """What an edit actually changes, and which models it must verify first.

    A new Base URL or key re-verifies every model.
    """

    #: Stored columns that differ, except the key.
    changes: dict[str, Any] = field(default_factory=dict)
    #: In plaintext; ``None`` keeps the stored one.
    new_key: str | None = None
    verify: list[str] = field(default_factory=list)


def plan_edit(
    row: dict[str, Any],
    *,
    requested: dict[str, Any],
    new_key: str | None,
) -> EditPlan:
    """The real changes ``requested`` makes to ``row``, and what to verify.

    ``requested`` holds normalized values, each only when sent; ``new_key`` is a key
    that differs from the stored one.
    """
    changes = {
        column: value
        for column, value in requested.items()
        if value is not None and value != row.get(column)
    }
    models = list(changes.get("models", row["models"]))
    stored = set(row["models"])
    endpoint = "base_url" in changes or new_key is not None
    verify = models if endpoint else [model for model in models if model not in stored]
    return EditPlan(changes=changes, new_key=new_key, verify=verify)


def kept_checks(row: dict[str, Any], models: list[str]) -> dict[str, dict[str, Any]]:
    """The current facts of those of ``models`` the row already holds, for an unchanged endpoint."""
    kept: dict[str, dict[str, Any]] = {}
    for model in models:
        entry = current_check(row, model)
        if entry is not None:
            kept[model] = {key: value for key, value in entry.items() if key != "revision"}
    return kept


def edited_checks(
    row: dict[str, Any], plan: EditPlan, fresh: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """The facts to commit with ``plan``, whose ``verify`` models were found ``fresh``."""
    if "base_url" in plan.changes:
        return fresh
    kept = kept_checks(row, list(plan.changes.get("models", row["models"])))
    if plan.new_key is not None:
        return with_kept_efforts(fresh, kept)
    return {**kept, **fresh}


async def verify_for_save(
    store: Storage,
    *,
    user_id: str,
    base_url: str,
    api_key: str,
    models: list[str],
    report: ReportProgress | None = None,
) -> dict[str, dict[str, Any]]:
    """Verify ``models`` at this endpoint for a save, or refuse it.

    Reserves one hourly check per model, all or none, before any call. A failing model
    is never dropped from the save. ``report`` is told how far the checks are.

    Raises:
        CheckLimitReached, VerificationTimedOut, VerificationRefused: Nothing to write.
    """
    reserved = await store.model_connections.reserve_model_connection_checks(
        user_id=user_id, count=len(models), limit=CHECKS_PER_HOUR, seconds=3600
    )
    if not reserved:
        raise CheckLimitReached
    return await verify_endpoint(base_url=base_url, api_key=api_key, models=models, report=report)


async def verify_endpoint(
    *,
    base_url: str,
    api_key: str,
    models: list[str],
    every: bool = True,
    report: ReportProgress | None = None,
    found: FoundModel | None = None,
) -> dict[str, dict[str, Any]]:
    """Verify ``models`` at this endpoint, with nothing reserved against anybody.

    With ``every`` false, for a connection the deployment provides, it refuses only
    when no model has an agent that can use it. ``found`` is given each model's facts as its
    checks end, with its reasoning levels only if the listings were read by then.
    """
    results, efforts = await _verify_and_read(
        base_url=base_url, api_key=api_key, models=models, report=report, found=found
    )
    results = with_efforts(results, efforts)
    statuses = [verification_status(model, results[model]) for model in models]
    unusable = [not status["runtimes"] for status in statuses]
    if any(unusable) if every else all(unusable):
        raise VerificationRefused(statuses, results)
    return results


async def _verify_and_read(
    *,
    base_url: str,
    api_key: str,
    models: list[str],
    report: ReportProgress | None = None,
    found: FoundModel | None = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Each model's native facts and what both listings say of it, in time.

    A caller that is not told the progress has them after ``SILENT_TIMEOUT_S``, whether or not
    every check finished.
    """
    silent = report is None and found is None
    now = asyncio.get_running_loop().time()
    read_by = now + (min(SAVE_TIMEOUT_S, SILENT_TIMEOUT_S) if silent else SAVE_TIMEOUT_S)
    listed: dict[str, dict[str, Any]] = {}

    async def listings() -> EffortRead:
        read = await read_effort_facts(base_url=base_url, api_key=api_key, models=models)
        listed.update(read.facts)
        return read

    def tell(model: str, entry: dict[str, Any]) -> None:
        if found is not None:
            found(model, {**entry, **listed.get(model, {})})

    try:
        async with asyncio.timeout_at(now + SAVE_TIMEOUT_S):
            results, read = await asyncio.gather(
                verify_models(
                    base_url=base_url,
                    api_key=api_key,
                    models=models,
                    report=report,
                    found=tell,
                    within_s=SILENT_TIMEOUT_S if silent else None,
                ),
                listings(),
            )
    except TimeoutError:
        raise VerificationTimedOut from None
    facts = read.facts
    if read.rate_limited():
        # The checks may have taken longer than the provider asked to wait. What they found
        # stands, whether or not there is time left to read a listing.
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout_at(read_by):
                read = await read_effort_facts(base_url=base_url, api_key=api_key, models=models)
                facts = with_kept_efforts(read.facts, facts)
    return results, facts


def rechecked_entry(previous: dict[str, Any], fresh: dict[str, Any]) -> dict[str, Any]:
    """``fresh`` native facts for a model, keeping what an unfinished check cannot speak to.

    An API whose new check could not finish (``INCONCLUSIVE_FAILURES``) keeps its
    ``previous`` outcome, unless that was such a failure too. A failure of the
    connection itself replaces it: an agent would meet that on every request.
    """
    stored = previous.get("protocols")
    before: dict[str, Any] = stored if isinstance(stored, dict) else {}
    protocols: dict[str, Any] = {}
    for protocol, result in fresh["protocols"].items():
        kept = before.get(protocol)
        unsettled = result.get("category") in INCONCLUSIVE_FAILURES
        if (
            unsettled
            and isinstance(kept, dict)
            and kept.get("category") not in INCONCLUSIVE_FAILURES
        ):
            protocols[protocol] = kept
        else:
            protocols[protocol] = result
    return {**previous, "checked_at": fresh["checked_at"], "protocols": protocols}


def unfinished_models(row: dict[str, Any]) -> list[str]:
    """The listed models with a check that could not finish, those no agent can use first.

    Among those, the ones there was no time for go before one that kept a check waiting.
    """
    places: dict[str, tuple[bool, bool]] = {}
    for model, entry in kept_checks(row, list(row["models"])).items():
        found = {result.get("category") for result in entry["protocols"].values()}
        if found & INCONCLUSIVE_FAILURES:
            usable = bool(verification_status(model, entry)["runtimes"])
            places[model] = (usable, "too_slow" not in found)
    return sorted(places, key=lambda model: places[model])


def repeated_checks(
    row: dict[str, Any], again: list[str], fresh: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """``fresh``, with what each listed model of ``again`` keeps of its earlier check.

    An API that worked keeps working: nobody asked about that model, and a check can fail by
    chance. Only a re-check of the model alone takes one away.
    """
    kept = kept_checks(row, again)
    checks = with_kept_efforts(fresh, kept)
    for model, before in kept.items():
        entry = rechecked_entry(before, fresh[model])
        worked = {
            protocol: result
            for protocol, result in before["protocols"].items()
            if result.get("status") == SUPPORTED
        }
        checks[model] = {
            **checks[model],
            "checked_at": entry["checked_at"],
            "protocols": {**entry["protocols"], **worked},
        }
    return checks


async def recheck_model(
    store: Storage,
    *,
    user_id: str,
    row: dict[str, Any],
    api_key: str,
    model: str,
) -> dict[str, dict[str, Any]]:
    """Verify one listed ``model`` of ``row`` again; the connection's whole facts to commit.

    Raises like :func:`verify_for_save`, when the merged facts leave it no agent.
    """
    reserved = await store.model_connections.reserve_model_connection_checks(
        user_id=user_id, count=1, limit=CHECKS_PER_HOUR, seconds=3600
    )
    if not reserved:
        raise CheckLimitReached
    results, efforts = await _verify_and_read(
        base_url=row["base_url"], api_key=api_key, models=[model]
    )
    checks = kept_checks(row, list(row["models"]))
    entry = rechecked_entry(checks.get(model, {}), results[model])
    refreshed = refreshed_efforts({model: entry}, efforts)
    if refreshed is not None:
        entry = refreshed.checks[model]
    elif "efforts" not in entry:
        entry = with_efforts({model: entry}, efforts)[model]
    status = verification_status(model, entry)
    if not status["runtimes"]:
        raise VerificationRefused([status])
    return {**checks, model: entry}
