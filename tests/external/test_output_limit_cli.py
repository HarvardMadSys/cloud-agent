"""The pinned pi, OpenCode and Kilo ask again when the provider refuses what they ask for.

Their wrappers load ``provider-refusals.ts``, OpenCode's and Kilo's by a variable of the Bun
runtime that a new version may drop. By hand: ``MCP_TEST_SANDBOX_IMAGE=<image> pytest -m
external tests/external/test_output_limit_cli.py``. Only the model is fake. The script's
rules are in ``tests/unit/test_output_limit.py``.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
from typing import Any

import pytest

pytestmark = pytest.mark.external
_SUPPORT = pathlib.Path(__file__).resolve().parents[1] / "support"


def _run(runtime: str, model: str) -> dict[str, Any]:
    image = os.environ.get("MCP_TEST_SANDBOX_IMAGE")
    if not image:
        pytest.skip("set MCP_TEST_SANDBOX_IMAGE to the sandbox image under test")
    script = 'export HOME=/tmp/home; mkdir -p "$HOME"; cd "$HOME"; exec python3 "$0" "$@"'
    ran = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{_SUPPORT}:/support:ro",
            "--entrypoint",
            "bash",
            image,
            "-c",
            script,
            "/support/output_limit_probe.py",
            runtime,
            model,
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert ran.returncode == 0, ran.stderr[-4000:]
    seen = json.loads(ran.stdout)
    assert "the answer" in seen["said"], seen
    return seen


@pytest.mark.parametrize("runtime", ["pi", "opencode", "kilo"])
def test_the_cli_answers_on_a_model_that_refuses_what_it_first_asks_for(runtime) -> None:
    seen = _run(runtime, "m")
    assert seen["asked"][-1] == {"max_completion_tokens": 8192}
    # Each reason is refused once, whichever requests the CLI sends beside the answer.
    assert sum("max_tokens" in limits for limits in seen["asked"]) <= 2


@pytest.mark.parametrize("runtime", ["opencode", "kilo"])
def test_the_cli_answers_on_a_model_that_takes_no_level_beside_tools(runtime) -> None:
    levels = _run(runtime, "gpt-5.6-sol")["levels"]
    assert levels[0] and levels[-1] is None
