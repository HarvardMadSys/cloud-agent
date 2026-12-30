"""The save of the configuration, and what auto-scaling needs before its transaction."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from cloud_agent.application.compute.compute_resources import pool_configuration
from cloud_agent.domain.compute import ComputeRefusal, pool_checks
from cloud_agent.domain.compute_forms import (
    COMPUTE_FORMS,
    POOL,
    flattened_pool,
    nested_pool,
    provider_of,
    refusal_of,
)
from cloud_agent.domain.compute_values import CloudLabAutoscalingPolicy, unfit_pool
from cloud_agent.domain.configuration import PoolMoved, PreparedPool, SettingRefusal
from cloud_agent.domain.errors import Unavailable
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.settings_pages import settings_of

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping, Sequence

    from cloud_agent.application.compute.compute_resources import ComputeCommands
    from cloud_agent.domain.configuration import Edit, SavedDocument
    from cloud_agent.storage.assembly import Storage

#: How often a save prepares the auto-scaling policy, which others may save in between.
_PREPARATIONS = 3
_SETTINGS = settings_of("autoscaling")
_EMPTY = CloudLabAutoscalingPolicy().model_dump(mode="json")
_UNSET = flattened_pool(_EMPTY)
#: What the policy's own checks compare a setting with, where they name only that one.
_COMPARED_WITH = {
    "min_hosts": {"max_hosts"},
    "deployment_profiles": {"max_hosts"},
    "renewal_policy.renew_before_seconds": {
        "renewal_policy.extend_to_horizon_seconds",
        "renewal_policy.stop_new_groups_before_seconds",
        "renewal_policy.stop_claims_before_seconds",
    },
}


async def save_with_pool(
    store: Storage,
    commands: ComputeCommands,
    edits: Sequence[Edit],
    refused: Sequence[SettingRefusal],
    **who: Any,
) -> list[SavedDocument]:
    """Save, with the auto-scaling policy prepared again when somebody saved it meanwhile."""
    edits = [
        replace(one, support=commands.lease_support()) if one.document == "lease" else one
        for one in edits
    ]
    for _ in range(_PREPARATIONS):
        prepared, unfit = await with_prepared_pool(edits, refused, commands)
        try:
            return await store.configuration.save(prepared, refused=[*refused, *unfit], **who)
        except PoolMoved:
            continue
    raise Unavailable("unavailable", "Auto-scaling is being changed. Try again.")


async def with_prepared_pool(
    edits: Sequence[Edit], refused: Sequence[SettingRefusal], commands: ComputeCommands
) -> tuple[list[Edit], list[SettingRefusal]]:
    """The edits with the policy that a change of auto-scaling would store, and its refusals.

    The transaction checks what the database says of it: the account, the SSH key and the setups.
    All that is missing is told at once. A value that was ``refused`` already is no longer in its
    edit, so what the saved one would be refused for is not told.
    """
    changes = {edit.document: edit.changes for edit in edits if edit.document != "server"}
    if not changes.get("autoscaling"):
        return list(edits), []
    pool, unfit = await _prepared(changes["autoscaling"], changes.get("compute", {}), commands)
    unknown = {one.key for one in refused if one.document == "autoscaling"}
    refusals = [
        _refusal(key, words)
        for key, words in unfit.items()
        if unknown.isdisjoint({key, *_COMPARED_WITH.get(key, ())})
    ]
    prepared = [
        replace(edit, pool=pool) if edit.document == "autoscaling" else edit for edit in edits
    ]
    return prepared, refusals


async def _prepared(
    changes: Mapping[str, Any], compute: Mapping[str, Any], commands: ComputeCommands
) -> tuple[PreparedPool, dict[str, str]]:
    """The policy after ``changes``, and why a setting of it cannot be saved.

    ``compute`` is what the same save changes of the compute defaults.
    """
    saved = (await commands.cloudlab_autoscaling())["policy"]
    # Before the values themselves, so that a save in between is noticed.
    compute_revision = await commands.repository.compute_defaults_revision()
    present = flattened_pool({key: saved[key] for key in _EMPTY})
    values = {**_UNSET, **_given({**present, **changes})}
    provider, enabled = values["provider_id"], values["enabled"]
    if enabled:
        defaults = await _defaults(provider, compute, commands)
        values = {**defaults, **values}
    policy = {**_EMPTY, **nested_pool(values)}
    unfit = _of_another_provider(provider, changes)
    # What a pool that is off was given before may be what it was turned off for.
    unfit |= _unfit_hardware(provider, policy, values if enabled else changes)
    try:
        policy = CloudLabAutoscalingPolicy.model_validate(policy).model_dump(mode="json")
    except ValidationError as exc:
        unfit |= {**unfit_pool(policy), **POOL.refused(exc)}
    if enabled or provider != saved["provider_id"]:
        unfit |= _unfit_for_the_provider(policy, commands, complete=enabled and not unfit)
    _, needed = pool_checks(saved, policy)
    ready = await commands.deployment_profiles() if needed else {}
    setups = {name: ready[name].model_dump(mode="json") for name in needed & ready.keys()}
    return PreparedPool(saved["revision"], policy, setups, compute_revision), unfit


def _given(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


async def _defaults(
    provider: str, compute: Mapping[str, Any], commands: ComputeCommands
) -> dict[str, Any]:
    """What new servers of the provider start from after the save, by setting."""
    stored = await commands.repository.provider_defaults(provider)
    changed = {
        key.partition(".")[2]: value
        for key, value in compute.items()
        if provider_of(key) == provider
    }
    in_use = COMPUTE_FORMS[provider].in_use({**stored, **changed})
    return {f"{provider}.{path}": value for path, value in in_use.items() if value != ""}


def _of_another_provider(provider: str, changes: Mapping[str, Any]) -> dict[str, str]:
    names = _SETTINGS["provider_id"].choices
    return {
        key: f"Only a pool of {names[other]} servers has this setting."
        for key in _given(changes)
        if (other := provider_of(key)) not in (None, provider)
    }


def _unfit_hardware(
    provider: str, policy: Mapping[str, Any], asked: Collection[str]
) -> dict[str, str]:
    """What the provider's form of new servers refuses of the settings ``asked``."""
    form = COMPUTE_FORMS[provider]
    configuration = policy["configuration"]
    _, refused = form.check(
        {path: configuration[path] for path in form.fields & configuration.keys()}
    )
    return {
        key: message for path, message in refused.items() if (key := f"{provider}.{path}") in asked
    }


