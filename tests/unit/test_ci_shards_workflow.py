"""Sharded CI jobs still run every test exactly once per commit.

Every event splits the slow tiers over two runners, and `Web builds` over four,
except a pull request whose default tier is only the few test files that read
docs/ or the web app. The split itself is `scripts/ci_shard.py`'s and is tested
there. What is pinned here is the wiring around it: each shard
asks for the tier that its pytest then runs, the steps that must run once per
commit run in one shard or in a job without shards, and a shard cannot report
checks it skipped as green. Each step that builds a node image first builds the
image its test builds, so the test's own build is a cached one.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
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
SHARDED = ("test", "test-db", "check", "web-build")
SHARDS = {"test-db": 2, "check": 2, "web-build": 4}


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
        total = SHARDS[job]
        assert definition["strategy"]["matrix"]["shard"] == list(range(1, total + 1))
        assert definition["env"]["SHARD"] == f"${{{{ matrix.shard }}}}/{total}"
        assert definition["name"].endswith(f"${{{{ matrix.shard }}}}/{total})")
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
    assert 1 <= shard <= SHARDS["check"]
    gate = _step("check", "Every check passed")
    assert gate["env"]["CHECK_SHARDS"].split() == [
        f"{name}={owner}" for name, (_, owner) in WEB_QUICK_CHECKS.items()
    ]
    assert f"{check}=${{{{ steps.{check}.outcome }}}}" in gate["env"]["RESULTS"]


#: The build checks in `Web builds`, by step id and name, and the shard each runs in.
WEB_BUILD_CHECKS = {
    "server-only": ("Server-only guard", 1),
    "runtime-config": ("Runtime site config", 2),
}


@pytest.mark.parametrize(("check", "step", "shard"), [(k, *v) for k, v in WEB_BUILD_CHECKS.items()])
def test_each_build_check_runs_in_the_shard_the_gate_expects(
    check: str, step: str, shard: int
) -> None:
    definition = _step("web-build", step)
    assert definition["id"] == check
    assert definition["if"] == f"matrix.shard == {shard}"
    assert 1 <= shard <= SHARDS["web-build"]
    gate = _step("web-build", "Every check passed")
    assert gate["env"]["CHECK_SHARDS"].split() == [
        f"{name}={owner}" for name, (_, owner) in WEB_BUILD_CHECKS.items()
    ]
    assert f"{check}=${{{{ steps.{check}.outcome }}}}" in gate["env"]["RESULTS"]


def test_the_browser_suite_is_split_over_the_build_shards() -> None:
    """Each shard runs its quarter, shard 2 in the runtime check's artifact, the rest in their own."""
    install = _step("web-build", "Install the browser")
    assert install["env"]["BUILD"] == "${{ matrix.shard != 2 }}"
    assert "node e2e/server.mjs --build-only" in install["run"]
    browser = _step("web-build", "Browser recovery regressions")
    assert browser["run"] == 'npm run test:browser -- --shard="${SHARD}"'
    assert browser["env"]["CLOUD_AGENT_E2E_SKIP_BUILD"] == "1"
    evidence = _step("web-build", "Browser failure evidence")
    assert evidence["with"]["name"] == "browser-recovery-failure-${{ matrix.shard }}"
    gate = _step("web-build", "Every check passed")
    for check in ("browser-install", "browser"):
        assert f"{check}=${{{{ steps.{check}.outcome }}}}" in gate["env"]["RESULTS"]
    names = [step.get("name") for step in _jobs()["web-build"]["steps"]]
    assert names.index("Runtime site config") < names.index("Install the browser")
    assert names.index("Server-only guard") < names.index("Install the browser")


