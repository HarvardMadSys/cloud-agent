"""The Kilo build in the sandbox image is bounded, and only a stall is retried."""

import os
import re
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "deploy/sandbox/build-kilo.sh"


def _build(tmp_path: Path, bun: str) -> tuple[int, int]:
    """Run the script's build part with `bun` as given; its exit status and the attempts made."""
    part = re.search(r"^build_cli\(\) \{.*?^fi$", SCRIPT.read_text(), re.DOTALL | re.MULTILINE)
    assert part, "the build part of build-kilo.sh moved"
    short = part[0].replace("--kill-after=10s 5m", "--kill-after=0.2s 0.5s")
    assert short != part[0]
    stub = tmp_path / "bun"
    stub.write_text(f"#!/bin/bash\necho attempt >> '{tmp_path}/attempts'\n{bun}\n")
    stub.chmod(0o755)
    # To a file: the `timeout` of the Rust coreutils kills the build and not what the build started,
    # which would keep a pipe open after the script has ended.
    with (tmp_path / "output").open("wb") as output:
        done = subprocess.run(
            ["bash", "-c", f'set -euo pipefail\nPATH="{tmp_path}:$PATH"\n{short}'],
            env={**os.environ, "KILO_BWRAP_CACHE": str(tmp_path / "bubblewrap")},
            stdout=output,
            stderr=output,
            timeout=20,
        )
    return done.returncode, len((tmp_path / "attempts").read_text().splitlines())


@pytest.mark.parametrize(
    ("bun", "expected"),
    [
        pytest.param("exit 0", (0, 1), id="builds"),
        pytest.param("exit 3", (3, 1), id="a-real-failure-is-not-retried"),
        pytest.param(
            '[ "$(wc -l < "$(dirname "$0")/attempts")" -gt 1 ] || sleep 30',
            (0, 2),
            id="a-stall-is-retried",
        ),
        pytest.param("sleep 30", (124, 2), id="two-stalls-fail"),
        pytest.param("trap '' TERM; sleep 30 & wait; sleep 30", (137, 2), id="ignores-term"),
    ],
)
def test_a_stalled_build_ends_and_is_tried_once_more(tmp_path, bun, expected):
    assert _build(tmp_path, bun) == expected


def test_the_second_try_does_not_reuse_a_half_extracted_source(tmp_path):
    # As bubblewrap.ts does, which takes the source folder as whole when it exists.
    bun = '[ ! -e "$KILO_BWRAP_CACHE" ] || exit 9; mkdir "$KILO_BWRAP_CACHE"'
    stall = '[ "$(wc -l < "$(dirname "$0")/attempts")" -gt 1 ] || sleep 30'
    assert _build(tmp_path, f"{bun}; {stall}") == (0, 2)
