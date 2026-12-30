"""What a configuration change's audit record says, and what it never says."""

from __future__ import annotations

import json

import pytest

from cloud_agent import settings
from cloud_agent.domain.audited_changes import (
    audited_changes,
    recorded_changes,
    recorded_value,
    start_and_length,
)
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


def _read(details: dict) -> list[tuple]:
    return [(one.key, one.previous, one.value) for one in recorded_changes(details)]


def test_what_is_recorded_is_read_back() -> None:
    changes = audited_changes(
        {"kept": 1, "limit": 2, "key": None}, {"kept": 1, "limit": 4, "key": "new"}, secrets={"key"}
    )
    assert _read({"revision": 3, "changes": changes}) == [("key", False, True), ("limit", 2, 4)]
    assert [one.secret for one in recorded_changes({"changes": changes})] == [True, False]


@pytest.mark.parametrize("word", [True, "[redacted]"])
def test_a_secret_was_set_replaced_or_removed(word) -> None:
    nothing = False if word is True else None
    marked = {"secret": True} if word is True else {}
    details = {
        "changes": {
            "set": {**marked, "previous": nothing, "value": word},
            "replaced": {**marked, "previous": word, "value": word},
            "removed": {**marked, "previous": word, "value": nothing},
            "untouched": {**marked, "previous": nothing, "value": nothing},
        }
    }
    assert _read(details) == [
        ("set", False, True),
        ("replaced", True, True),
        ("removed", True, False),
    ]


def test_new_values_alone_say_that_the_previous_ones_are_not_known() -> None:
    [change] = recorded_changes({"revision": 2, "changes": {"pgadmin_url": "http://pgadmin:5050"}})
    assert (change.has_previous, change.previous, change.value) == (
        False,
        None,
        "http://pgadmin:5050",
    )


def test_old_values_beside_the_new_ones() -> None:
    details = {
        "host": "cedar",
        "changes": {"agent_timeout_s": 7200, "terminal_limit": None, "same": 1},
        "old_values": {"agent_timeout_s": 3600, "terminal_limit": 4, "same": 1},
    }
    assert _read(details) == [("agent_timeout_s", 3600, 7200), ("terminal_limit", 4, None)]


def test_an_account_state_before_and_after() -> None:
    state = {"status": "active", "admission": "pending", "is_admin": False}
    approved = {"from": state, "to": {**state, "admission": "approved"}, "version": 3}
    assert _read(approved) == [("admission", "pending", "approved")]
    [change] = recorded_changes({"to": {"status": "active"}})
    assert (change.key, change.has_previous) == ("status", False)
    [change] = recorded_changes({"to": 4})
    assert (change.key, change.has_previous) == ("value", False)


def test_old_and_new_of_one_name_as_a_value_or_as_a_form() -> None:
    details = {
        "runtime": "codex",
        "old_version": "0.40.0",
        "new_version": None,
        "old_revision": 2,
        "new_revision": 3,
        "old_settings": {"enabled": False, "region": "us-east-1"},
        "new_settings": {"enabled": True, "region": "us-east-1", "kms_key_arn": "arn"},
    }
    assert _read(details) == [
        ("version", "0.40.0", None),
        ("enabled", False, True),
        ("kms_key_arn", None, "arn"),
    ]


def test_a_field_that_is_named_twice_is_told_by_the_last() -> None:
    details = {
        "changes": {"slots": {"previous": 2, "value": 3}},
        "old_slots": 2,
        "new_slots": 4,
    }
    assert _read(details) == [("slots", 2, 4)]


def test_a_text_is_cut_once_and_one_recorded_whole_is_not_cut() -> None:
    text = "a" * 5000
    cut = recorded_value(text)
    assert (start_and_length(text), start_and_length(cut)) == (None, ("a" * 4096, 5000))
    assert recorded_value(cut) == cut


@pytest.mark.parametrize(
    "details", [{}, {"host": "cedar", "old_slots": 4}, {"sandbox_id": "asbx_1", "request_id": "r"}]
)
def test_details_that_record_no_change(details) -> None:
    assert recorded_changes(details) == []