def _gone(pid: int) -> bool:
    """Whether a process has exited (and, once orphaned, been reaped)."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.1)
    return False


@pytest.mark.parametrize("download", ["fails", "hangs"])
def test_a_download_that_fails_or_hangs_stops_the_build(tmp_path: Path, download: str) -> None:
    """Every shard but one builds while the browser downloads; no build outlives the step.

    The download has a time limit of its own, far below the job's, so a hung
    one fails the step at once. Here the limit is a second, the build a
    program that waits, and the download one that waits for the build to
    start and then fails or hangs.
    """
    script = _step("web-build", "Install the browser")["run"]
    limits = re.findall(r"timeout (\S+) npx playwright install", script)
    assert limits == ["5m", "5m"]
    script = script.replace("${{ runner.environment }}", "self-hosted")
    script = script.replace("timeout 5m", "timeout 1s")
    tools = tmp_path / "bin"
    tools.mkdir()
    pid = tmp_path / "build.pid"
    (tools / "node").write_text(f"#!/bin/sh\necho $$ > {pid}\nexec sleep 300\n")
    (tools / "npx").write_text(
        f"#!/bin/sh\nwhile [ ! -s {pid} ]; do sleep 0.1; done\n"
        + ("exit 1\n" if download == "fails" else "exec sleep 300\n")
    )
    for tool in tools.iterdir():
        tool.chmod(0o755)
    env = {key: value for key, value in os.environ.items() if key != "BASH_ENV"}
    env |= {"BUILD": "true", "PATH": f"{tools}{os.pathsep}{env['PATH']}"}
    step = subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env, timeout=60, check=False)
    assert step.returncode == (1 if download == "fails" else 124)
    assert _gone(int(pid.read_text()))


def test_a_cancelled_step_stops_the_build(tmp_path: Path) -> None:
    """A cancel sends the step SIGTERM mid-download: the build stops with it."""
    script = _step("web-build", "Install the browser")["run"]
    script = script.replace("${{ runner.environment }}", "self-hosted")
    tools = tmp_path / "bin"
    tools.mkdir()
    build = tmp_path / "build.pid"
    fetch = tmp_path / "download.pid"
    (tools / "node").write_text(f"#!/bin/sh\necho $$ > {build}\nexec sleep 300\n")
    (tools / "npx").write_text(f"#!/bin/sh\necho $$ > {fetch}\nexec sleep 300\n")
    for tool in tools.iterdir():
        tool.chmod(0o755)
    env = {key: value for key, value in os.environ.items() if key != "BASH_ENV"}
    env |= {"BUILD": "true", "PATH": f"{tools}{os.pathsep}{env['PATH']}"}
    step = subprocess.Popen(["bash", "-c", script], cwd=tmp_path, env=env)
    deadline = time.monotonic() + 30
    while not (build.exists() and fetch.exists()) and time.monotonic() < deadline:
        time.sleep(0.1)
    step.terminate()
    assert step.wait(timeout=30) == 143
    assert _gone(int(build.read_text()))
    assert _gone(int(fetch.read_text()))


@pytest.mark.parametrize(
    ("shard", "outcomes", "passes"),
    [
        # What each shard really reports: its own check ran, the other skipped.
        ("1/4", {"server-only": "success", "runtime-config": "skipped"}, True),
        ("2/4", {"server-only": "skipped", "runtime-config": "success"}, True),
        ("4/4", {"server-only": "skipped", "runtime-config": "skipped"}, True),
        # A shard skipping the check it owns hides that check from all.
        ("1/4", {"server-only": "skipped", "runtime-config": "success"}, False),
        ("2/4", {"server-only": "skipped", "runtime-config": "failure"}, False),
        # Every shard runs its quarter of the browser suite.
        (
            "1/4",
            {"server-only": "success", "runtime-config": "skipped", "browser": "failure"},
            False,
        ),
        (
            "1/4",
            {"server-only": "success", "runtime-config": "skipped", "browser": "skipped"},
            False,
        ),
        (
            "2/4",
            {"server-only": "skipped", "runtime-config": "success", "browser-install": "failure"},
            False,
        ),
    ],
)
def test_a_build_shard_cannot_report_checks_it_skipped(
    shard: str, outcomes: dict[str, str], passes: bool
) -> None:
    step = _step("web-build", "Every check passed")
    outcomes = {"browser-install": "success", "browser": "success", **outcomes}
    results = " ".join(
        f"{name}={outcomes[name]}"
        for name in ("server-only", "runtime-config", "browser-install", "browser")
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
    assert job["runs-on"] == ["ubuntu-24.04"], "a pool machine's Docker stalled past their limits"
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
        ("2/2", {"eslint": "skipped", "prettier": "skipped", "typescript": "skipped"}, False),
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
    folder = "tests/integration" if job == "test-db" else "tests"
    if shard == "1/1":
        assert commands[-1].endswith(f" {folder}")
    else:
        assert f"ci_shard.py --shard {shard}" in commands[0]
        if job == "test-db":
            assert commands[0].endswith(f" -m dbtest {folder}")
        assert commands[-1].endswith(" tests/integration/example.py tests/unit/example.py")


@pytest.mark.parametrize("tier", ["dbtest", "not external and not dbtest"])
def test_a_database_test_outside_the_folder_of_its_tier_is_refused(
    tmp_path: Path, tier: str
) -> None:
    """The database tier collects tests/integration alone, and would leave it out silently."""
    stray = tmp_path / "test_stray.py"
    stray.write_text("import pytest\n\n@pytest.mark.dbtest\ndef test_a(): ...\n")
    completed = subprocess.run(
        [
            *(sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", tier, str(stray)),
            *("-p", "tests.conftest", "-c", os.devnull, "--rootdir", str(tmp_path)),
        ],
        cwd=WORKFLOW.parents[2],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == pytest.ExitCode.INTERRUPTED, completed.stdout
    assert "test_stray.py: a dbtest belongs in tests/integration" in completed.stdout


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
        "run pytest -o tmp_path_retention_policy=failed -n 4 --dist loadfile "
        "-q -m not external and not dbtest "
        f"--junitxml={tmp_path}/unit.xml "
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
