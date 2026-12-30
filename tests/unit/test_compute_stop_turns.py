"""A stop and a deployment on one node, as processes: who goes on when a connection was lost.

An SSH client that gives up ends nothing on the node: sshd sends the script no signal.
"""

from __future__ import annotations

import fcntl
import io
import json
import os
import subprocess
import sys
import tarfile
import time
from typing import TYPE_CHECKING

import pytest

from cloud_agent.providers.compute.host_bootstrap import _DEPLOY, _STOP

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

IDENTITY = {"allocation_id": "a", "node_id": "n", "host": "h", "deployment_sha": "a" * 40}

# A node kept in $M: `active` while its daemons run, and one file for each running container. The
# sandbox manager takes until `drained` to stop its sandboxes.
DOCKER = r"""#!/bin/bash
[ -e $M/active ] || exit 1
case "$1" in
inspect) [ -e $M/no-inspect ] && exit 1; cat $M/state 2>/dev/null || echo "0 false"; exit 0;;
ps) ended=; [ "$2" = -a ] && ended=$(ls -d $M/ended/* 2>/dev/null)
    for f in $M/c/* $ended; do [ -e "$f" ] || continue; name=${f##*/}
      case "$*" in *service=*) [[ "$*" == *service=${name%%.*}* ]] && echo $name;; *) echo $name;; esac
    done; exit 0;;
stop) if [ -s $M/refusals ]; then sed -i 1d $M/refusals; echo "Error" >&2; exit 1; fi
      shift; [ "$1" = -t ] && shift 2
      for name in "$@"; do
        if [[ $name == sandbox-manager.* ]]; then
          touch $M/draining
          while [ -e $M/c/$name ] && [ ! -e $M/drained ]; do sleep .02; done
        fi
        [ -e $M/c/$name ] && mv $M/c/$name $M/ended/
      done; exit 0;;
esac
"""
SYSTEMCTL = r"""#!/bin/bash
case "$1" in
is-active) [ -e $M/active ];;
stop) rm -f $M/active $M/c/*;;
start) touch $M/active;;
esac
"""
# Of the recipe: `up` ends the containers of the last generation, and starts its own.
RECIPE = r"""#!/bin/bash
set -e
if [ "$1" = up ]; then
  touch $M/up
  while [ -e $M/hold-up ]; do sleep .02; done
  docker stop $(docker ps -q)
  docker ps -q >/dev/null
  touch $M/c/runner.new $M/c/sandbox-manager.new
else
  [ -e $M/active ] && [ -e $M/c/runner.new ]
fi
"""


class Node:
    def __init__(self, tmp_path: Path) -> None:
        self.state = tmp_path / "node"
        (self.state / "c").mkdir(parents=True)
        (self.state / "ended").mkdir()
        programs = tmp_path / "bin"
        programs.mkdir()
        for name, text in (
            ("docker", DOCKER),
            ("systemctl", SYSTEMCTL),
            ("pgrep", "#!/bin/bash\nexit 1\n"),
        ):
            (programs / name).write_text(text)
            (programs / name).chmod(0o755)
        self.root = tmp_path / "deploy"
        self.root.mkdir()
        (self.root / ".compute-identity.json").write_text(json.dumps(IDENTITY))
        self.environment = {"PATH": f"{programs}:{os.environ['PATH']}", "M": str(self.state)}
        self.started: list[subprocess.Popen[bytes]] = []

    def serve(self) -> None:
        for name in ("active", "c/runner.old", "c/sandbox-manager.old", "c/sandbox.old"):
            (self.state / name).touch()

    def _start(self, script: str, **more: object) -> subprocess.Popen[bytes]:
        params = {
            "root": str(self.root),
            "sha": "a" * 40,
            "install": False,
            "activate": True,
            "reenroll": False,
            "data_mount": "",
            "project": "p",
            "identity": IDENTITY,
            **more,
        }
        process = subprocess.Popen(
            [sys.executable, "-c", script, json.dumps(params)],
            env=self.environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        )
        self.started.append(process)
        return process

    def stop(self, *, lock_wait: float = 60) -> subprocess.Popen[bytes]:
        return self._start(_STOP, sandbox_manager_drain_seconds=600, lock_wait_seconds=lock_wait)

    def deploy(self) -> subprocess.Popen[bytes]:
        process = self._start(_DEPLOY)
        packed = io.BytesIO()
        with tarfile.open(fileobj=packed, mode="w:gz") as archive:
            for name, text in (("deploy/host/sandbox_host.sh", RECIPE), (".env", "A=1\n")):
                member = tarfile.TarInfo(name)
                member.size, member.mode = len(text), 0o755
                archive.addfile(member, io.BytesIO(text.encode()))
        assert process.stdin is not None
        process.stdin.write(packed.getvalue())
        process.stdin.close()
        return process

    def latest(self) -> str:
        path = self.root.parent / ".deploy.compute-latest"
        return path.read_text() if path.exists() else ""

    @property
    def serves(self) -> bool:
        return (self.state / "active").exists() and (self.state / "c/runner.new").exists()


