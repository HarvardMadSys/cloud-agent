"""What a configuration change's audit record says, and what it never says."""

from __future__ import annotations

import json

from cloud_agent import settings
from cloud_agent.domain.audited_changes import audited_changes
from cloud_agent.domain.configuration import Edit
from cloud_agent.storage._sql.documents import ApplicationDocument


def test_only_the_fields_that_differ_are_recorded() -> None:
    assert audited_changes({"kept": 1, "changed": 2, "gone": 3}, {"kept": 1, "changed": 4}) == {
        "changed": {"previous": 2, "value": 4},
        "gone": {"previous": 3, "value": None},
    }


def test_a_nested_form_is_recorded_field_by_field() -> None:
    previous = {"renewal": {"enabled": False, "reason": ""}, "types": ["a"]}
    current = {"renewal": {"enabled": True, "reason": ""}, "types": ["a", "b"]}
    assert audited_changes(previous, current) == {
        "renewal.enabled": {"previous": False, "value": True},
        "types": {"previous": ["a"], "value": ["a", "b"]},
    }


def test_a_field_nobody_saved_reads_as_its_default() -> None:
    unset = {"duration": 4, "renewal": {"enabled": False}}
    assert audited_changes({}, {"duration": 12, "renewal": {"enabled": False}}, unset=unset) == {
        "duration": {"previous": 4, "value": 12}
    }
    assert audited_changes({"duration": 12}, {}, unset=unset) == {
        "duration": {"previous": 12, "value": 4}
    }


def test_a_secret_is_never_looked_into() -> None:
    stored, replaced = {"ciphertext": "old"}, {"ciphertext": "new"}
    for old, new, recorded in (
        (None, stored, {"secret": True, "previous": False, "value": True}),
        (stored, replaced, {"secret": True, "previous": True, "value": True}),
        (stored, None, {"secret": True, "previous": True, "value": False}),
    ):
        assert audited_changes({"key": old}, {"key": new}, secrets={"key"}) == {"key": recorded}
    # Never saved, then saved as cleared: there was no secret before or after.
    assert audited_changes({}, {"key": None}, secrets={"key"}) == {}


def test_a_secret_inside_a_form_is_named_by_its_path() -> None:
    changes = audited_changes(
        {"configuration": {"project": "a", "bindings": {}}},
        {"configuration": {"project": "b", "bindings": {"password": "canary"}}},
        secrets={"configuration.bindings"},
    )
    assert changes == {
        "configuration.bindings": {"secret": True, "previous": False, "value": True},
        "configuration.project": {"previous": "a", "value": "b"},
    }


def test_every_change_of_a_long_text_shows() -> None:
    change = audited_changes({"text": "a" * 50_000}, {"text": "a" * 49_999 + "b"})["text"]
    assert change["previous"] != change["value"]
    for recorded in change.values():
        assert recorded.startswith("a" * 4096 + "… (50,000 characters, SHA-256 ")
        assert len(recorded) < 4200


def test_a_list_of_usual_length_is_recorded_in_full() -> None:
    addresses = ",".join(f"person{number}@example.edu" for number in range(100))
    longer = f"{addresses},new@example.edu"
    assert audited_changes({"to": addresses}, {"to": longer}) == {
        "to": {"previous": addresses, "value": longer}
    }


def test_no_secret_setting_reaches_the_record() -> None:
    """Every setting declared secret, in the form the store keeps it."""
    secrets = [setting for setting in settings.SETTINGS if setting.secret]
    assert secrets
    saved = {setting.key: {"ciphertext": "stored-canary"} for setting in secrets}
    replaced = {setting.key: {"ciphertext": "replacing-canary"} for setting in secrets}

    document = ApplicationDocument(Edit("application", {**replaced, "max_attempts": 2}))
    document.before, document.after = saved, dict(document.edit.changes)
    recorded = document.changes

    assert recorded.pop("max_attempts") == {
        "previous": settings.SETTINGS_BY_KEY["max_attempts"].default,
        "value": 2,
    }
    assert recorded == {
        setting.key: {"secret": True, "previous": True, "value": True} for setting in secrets
    }
    assert "canary" not in json.dumps(recorded)
