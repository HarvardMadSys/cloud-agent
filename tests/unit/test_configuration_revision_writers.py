"""A statement that writes a saved configuration value raises the revision of its document."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import cloud_agent

_PACKAGE = Path(cloud_agent.__file__).parent

#: Each configuration column, by table, with the revision that counts its changes.
_REVISIONS = {
    ("agent_runner_policy", "host_settings"): "host_settings_revision",
    ("agent_runner_policy", "active_host"): "host_settings_revision",
    ("agent_runner_policy", "compute_defaults"): "compute_defaults_revision",
    ("agent_runner_hosts", "settings_desired"): "settings_revision",
    ("agent_runner_hosts", "slots_desired"): "settings_revision",
    ("agent_compute_allocations", "policy"): "policy_revision",
    ("agent_compute_allocations", "management_mode"): "policy_revision",
}

#: The tables whose new rows start at a number of their own, so only an ``UPDATE`` raises it.
_NUMBERED_FROM_THE_START = {"agent_compute_allocations"}

#: The statements that raise none, by file and column, and why.
_WITHOUT_A_REVISION = {
    # That a setup finished is no value an administrator sets.
    ("storage/repositories/compute/profiles.py", "compute_defaults"),
}


def _statements(source: str) -> list[str]:
    """Every string of a module; what an f-string inserts reads as ``?``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.JoinedStr):
            found.append(
                "".join(
                    part.value if isinstance(part, ast.Constant) else "?" for part in node.values
                )
            )
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            found.append(node.value)
    return found


def _values_without_a_revision(statement: str) -> set[str]:
    """The configuration columns a statement writes without raising their revision."""
    return {
        column
        for (table, column), revision in _REVISIONS.items()
        if not (table in _NUMBERED_FROM_THE_START and re.search(rf"\bINTO\s+{table}\b", statement))
        and re.search(rf"\b(UPDATE|INTO)\s+{table}\b", statement)
        and re.search(rf"\b{column}\s*=(?!=)|INTO\s+{table}\s*\([^)]*\b{column}\b", statement)
        and not re.search(rf"\b{revision}\s*=.*\b{revision}\s*\+", statement, re.DOTALL)
    }


def test_each_write_of_a_configuration_value_raises_its_revision() -> None:
    found = {
        (str(path.relative_to(_PACKAGE)), column)
        for path in sorted(_PACKAGE.rglob("*.py"))
        for statement in _statements(path.read_text())
        for column in _values_without_a_revision(statement)
    }
    assert found == _WITHOUT_A_REVISION


@pytest.mark.parametrize(
    ("statement", "columns"),
    [
        ("UPDATE agent_runner_hosts SET slots_desired=$2 WHERE host=$1", {"slots_desired"}),
        (
            "INSERT INTO agent_runner_policy (id, active_host) VALUES (TRUE, $1) ON CONFLICT "
            "(id) DO UPDATE SET active_host = EXCLUDED.active_host",
            {"active_host"},
        ),
        (
            "UPDATE agent_runner_hosts SET slots_desired=$2, settings_revision="
            "settings_revision+1 WHERE host=$1",
            set(),
        ),
        ("UPDATE agent_compute_allocations a SET policy=$1", {"policy"}),
        ("INSERT INTO agent_compute_allocations (id, policy) VALUES ($1, $2)", set()),
        ("UPDATE agent_runner_hosts SET draining=TRUE WHERE slots_total=$1", set()),
    ],
)
def test_the_check_reads_a_statement(statement: str, columns: set[str]) -> None:
    assert _values_without_a_revision(statement) == columns