@pytest.fixture
def node(tmp_path):
    made = Node(tmp_path)
    yield made
    for process in made.started:
        process.kill()
        process.wait()


def until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.02)


def answer(process: subprocess.Popen[bytes]) -> dict:
    assert process.stdout is not None
    result = json.loads(process.stdout.read().splitlines()[-1])
    process.wait(20)
    return result


def test_a_forgotten_stop_leaves_the_host_that_was_started_after_it(node):
    node.serve()
    stop = node.stop()
    until((node.state / "draining").exists)
    turn = node.latest()
    restart = node.deploy()
    until(lambda: node.latest() != turn)
    (node.state / "drained").touch()

    assert answer(stop) == {"stopped": False, "reason": "deployment_superseded"}
    assert answer(restart) == {"ready": True, "blocked_reasons": []}
    assert node.serves


def test_a_killed_stop_holds_nothing(node):
    node.serve()
    stop = node.stop()
    until((node.state / "draining").exists)
    stop.kill()
    stop.wait()
    # Docker itself goes on stopping what it was told to.
    (node.state / "drained").touch()

    assert answer(node.deploy())["ready"]
    assert node.serves


def test_a_second_stop_finishes_what_a_forgotten_one_began(node):
    node.serve()
    first = node.stop()
    until((node.state / "draining").exists)
    turn = node.latest()
    second = node.stop()
    until(lambda: node.latest() != turn)
    (node.state / "drained").touch()

    assert answer(first)["reason"] == "deployment_superseded"
    assert answer(second) == {"stopped": True, "reason": None}
    assert not (node.state / "active").exists()


def test_a_deployment_that_hangs_does_not_keep_a_stop_from_ending_the_host(node):
    node.serve()
    (node.state / "drained").touch()
    (node.state / "hold-up").touch()
    deployment = node.deploy()
    until((node.state / "up").exists)

    assert answer(node.stop(lock_wait=0.2)) == {"stopped": True, "reason": None}
    (node.state / "hold-up").unlink()
    assert answer(deployment)["blocked_reasons"] == ["host_deployment_failed"]
    assert not (node.state / "active").exists()


def test_a_deployment_that_waited_for_the_lock_starts_nothing_after_a_stop_came(node):
    lock = (node.root.parent / ".deploy.compute-lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX)
    deployment = node.deploy()
    until(lambda: node.latest() != "")
    turn = node.latest()
    stop = node.stop()
    until(lambda: node.latest() != turn)
    lock.close()

    assert answer(stop) == {"stopped": True, "reason": None}
    assert answer(deployment)["blocked_reasons"] == ["deployment_superseded"]
    assert not (node.state / "active").exists()


@pytest.mark.parametrize("state", ["137 false", "0 true"], ids=["killed", "out-of-memory"])
def test_a_sandbox_manager_that_was_killed_is_reported_until_the_host_starts_again(node, state):
    """`docker stop` succeeds all the same, and a repeated stop finds Docker stopped."""
    node.serve()
    (node.state / "drained").touch()
    (node.state / "state").write_text(state + "\n")

    unclean = {"stopped": True, "reason": None, "clean": False}
    assert answer(node.stop()) == unclean
    assert answer(node.stop()) == unclean

    (node.state / "state").unlink()
    (node.state / "active").touch()
    assert answer(node.deploy())["ready"]
    assert answer(node.stop()) == {"stopped": True, "reason": None}


def test_a_sandbox_manager_whose_end_cannot_be_read_is_not_taken_for_a_clean_one(node):
    node.serve()
    (node.state / "drained").touch()
    (node.state / "no-inspect").touch()

    assert answer(node.stop()) == {"stopped": True, "reason": None, "clean": False}


def test_a_runner_that_docker_refused_to_stop_does_not_start_again_with_docker(node, monkeypatch):
    """`restart: unless-stopped` starts what was running when Docker itself was stopped."""
    node.serve()
    (node.state / "drained").touch()
    pauses = "for wait in (2, 5, None):"
    assert pauses in _STOP
    shorter = _STOP.replace(pauses, "for wait in (0.02, 0.05, None):")
    monkeypatch.setattr(sys.modules[__name__], "_STOP", shorter)
    # Every try for the runner; the other containers are stopped.
    (node.state / "refusals").write_text("refused\n" * 3)

    assert answer(node.stop()) == {"stopped": True, "reason": None, "clean": False}
    assert (node.state / "ended/runner.old").exists()


def test_a_repeated_stop_reports_what_happened_to_the_one_it_replaces(node):
    node.serve()
    first = node.stop()
    until((node.state / "draining").exists)
    first.kill()
    first.wait()
    (node.state / "state").write_text("137 false\n")
    (node.state / "drained").touch()
    until(lambda: not (node.state / "c/sandbox-manager.old").exists())

    assert answer(node.stop()) == {"stopped": True, "reason": None, "clean": False}
