"""The save of the configuration, and what auto-scaling needs before its transaction."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from cloud_agent.domain.compute import ComputeRefusal
from cloud_agent.domain.compute_forms import POOL, POOL_PARAMETERS, SSH_KEY, flattened_pool, nested
from cloud_agent.domain.compute_values import CloudLabAutoscalingPolicy
from cloud_agent.domain.configuration import PoolMoved, SettingRefusal
from cloud_agent.domain.errors import Unavailable
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.settings_pages import settings_of

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.application.compute_resources import ComputeCommands
    from cloud_agent.domain.configuration import Edit, SavedDocument
    from cloud_agent.storage.assembly import Storage

#: How often a save prepares the auto-scaling policy, which others may save in between.
_PREPARATIONS = 3
#: Where a rule of the policy's model between several values is reported, by its words there.
_RULES = {
    "minimum hosts cannot exceed maximum hosts": (
        "min_hosts",
        "Fewest servers must not be more than Most servers.",
    ),
    "maximum hosts exceeds reserved deployment profiles": (
        "deployment_profiles",
        "Each server of the pool needs a server setup of its own.",
    ),
    "deployment profiles must be distinct": ("deployment_profiles", "Name each setup once."),
    "enabled autoscaling requires capacity and a provider account": (
        "enabled",
        "Auto-scaling needs an account and room for one server or more.",
    ),
    "require horizon > renew_before > stop_new_groups >= stop_claims": (
        "renewal_policy.renew_before_seconds",
        "Extend by must be longer than Ask before the end, that longer than Refuse sandboxes "
        "before the end, and that not shorter than Refuse turns before the end.",
    ),
    "an actual reason is required to enable automatic renewal": (
        "renewal_policy.reason",
        "Enter the reason given to the provider.",
    ),
}
#: Where what the account or the provider's form refuses is reported.
_REFUSED_AT = {
    "autoscaling_connections_required": "connection_id",
    "autoscaling_connection_unverified": "connection_id",
    "connection_rejected": "connection_id",
    "connection_not_found": "connection_id",
    "connection_provider_mismatch": "connection_id",
    "provider_unavailable": "provider_id",
    "ssh_connection_required": "connection_id",
    "autoscaling_profile_unavailable": "deployment_profiles",
}


async def save_with_pool(
    store: Storage,
    commands: ComputeCommands,
    edits: Sequence[Edit],
    refused: Sequence[SettingRefusal],
    **who: Any,
) -> list[SavedDocument]:
    """Save, with the auto-scaling policy prepared again when somebody saved it meanwhile."""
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

    What was refused already is reported alone: the rest of the policy cannot be checked with it.
    """
    changed = [edit for edit in edits if edit.document == "autoscaling"]
    if not changed or any(one.document == "autoscaling" for one in refused):
        return list(edits), []
    [edit] = changed
    saved = (await commands.cloudlab_autoscaling())["policy"]
    key = next((one.changes.get(SSH_KEY) for one in edits if one.document == "compute"), None)
    try:
        values = _merged(saved, edit.changes, commands)
        policy = CloudLabAutoscalingPolicy.model_validate(_policy(values, saved))
    except ComputeRefusal as exc:
        return list(edits), [_refusal("provider_id", str(exc))]
    except ValidationError as exc:
        return list(edits), [_told(path, words) for path, words in POOL.refused(exc).items()]
    try:
        pool = await commands.prepared_pool(policy, ssh_key=key)
    except (ComputeRefusal, ProviderError) as exc:
        return list(edits), [_refusal(_REFUSED_AT.get(exc.code, "enabled"), str(exc))]
    except ValidationError as exc:
        paths = {f"configuration.{error['loc'][0]}" for error in exc.errors() if error["loc"]}
        return list(edits), [_told(path, "") for path in sorted(paths)]
    return [replace(one, pool=pool) if one is edit else one for one in edits], []


def _merged(
    saved: Mapping[str, Any], changes: Mapping[str, Any], commands: ComputeCommands
) -> dict[str, Any]:
    values = {**flattened_pool(saved), **changes}
    if values.get("provider_id") != saved["provider_id"]:
        # The other provider's form has other fields.
        entry = commands.registry.get(values.get("provider_id") or "cloudlab")
        fields = {f"configuration.{field['key']}" for field in entry.fields}
        values = {
            key: value
            for key, value in values.items()
            if not key.startswith("configuration.") or key in fields
        }
    return {key: value for key, value in values.items() if value is not None}


def _policy(values: Mapping[str, Any], saved: Mapping[str, Any]) -> dict[str, Any]:
    """The policy's own form of the values; what is no setting stays as it is."""
    parameters = values.get(POOL_PARAMETERS)
    policy = nested(
        {key: value for key, value in values.items() if key in _KEYS or key.startswith("conf")}
    )
    configuration = policy.setdefault("configuration", {})
    if parameters:
        configuration["bindings"] = parameters
    if values.get("provider_id") == saved["provider_id"]:
        # A save that only pauses the pool is told by everything else being as it was.
        for name, value in saved["configuration"].items():
            if value in (None, {}):
                configuration.setdefault(name, value)
    kept = {
        name: saved["renewal_policy"][name]
        for name in saved["renewal_policy"]
        if f"renewal_policy.{name}" not in _KEYS
    }
    policy["renewal_policy"] = {**kept, **policy.get("renewal_policy", {})}
    return policy


_KEYS = settings_of("autoscaling").keys()


def _told(path: str, words: str) -> SettingRefusal:
    """A refusal of the model at the setting that needs a change."""
    if words in _RULES:
        return _refusal(*_RULES[words])
    setting = settings_of("autoscaling").get(path)
    if setting is None:
        return _refusal("enabled", words or "These values do not go together.")
    return _refusal(
        path,
        f"{setting.full_name}: {words}." if words else f"Invalid value for {setting.full_name}.",
    )


def _refusal(key: str, message: str) -> SettingRefusal:
    return SettingRefusal("autoscaling", None, key, message)
