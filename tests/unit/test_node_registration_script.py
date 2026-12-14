"""The node-registration script is the same for every provider that runs it."""

from __future__ import annotations

import ast
from pathlib import Path

from cloud_agent.providers.compute.node_registration import REGISTER_SCRIPT

ROOT = Path(__file__).resolve().parents[2]


def test_cloudlab_profile_carries_the_shared_registration_script():
    profile = ROOT / "deploy" / "cloudlab" / "cloud-agent-node.py"
    tree = ast.parse(profile.read_text())
    scripts = [
        node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id == "REGISTER"
        and isinstance(node.value, ast.Constant)
    ]
    assert scripts == [REGISTER_SCRIPT]
