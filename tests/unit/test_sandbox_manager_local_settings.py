"""The Sandbox Manager's own setting values before the runner pushes the admin's."""

from __future__ import annotations

import pytest

from cloud_agent_host.sandbox_manager import _local_settings
from cloud_agent_shared.host_settings import SANDBOX_MANAGER_SETTING_KEYS, default_values


def test_the_sandbox_managers_local_values_keep_each_settings_rule(monkeypatch):
    """A clock takes any positive number, even under the admin minimum; other settings, bounds."""
    monkeypatch.setenv("AGENT_CHAT_IDLE_TIMEOUT_S", "15")
    monkeypatch.setenv("AGENT_TERMINAL_IDLE_TTL_SECONDS", "0.5")
    monkeypatch.setenv("AGENT_TERMINAL_HARD_TTL_SECONDS", "")
    monkeypatch.setenv("AGENT_TERMINAL_MAX_SESSIONS", "4096")
    # Outside its bounds, and not a whole number: both keep the default.
    monkeypatch.setenv("AGENT_TERMINAL_INPUT_MAX_KIB", "0")
    monkeypatch.setenv("AGENT_TERMINAL_BUFFER_MAX_MIB", "2.5")

    local = _local_settings()

    assert local == {
        **default_values(SANDBOX_MANAGER_SETTING_KEYS),
        "chat_idle_timeout_s": 15.0,
        "terminal_idle_ttl_s": 0.5,
        "terminal_max_sessions": 4096,
    }
    assert isinstance(local["terminal_hard_ttl_s"], float)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AGENT_CHAT_IDLE_TIMEOUT_S", "0"),
        ("AGENT_TERMINAL_IDLE_TTL_SECONDS", "-1"),
        ("AGENT_TERMINAL_HARD_TTL_SECONDS", "soon"),
        ("AGENT_TERMINAL_MAX_SESSIONS", "4097"),
        ("AGENT_TERMINAL_MAX_SESSIONS", "many"),
    ],
)
def test_an_unusable_local_clock_or_terminal_limit_stops_the_sandbox_manager(
    monkeypatch, name, value
):
    monkeypatch.setenv(name, value)

    with pytest.raises(ValueError):
        _local_settings()
