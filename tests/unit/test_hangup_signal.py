"""The programs that tests start end by a hang-up, however the test run was started."""

from __future__ import annotations

import signal
import subprocess
import sys
from pathlib import Path


def test_a_started_program_ends_by_a_hangup() -> None:
    ended = subprocess.run(["sh", "-c", "kill -HUP $$"], check=False)
    assert ended.returncode == -signal.SIGHUP


def test_a_run_that_ignores_hangups_gives_its_programs_the_default_action() -> None:
    script = (
        "import os, signal, subprocess, sys\n"
        "signal.signal(signal.SIGHUP, signal.SIG_IGN)\n"
        "from tests.conftest import pytest_configure\n"
        "pytest_configure()\n"
        "os.kill(os.getpid(), signal.SIGHUP)\n"
        "ended = subprocess.run(['sh', '-c', 'kill -HUP $$'], check=False)\n"
        "sys.exit(0 if ended.returncode == -signal.SIGHUP else 1)\n"
    )
    root = Path(__file__).resolve().parents[2]
    run = subprocess.run([sys.executable, "-c", script], check=False, capture_output=True, cwd=root)
    assert run.returncode == 0, run.stderr.decode()