def _unfit_for_the_provider(
    policy: dict[str, Any], commands: ComputeCommands, *, complete: bool
) -> dict[str, str]:
    """Why the provider cannot be asked for servers; what is missing for it, all at once.

    A policy that is ``complete`` otherwise gets the configuration as the provider's adapter has it.
    """
    provider, configuration = policy["provider_id"], policy["configuration"]
    try:
        entry = commands.registry.get(provider)
        if not policy["enabled"]:
            return {}
        missing = {
            (key := f"{provider}.{field['key']}"): (
                f"{_SETTINGS[key].label}: auto-scaling needs a value."
            )
            for field in entry.fields
            if field.get("required")
            and "provision" in field.get("modes", ("provision",))
            and not configuration.get(field["key"])
        }
        if missing or not complete:
            return missing
        if not commands.secrets.configured:
            return {"enabled": "Save the server credential key first."}
        # The credentials are no part of what is stored, so any name does for them.
        config = entry.configuration(configuration, "account", "key", mode="provision")
        validated = entry.provider.validate_config("provision", config)
        policy["configuration"] = pool_configuration(entry, configuration, validated)
    except ComputeRefusal as exc:
        at = "provider_id" if exc.code == "provider_unavailable" else "enabled"
        return {at: str(exc)}
    except ProviderError as exc:
        return {"enabled": f"{exc}."}
    except ValidationError as exc:
        refused = {f"{provider}.{error['loc'][0]}": "" for error in exc.errors() if error["loc"]}
        return refused or {"enabled": f"{entry.label} does not take these values together."}
    return {}


def _refusal(key: str, message: str) -> SettingRefusal:
    setting = _SETTINGS.get(key)
    if setting is None:
        # Of a value that is no setting, such as one that the provider's adapter fills in.
        return SettingRefusal("autoscaling", None, "enabled", message or f"{key} does not fit.")
    return SettingRefusal("autoscaling", None, key, refusal_of(setting, message))
