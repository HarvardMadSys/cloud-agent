"""Sharded CI jobs still run every test exactly once per commit.

Every event splits the slow tiers over two hosted VMs, except a pull request
whose default tier is only the few test files that read docs/ or the web app.
The split itself is `scripts/ci_shard.py`'s and is tested there. What is pinned here is the wiring around it: each shard
asks for the tier that its pytest then runs, the steps that must run once per
commit run in one shard or in a job without shards, and a shard cannot report
checks it skipped as green. Each step that builds a node image first builds the
image its test builds, so the test's own build is a cached one.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml
from scripts import ci_affected
from tests.external.test_host_move_out_two_nodes import (
    NODE_CONTEXT as MOVE_CONTEXT,
    NODE_IMAGE as MOVE_IMAGE,
)
from tests.external.test_host_release_real_docker import (
    NODE_CONTEXT as RELEASE_CONTEXT,
    NODE_IMAGE as RELEASE_IMAGE,
)

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml"
SHARDED = ("test", "test-db", "check")
SHARDS = [1, 2]
SHARD = "${{ matrix.shard }}/2"


def _jobs() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]


def _step(job: str, name: str) -> dict:
    return next(step for step in _jobs()[job]["steps"] if step.get("name") == name)


#: The default tier's shards come from `changes`, with two when that says nothing.
TEST_SHARDS = "${{ fromJSON(needs.changes.outputs.pytest_shards || '[1, 2]') }}"


@pytest.mark.parametrize("job", SHARDED)
def test_every_event_splits_the_slow_jobs(job: str) -> None:
    definition = _jobs()[job]
    assert definition["strategy"]["fail-fast"] is False
    if job == "test":
        assert definition["strategy"]["matrix"]["shard"] == TEST_SHARDS
        assert definition["env"]["SHARD"] == "${{ matrix.shard }}/${{ strategy.job-total }}"
        assert definition["env"]["PYTEST_SELECTION"] == "${{ needs.changes.outputs.pytest }}"
    else:
        assert definition["strategy"]["matrix"]["shard"] == SHARDS
        assert definition["env"]["SHARD"] == SHARD
    assert "${{ matrix.shard }}" in definition["name"], "each shard needs its own check name"


@pytest.mark.parametrize("event", ["push", "workflow_dispatch", "pull_request"])
def test_the_default_tier_splits_unless_only_the_readers_run(event: str) -> None:
    """Two shards for the whole tier on every event; one for the readers alone."""
    whole = ci_affected.plan(
        [("M", "apps/backend/cloud_agent/__init__.py")],
        event=event,
        web=False,
        read_base=lambda _: None,
        read_head=lambda _: None,
        exists=lambda _: True,
    )
    assert whole.outputs()["pytest"] == "all"
    assert whole.outputs()["pytest_shards"] == "[1,2]"
    assert ci_affected.Plan().outputs()["pytest_shards"] == "[1,2]"
    readers = ci_affected.Plan(pytest="readers").outputs()
    assert readers["pytest_shards"] == "[1]"


@pytest.mark.parametrize(("job", "step"), [("test", "Pytest"), ("test-db", "Pytest (dbtest tier)")])
def test_each_shard_asks_for_its_pytest_tier_and_never_falls_back_to_the_whole_suite(
    tmp_path: Path, job: str, step: str
) -> None:
    """A shard computed for one marker and run with another drops tests silently.

    A failed collection fails the step instead of running every test path.
    """
    script = _step(job, step)["run"]
    assert "set -euo pipefail" in script
    asked = re.search(r'ci_shard\.py --shard "\$\{SHARD\}" -- -m ("[^"]+"|\S+)', script)
    run = re.search(r"uv run pytest .*?-m (\"[^\"]+\"|\S+)", script)
    assert asked and run, script
    assert asked.group(1) == run.group(1)
    # A substitution, so a failing script fails the step instead of handing
    # pytest an empty list, which would run every test path.
    assert 'files="$(uv run python scripts/ci_shard.py' in script
    assert script.rstrip().endswith('"${paths[@]}"')
    log = tmp_path / "commands"
    completed = subprocess.run(
        ["bash", "-c", 'uv() { echo "$*" >> "$COMMAND_LOG"; return 1; }\n' + script],
        env={**os.environ, "SHARD": "2/2", "COMMAND_LOG": str(log), "PYTEST_SELECTION": "all"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode != 0
    commands = log.read_text().splitlines()
    assert len(commands) == 1 and "ci_shard.py" in commands[0]


#: The web job's once-per-commit checks, by step id and name, and the shard each runs in.
WEB_QUICK_CHECKS = {
    "eslint": ("ESLint", 1),
    "prettier": ("Prettier", 1),
    "typescript": ("TypeScript", 2),
}


@pytest.mark.parametrize(("check", "step", "shard"), [(k, *v) for k, v in WEB_QUICK_CHECKS.items()])
def test_once_per_commit_steps_run_in_the_shard_the_gate_expects(
    check: str, step: str, shard: int
) -> None:
    """Each quick check runs in exactly one shard, the one `Every check passed` names."""
    definition = _step("check", step)
    assert definition["id"] == check
    assert definition["if"] == f"matrix.shard == {shard}"
    assert shard in SHARDS
    gate = _step("check", "Every check passed")
    assert gate["env"]["CHECK_SHARDS"].split() == [
        f"{name}={owner}" for name, (_, owner) in WEB_QUICK_CHECKS.items()
    ]
    assert f"{check}=${{{{ steps.{check}.outcome }}}}" in gate["env"]["RESULTS"]


DOCKER_CHECKS = (
    "Shared member permissions survive a sibling CLI restart",
    "Build the node image for the Host move",
    "A Host moves between two nodes over SSH",
    "A restored chat starts from its checkpoint",
    "Build the node image for releasing a node",
    "A released node stops its runner and inventories clean",
    "Set up Node for native CLI regression",
    "Install the sandbox's pinned Claude CLI",
    "Install the sandbox's pinned Claude SDK",
    "Native history survives close, restore and failed-turn retry",
)


def test_the_real_docker_checks_run_once_per_commit_beside_pytest() -> None:
    """Once in their own unsharded job, not after pytest in the first shard."""
    jobs = _jobs()
    job = jobs["test-docker"]
    assert "strategy" not in job, "a sharded job would run every check once per shard"
    assert job["if"] == "needs.changes.outputs.backend == 'true'"
    assert job["needs"] == "changes"
    assert job["runs-on"] == jobs["test"]["runs-on"]
    names = [step.get("name") for step in job["steps"]]
    assert [name for name in names if name in DOCKER_CHECKS] == list(DOCKER_CHECKS)
    assert all("if" not in step for step in job["steps"])
    assert not {step.get("name") for step in jobs["test"]["steps"]} & set(DOCKER_CHECKS)
    assert "test-docker" in jobs["ci-gate"]["needs"]
    gate = _step("ci-gate", "Every job succeeded or was deliberately skipped")
    assert "test-docker=${{ needs.test-docker.result }}" in gate["env"]["RESULTS"]
    # The released-node tests each start their own node; one after another they took 173 s.
    released = next(
        step
        for step in job["steps"]
        if step.get("name") == "A released node stops its runner and inventories clean"
    )
    assert "uv run pytest -q -n 4 --dist load -m external" in released["run"]


@pytest.mark.parametrize(
    ("build_step", "test_step", "image", "context"),
    [
        (
            "Build the node image for the Host move",
            "A Host moves between two nodes over SSH",
            MOVE_IMAGE,
            MOVE_CONTEXT,
        ),
        (
            "Build the node image for releasing a node",
            "A released node stops its runner and inventories clean",
            RELEASE_IMAGE,
            RELEASE_CONTEXT,
        ),
    ],
)
def test_a_node_image_step_builds_the_image_its_test_builds(
    build_step: str, test_step: str, image: str, context: Path
) -> None:
    """Built from other inputs, the image would be built again by its test.

    The Host move's build would spend the test's 300 s (#985), and the four
    workers releasing nodes would create their image at once.
    """
    names = [step.get("name") for step in _jobs()["test-docker"]["steps"]]
    build = names.index(build_step)
    assert names[build + 1] == test_step
    relative = context.relative_to(WORKFLOW.parents[2]).as_posix()
    command = ["docker", "build", "-t", image, relative]
    assert _step("test-docker", build_step)["run"].split() == command


@pytest.mark.parametrize(
    ("shard", "outcomes", "passes"),
    [
        # What each shard really reports: its own checks ran, the others skipped.
        ("1/2", {"eslint": "success", "prettier": "success", "typescript": "skipped"}, True),
        ("2/2", {"eslint": "skipped", "prettier": "skipped", "typescript": "success"}, True),
        # A shard skipping a check it owns hides that check from every shard.
        ("1/2", {"eslint": "skipped", "prettier": "success", "typescript": "skipped"}, False),
        ("1/2", {"eslint": "success", "prettier": "skipped", "typescript": "skipped"}, False),
        ("2/2", {"eslint": "skipped", "prettier": "skipped", "typescript": "skipped"}, False),
        ("2/2", {"eslint": "skipped", "prettier": "skipped", "typescript": "failure"}, False),
        ("1/2", {"eslint": "failure", "prettier": "success", "typescript": "skipped"}, False),
        # The tests run in every shard, so no shard may skip them.
        (
            "1/2",
            {
                "eslint": "success",
                "prettier": "success",
                "typescript": "skipped",
                "tests": "skipped",
            },
            False,
        ),
        (
            "2/2",
            {
                "eslint": "skipped",
                "prettier": "skipped",
                "typescript": "success",
                "tests": "failure",
            },
            False,
        ),
        # Unsharded, every check runs.
        ("1/1", {"eslint": "success", "prettier": "success", "typescript": "skipped"}, False),
        ("1/1", {"eslint": "skipped", "prettier": "success", "typescript": "success"}, False),
        ("1/1", {"eslint": "success", "prettier": "success", "typescript": "success"}, True),
    ],
)
def test_a_shard_cannot_report_checks_it_skipped(
    shard: str, outcomes: dict[str, str], passes: bool
) -> None:
    """Execute the gate step; only a shard that never runs a check may skip it."""
    step = _step("check", "Every check passed")
    outcomes = {"tests": "success", **outcomes}
    results = " ".join(
        f"{name}={outcomes[name]}" for name in ("eslint", "prettier", "typescript", "tests")
    )
    completed = subprocess.run(
        ["bash", "-c", step["run"]],
        env={
            **os.environ,
            "RESULTS": results,
            "CHECK_SHARDS": step["env"]["CHECK_SHARDS"],
            "SHARD": shard,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert (completed.returncode == 0) is passes, completed.stdout


@pytest.mark.parametrize(("job", "step"), [("test", "Pytest"), ("test-db", "Pytest (dbtest tier)")])
@pytest.mark.parametrize("shard", ["1/1", "2/2"])
def test_one_shard_skips_duplicate_collection_but_split_runs_keep_it(
    tmp_path: Path, job: str, step: str, shard: str
) -> None:
    """Run the actual shell; the tier and paths must survive both branches."""
    log = tmp_path / "commands"
    script = _step(job, step)["run"]
    uv_double = r"""
    uv() {
      printf "%s\n" "$*" >> "$COMMAND_LOG"
      if [ "$2" = python ]; then
        printf '%s\n' tests/integration/example.py tests/unit/example.py
      fi
    }
    """
    subprocess.run(
        ["bash", "-c", uv_double + script],
        env={
            **os.environ,
            "SHARD": shard,
            "COMMAND_LOG": str(log),
            "RUNNER_TEMP": str(tmp_path),
            "PYTEST_SELECTION": "all",
        },
        check=True,
        capture_output=True,
        text=True,
    )
    commands = log.read_text().splitlines()
    assert len(commands) == (1 if shard == "1/1" else 2)
    assert commands[-1].startswith("run pytest ")
    if job == "test":
        # The whole tier records what each test file reads for the check after it.
        assert commands[-1].startswith("run pytest -p tests.support.repository_reads ")
    if shard == "1/1":
        assert commands[-1].endswith(" tests")
    else:
        assert f"ci_shard.py --shard {shard}" in commands[0]
        assert commands[-1].endswith(" tests/integration/example.py tests/unit/example.py")


def test_the_readers_alone_run_in_one_shard_without_recording(tmp_path: Path) -> None:
    """Only the selected files, with the tier's marker, and no shard split of them."""
    log = tmp_path / "commands"
    uv_double = r"""
    uv() {
      printf "%s\n" "$*" >> "$COMMAND_LOG"
      if [ "$2" = python ]; then
        printf '%s\n' tests/unit/test_reads_docs.py "tests/unit/test_reads web.py"
      fi
    }
    """
    subprocess.run(
        ["bash", "-c", uv_double + _step("test", "Pytest")["run"]],
        env={
            **os.environ,
            "SHARD": "1/1",
            "COMMAND_LOG": str(log),
            "RUNNER_TEMP": str(tmp_path),
            "PYTEST_SELECTION": "readers",
        },
        check=True,
        capture_output=True,
        text=True,
    )
    commands = log.read_text().splitlines()
    assert commands[0] == "run python scripts/ci_affected.py readers"
    assert commands[1] == (
        "run pytest -n 4 --dist loadfile -q -m not external and not dbtest "
        "tests/unit/test_reads_docs.py tests/unit/test_reads web.py"
    )
    assert len(commands) == 2


def test_the_reads_check_follows_every_whole_tier() -> None:
    """Skipped only when the readers alone ran, so a push always checks."""
    names = [step.get("name") for step in _jobs()["test"]["steps"]]
    check = _step("test", "Every test that reads docs or the web app is selected for them")
    assert names.index(check["name"]) == names.index("Pytest") + 1
    assert check["if"] == "needs.changes.outputs.pytest != 'readers'"
    assert "ci_affected.py readers-check" in check["run"]
