"""A host's own value for each runtime setting: what it parses, refuses and says."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from cloud_agent_host import session_lifecycle
from cloud_agent_host.service import local_settings

_MIB = 1024 * 1024


@pytest.fixture(autouse=True)
def _no_host_values(monkeypatch) -> None:
    for setting in local_settings.HOST_SETTINGS_BY_KEY.values():
        monkeypatch.delenv(setting.env, raising=False)


def test_with_nothing_set_every_local_value_is_the_built_in_default() -> None:
    values = local_settings._runner_local_settings()

    assert values == {
        "agent_timeout_s": 7200.0,
        "lease_ttl_s": 120.0,
        "chat_idle_timeout_s": 1800.0,
        "source_import_max_mib": 1024,
        "storage_min_available_mib": 5120.0,
        "shared_resident_capacity": 8,
        "restore_points_per_sandbox": 0,
        "sandbox_cpu_millicores": 2000,
        "sandbox_memory_mib": 4096,
        "sandbox_disk_mib": 0,
    }
    floats = {key for key, value in values.items() if isinstance(value, float)}
    assert floats == {
        "agent_timeout_s",
        "chat_idle_timeout_s",
        "storage_min_available_mib",
    }


_NUMBERS = [
    ("AGENT_TIMEOUT_S", lambda: local_settings.host_setting("agent_timeout_s", None), 7200.0),
    (
        "AGENT_CHAT_IDLE_TIMEOUT_S",
        lambda: local_settings.host_setting("chat_idle_timeout_s", None),
        1800.0,
    ),
    (
        "AGENT_STORAGE_MIN_AVAILABLE_MIB",
        lambda: local_settings._runner_local_settings()["storage_min_available_mib"],
        5120.0,
    ),
]


@pytest.mark.parametrize(("name", "read", "default"), _NUMBERS)
def test_a_number_is_taken_as_it_is_and_anything_else_is_the_default(
    monkeypatch, capsys, name, read, default
) -> None:
    """These are not held to the admin bounds or to whole numbers."""
    for raw, expected in ((" 1.5 ", 1.5), ("0", 0.0), ("-3", -3.0), ("1e9", 1e9), ("", default)):
        monkeypatch.setenv(name, raw)
        assert read() == expected
    assert capsys.readouterr().err == ""

    for raw in ("2h", " "):
        monkeypatch.setenv(name, raw)
        assert read() == default
        assert capsys.readouterr().err == f"ignoring {name}={raw!r}: not a number\n"


_WHOLE_NUMBERS = [
    (
        "AGENT_SHARED_RESIDENT_CAPACITY",
        lambda: local_settings.host_setting("shared_resident_capacity", None),
        8,
        ("2", "128"),
        ("1", "129", "-1", "8.0", "eight"),
        "not a whole number from 2 through 128",
    ),
    (
        "AGENT_SOURCE_IMPORT_MAX_MIB",
        lambda: local_settings.source_import_max_bytes({}) / _MIB,
        1024,
        ("1", "65536"),
        ("0", "65537", "-1", "8.0", "4G"),
        "not a whole number of MiB from 1 through 65536",
    ),
]


@pytest.mark.parametrize(
    ("name", "read", "default", "usable", "unusable", "reason"), _WHOLE_NUMBERS
)
def test_a_whole_number_outside_its_bounds_is_the_default(
    monkeypatch, capsys, name, read, default, usable, unusable, reason
) -> None:
    for raw in usable:
        monkeypatch.setenv(name, f" {raw} ")
        assert read() == int(raw)
    for raw in ("", "  "):
        monkeypatch.setenv(name, raw)
        assert read() == default
    assert capsys.readouterr().err == ""

    for raw in unusable:
        # The message quotes the value without the space around it.
        monkeypatch.setenv(name, f" {raw} ")
        assert read() == default
        assert capsys.readouterr().err == f"ignoring {name}={raw!r}: {reason}\n"


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        ("lots", "Memory (AGENT_SANDBOX_MEMORY_MIB) must be a whole number"),
        (
            "127",
            "Memory (AGENT_SANDBOX_MEMORY_MIB) must be a whole number from 128 through 1048576 MiB",
        ),
    ],
)
def test_an_unusable_sandbox_resource_is_refused(monkeypatch, raw, message) -> None:
    monkeypatch.setenv("AGENT_SANDBOX_MEMORY_MIB", raw)
    with pytest.raises(ValueError) as refused:
        local_settings.host_setting("sandbox_memory_mib", {})
    assert str(refused.value) == message


def test_a_turns_storage_reserve_falls_back_to_the_hosts_own(monkeypatch, capsys) -> None:
    seen: list[float] = []
    monkeypatch.setattr(
        local_settings, "new_sandbox_storage_error", lambda *, minimum_mib: seen.append(minimum_mib)
    )
    job = SimpleNamespace(thread_sandbox=None)
    local_settings._new_sandbox_storage_error(job, {"storage_min_available_mib": 0})
    local_settings._new_sandbox_storage_error(job, None)
    monkeypatch.setenv("AGENT_STORAGE_MIN_AVAILABLE_MIB", "2048")
    local_settings._new_sandbox_storage_error(job, {})
    monkeypatch.setenv("AGENT_STORAGE_MIN_AVAILABLE_MIB", "2G")
    local_settings._new_sandbox_storage_error(job, {})

    assert seen == [0, 5120.0, 2048.0, 5120.0]
    assert (
        capsys.readouterr().err == "ignoring AGENT_STORAGE_MIN_AVAILABLE_MIB='2G': not a number\n"
    )


def test_a_turns_value_comes_before_the_hosts_own(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_SHARED_RESIDENT_CAPACITY", "16")
    monkeypatch.setenv("AGENT_SANDBOX_MEMORY_MIB", "lots")
    turn = {"shared_resident_capacity": 32.0, "sandbox_memory_mib": 8192.0}

    assert local_settings.host_setting("shared_resident_capacity", turn) == 32
    assert local_settings.host_setting("shared_resident_capacity", {}) == 16
    assert local_settings.host_setting("sandbox_memory_mib", turn) == 8192
    # A turn's sandbox limit is held to the same bounds as the host's own.
    with pytest.raises(ValueError, match="from 128 through 1048576 MiB"):
        local_settings.host_setting("sandbox_memory_mib", {"sandbox_memory_mib": 64.0})


def test_chat_idle_timeout_has_one_canonical_setting(monkeypatch):
    monkeypatch.setenv("AGENT_SESSION_IDLE_TIMEOUT_S", "12")
    monkeypatch.delenv("AGENT_CHAT_IDLE_TIMEOUT_S", raising=False)
    assert (
        local_settings.host_setting("chat_idle_timeout_s", None)
        == session_lifecycle.DEFAULT_CHAT_IDLE_TIMEOUT_S
    )

    monkeypatch.setenv("AGENT_CHAT_IDLE_TIMEOUT_S", "34")
    assert local_settings.host_setting("chat_idle_timeout_s", None) == 34
