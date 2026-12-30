"""Every event that the platform adds to a turn is known not to be the agent's."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import cloud_agent_host.turn
from cloud_agent.domain import notices
from cloud_agent.domain.attempt_totals import PLATFORM_EVENTS

#: The agent runs from the one and until the other.
OF_THE_AGENT = {"turn_started", "cancelled_by_owner"}


def _names_said(module: str, path: Path) -> set[str]:
    """The names of the lifecycle events and notices that the module at ``path`` makes."""
    values = vars(importlib.import_module(module))
    said: list[ast.expr] = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Call):
            called = node.func.attr if isinstance(node.func, ast.Attribute) else node.func
            if called == "_lifecycle":
                said.append(node.args[0])
            elif isinstance(called, ast.Name) and called.id == "Notice":
                said += [given.value for given in node.keywords if given.arg == "name"]
        elif isinstance(node, ast.Dict):
            said += [
                value
                for key, value in zip(node.keys, node.values, strict=True)
                if isinstance(key, ast.Constant)
                and key.value == "phase"
                # What ``_lifecycle`` itself is given.
                and not (isinstance(value, ast.Name) and value.id == "phase")
            ]
    return {eval(ast.unparse(name), values) for name in said}


def test_no_event_of_the_platform_counts_as_the_agents_time() -> None:
    folder = Path(cloud_agent_host.turn.__path__[0])
    hosts = set().union(
        *(_names_said(f"cloud_agent_host.turn.{path.stem}", path) for path in folder.glob("*.py"))
    )
    control_planes = _names_said(notices.__name__, Path(notices.__file__))
    assert {"started", "shared_workspace_settled", "subscription_signed_in"} <= hosts
    assert {"attempt_superseded", "sandbox_incident"} <= control_planes
    assert hosts | control_planes <= PLATFORM_EVENTS | OF_THE_AGENT, (
        "Name a new event of the platform in PLATFORM_EVENTS, or its time counts as the model's."
    )
