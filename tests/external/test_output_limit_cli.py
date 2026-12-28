"""The pinned pi, OpenCode and Kilo ask again when the provider refuses the answer's length.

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

import pytest

pytestmark = pytest.mark.external
_SUPPORT = pathlib.Path(__file__).resolve().parents[1] / "support"


@pytest.mark.parametrize("runtime", ["pi", "opencode", "kilo"])
def test_the_cli_answers_on_a_model_that_refuses_what_it_first_asks_for(runtime) -> None:
    image = os.environ.get("MCP_TEST_SANDBOX_IMAGE")
    if not image:
        pytest.skip("set MCP_TEST_SANDBOX_IMAGE to the sandbox image under test")
    script = 'export HOME=/tmp/home; mkdir -p "$HOME"; cd "$HOME"; exec python3 "$0" "$1"'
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
        ],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert ran.returncode == 0, ran.stderr[-4000:]
    seen = json.loads(ran.stdout)
    assert "the answer" in seen["said"], seen
    assert seen["asked"][-1] == {"max_completion_tokens": 8192}
    # Each reason is refused once, whichever requests the CLI sends beside the answer.
    assert sum("max_tokens" in limits for limits in seen["asked"]) <= 2
