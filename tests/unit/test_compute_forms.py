"""The compute values as settings: a declaration for each field, and what the models refuse."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from tests.support.saved_settings import adopt_settings

from cloud_agent.application.configuration import checked_edits
from cloud_agent.domain.compute_forms import (
    COMPUTE_FORMS,
    LEASE,
    POOL,
    POOL_GROUP,
    POOL_PARAMETERS,
    SSH_KEY,
    flattened,
    flattened_pool,
    nested,
    nested_pool,
    provider_of,
)
from cloud_agent.domain.compute_values import PROVIDER_DEFAULTS, CloudLabAutoscalingPolicy
from cloud_agent.domain.configuration import Edit
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent.settings_pages import settings_of
from cloud_agent.settings_pages.lease import LEASE_SETTINGS

SETUP = {
    "control.address": "control.example",
    "control.port": 22,
    "control.username": "deploy",
    "chat_network_pool": "10.200.0.0/16",
    "dns_server": "192.0.2.53",
    "protected_cidrs": ["198.51.100.7/24", "192.0.2.0/24"],
    "slots": 2,
}


def test_each_field_of_a_form_has_a_setting() -> None:
    fields = {f"{form.name}.{path}" for form in COMPUTE_FORMS.values() for path in form.fields}
    assert set(settings_of("compute")) == fields | {SSH_KEY}
    assert len(fields) == 21


def test_a_setting_has_the_limits_of_its_field() -> None:
    declared = settings_of("compute")
    duration = declared["cloudlab.duration"]
    assert (duration.default, duration.minimum, duration.maximum) == (4, 1, 168)
    assert declared["chameleon.ssh_username"].default == "cc"
    assert declared["cloudlab.project"].maximum_length == 128
    types = declared["cloudlab.node_types"]
    assert types.comma_separated and types.default.startswith("r6615, c6620")
    assert {key for key, setting in declared.items() if setting.ordered} == {
        "cloudlab.node_types",
        "chameleon.node_types",
    }


def test_a_list_is_entered_as_a_text() -> None:
    changes = {
        "cloudlab.node_types": " c6525-25g,r650 ,",
        "server_setup.dns_server": "",
        "chameleon.image": " CC-Ubuntu24.04 ",
        "cloudlab.duration": None,
        SSH_KEY: "",
    }
    [edit], refusals = checked_edits([Edit("compute", changes)])
    assert refusals == []
    assert edit.changes == {
        "cloudlab.node_types": ["c6525-25g", "r650"],
        "server_setup.dns_server": None,
        "chameleon.image": "CC-Ubuntu24.04",
        "cloudlab.duration": None,
        SSH_KEY: None,
    }


@pytest.mark.parametrize("value", [0, 169, "4", True, 1.5])
def test_a_number_outside_its_limits_is_refused_alone(value) -> None:
    _, [refusal] = checked_edits([Edit("compute", {"cloudlab.duration": value})])
    assert refusal.message.startswith("Invalid value for Lease length")


def test_auto_scaling_has_no_setting_that_replaces_a_node() -> None:
    left_out = {"rotation_enabled": True, "node_types": "r650", "max_node_age_seconds": 86400}
    changes = {f"renewal_policy.{key}": value for key, value in left_out.items()}
    [edit], refusals = checked_edits([Edit("autoscaling", changes)])
    assert edit.changes == {}
    assert {refusal.key for refusal in refusals} == changes.keys()


def test_a_form_is_checked_and_written_by_its_model() -> None:
    form = COMPUTE_FORMS["server_setup"]
    written, refused = form.check(SETUP)
    assert refused == {}
    assert written["protected_cidrs"] == ["192.0.2.0/24", "198.51.100.0/24"]
    assert flattened(nested(written)) == written
    # Before every value is entered.
    assert form.check({"slots": 3}) == ({"slots": 3}, {})
    assert form.check({"control.port": 70000, "slots": 3})[1].keys() == {"control.port"}
    assert form.check({**SETUP, "dns_server": "10.200.0.1"})[1] == {
        "dns_server": "The DNS server must be outside the sandbox networks."
    }
    refused = COMPUTE_FORMS["cloudlab"].check({"node_types": ["r650", "a b"]})[1]
    assert refused.keys() == {"node_types"}


@pytest.mark.parametrize(
    ("provider", "path", "value"),
    [
        ("cloudlab", "node_types", ["r6615", "r6615"]),
        ("cloudlab", "node_type_binding", "invalid.parameter"),
        # Longer than an SSH connection's user may be: the server would be created and billed, then
        # refused.
        ("cloudlab", "ssh_username", "u" * 65),
        ("chameleon", "duration", 169),
        ("chameleon", "node_types", ["compute_zen3", "compute_zen3"]),
        ("chameleon", "image", "x; rm -rf /"),
        ("chameleon", "ssh_username", "1root"),
        ("chameleon", "ssh_username", "u" * 65),
    ],
)
def test_a_default_that_a_provider_would_refuse_is_refused(provider, path, value) -> None:
    assert COMPUTE_FORMS[provider].check({path: value})[1].keys() == {path}


def test_each_value_of_the_pool_has_a_setting(monkeypatch) -> None:
    adopt_settings(monkeypatch, {"compute.cloudlab_api_url": "https://portal.example.org"})
    registry = build_registry(resolver=SimpleNamespace(), transport=SimpleNamespace())
    declared = settings_of("autoscaling")
    of_providers = {key for key in declared if provider_of(key) is not None}
    assert declared.keys() - of_providers == POOL.fields.keys()
    offered = {
        f"{provider}.{field['key']}"
        for provider in PROVIDER_DEFAULTS
        for field in registry.get(provider).fields
        if "provision" in field.get("modes", ("provision",))
    }
    # A pool names each server itself, and its servers always register.
    assert offered - of_providers == {
        f"{provider}.{key}" for provider in PROVIDER_DEFAULTS for key in ("name", "host_key_source")
    }
    assert of_providers <= offered


def test_the_pool_can_use_every_provider_that_rents_servers(monkeypatch) -> None:
    """Under the name the provider has everywhere."""
    adopt_settings(monkeypatch, {"compute.cloudlab_api_url": "https://portal.example.org"})
    registry = build_registry(resolver=SimpleNamespace(), transport=SimpleNamespace())
    assert settings_of("autoscaling")["provider_id"].choices == {
        entry.id: entry.label
        for entry in registry.entries.values()
        if "provision" in entry.provider.capabilities().acquisition_modes
    }


def test_the_pool_starts_from_the_same_settings_as_a_new_server() -> None:
    compute, pool = settings_of("compute"), settings_of("autoscaling")
    shared = {key for key, setting in pool.items() if setting.default_from == "compute"}
    assert {key for key in pool if provider_of(key)} - shared == {POOL_GROUP, POOL_PARAMETERS}
    assert shared == {key for key in compute if provider_of(key)}
    for key in shared:
        ours, theirs = (
            (one.kind, one.minimum, one.maximum, one.maximum_length, one.comma_separated, one.unit)
            for one in (pool[key], compute[key])
        )
        assert ours == theirs, key


def test_a_policy_is_the_same_after_it_was_taken_apart() -> None:
    policy = CloudLabAutoscalingPolicy(
        provider_id="chameleon",
        connection_id="chi",
        configuration={"duration": 5, "node_types": []},
    ).model_dump(mode="json")
    flat = flattened_pool(policy)
    assert (flat["chameleon.duration"], flat["chameleon.node_types"]) == (5, [])
    assert CloudLabAutoscalingPolicy(**nested_pool(flat)).model_dump(mode="json") == policy
    # Only the provider in use has a place.
    assert nested_pool({**flat, "provider_id": "cloudlab"})["configuration"] == {}


def test_each_value_of_a_lease_has_a_setting() -> None:
    assert LEASE_SETTINGS.keys() == LEASE.fields.keys()
