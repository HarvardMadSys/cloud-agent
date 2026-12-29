"""The compute values as settings: a declaration for each field, and what the models refuse."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from tests.support.saved_settings import adopt_settings

from cloud_agent.application.configuration import checked_edits
from cloud_agent.domain.compute_forms import COMPUTE_FORMS, POOL, SSH_KEY, flattened, nested
from cloud_agent.domain.configuration import Edit
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent.settings_pages import settings_of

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


def test_each_value_of_the_pool_has_a_setting(monkeypatch) -> None:
    adopt_settings(monkeypatch, {"compute.cloudlab_api_url": "https://portal.example.org"})
    registry = build_registry(resolver=SimpleNamespace(), transport=SimpleNamespace())
    declared = settings_of("autoscaling")
    configuration = {key for key in declared if key.startswith("configuration.")}
    assert declared.keys() - configuration == POOL.fields.keys()
    offered = {
        f"configuration.{field['key']}"
        for provider in ("cloudlab", "chameleon")
        for field in registry.get(provider).fields
        if "provision" in field.get("modes", ("provision",))
    }
    # A pool names each server itself, and its servers always register.
    assert offered - configuration == {"configuration.name", "configuration.host_key_source"}
    assert configuration <= offered
