"""The image job builds every artifact, starts it where it runs, and cannot publish.

One job does both halves, and it is the only place in this repository where a
container from a pull request is started. Two properties therefore matter beyond
coverage: that nothing in it can push, and that its matrix covers exactly the
artifacts a release carries — a missing cell is an image that reaches production
having never been run, which is the failure this job exists to prevent rather
than to embody.

The checks themselves are not asserted here; `test_artifact_smoke.py` covers the
table, and the job is only the wiring that runs it.
"""

from __future__ import annotations

import ast
import copy
import functools
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
import yaml
from deploy.release import artifact_compose, release_manifest as rm, smoke
from scripts.ci_image_matrix import image_matrix

REPO_ROOT = Path(__file__).resolve().parents[3]
CI = REPO_ROOT / ".github/workflows/ci.yml"
HOST_STACK = REPO_ROOT / "deploy/host/docker-compose.sandbox.yml"
CONTROL_PLANE_STACK = REPO_ROOT / "deploy/control-plane/docker-compose.yml"
WEB_DOCKERFILE = REPO_ROOT / "deploy/control-plane/Dockerfile.web"


@functools.cache
def workflow() -> dict[str, Any]:
    """Parsed once per process: every test here only reads it."""
    return yaml.safe_load(CI.read_text())


def cells() -> list[dict[str, Any]]:
    assert workflow()["jobs"]["artifacts"]["strategy"]["matrix"]["artifact"] == (
        "${{ fromJSON(needs.changes.outputs.artifacts) }}"
    )
    return image_matrix("all")


def step(name_fragment: str, job: str = "artifacts") -> dict[str, Any]:
    for candidate in workflow()["jobs"][job]["steps"]:
        if name_fragment in str(candidate.get("name", "")):
            return candidate
    raise AssertionError(f"no step in {job} matches {name_fragment!r}")


def expected_smoke_args() -> set[str]:
    expected = {f"--role {role}" for role in smoke.ROLES if role != "web"}
    expected |= {f"--role web --variant {variant}" for variant in smoke.ROLES["web"].variants}
    return expected


def test_every_artifact_a_release_carries_is_built_and_started_once() -> None:
    covered = [cell["smoke_args"] for cell in cells()]
    assert sorted(covered) == sorted(expected_smoke_args()), (
        "the matrix and the start checks disagree; every artifact in the release contract is "
        "built and started exactly once, and web once per variant"
    )
    assert len(covered) == len(set(covered)), "a cell is duplicated"


def test_each_cell_runs_on_its_own_architecture() -> None:
    """The pool label and the declared architecture have to be the same machine.

    A cell that declares arm64 and queues on the x64 pool builds the wrong image
    and passes, which is worse than failing: the verification would be about an
    architecture the artifact is never deployed on.
    """
    pools = {
        "linux/arm64": ("arm64", {"ARM64", "ubuntu-24.04-arm"}),
        "linux/amd64": ("amd64", {"X64", "ubuntu-24.04"}),
    }
    for cell in cells():
        role = cell["smoke_args"].split()[1]
        short, labels = pools[rm.EXPECTED_PLATFORMS[role][0]]
        assert cell["arch"] == short, f"{cell['name']} declares {cell['arch']!r}"
        assert labels & set(json.loads(cell["runner"])), (
            f"{cell['name']} declares {cell['arch']} and queues on {cell['runner']}"
        )


def test_nothing_in_ci_publishes() -> None:
    """A pull request must not be able to reach a registry, however it changes the file.

    `push: true` anywhere in CI is the whole risk: the job that builds on a pull
    request runs that pull request's Dockerfiles with whatever credentials the
    workflow holds. The publication workflow is a separate file with its own
    trigger, and this is what keeps the two from drifting into one.
    """
    text = CI.read_text()
    assert "push: true" not in text
    assert "push: false" in text


def test_the_start_check_runs_the_image_this_job_built() -> None:
    run = str(step("Start it")["run"])
    assert '--image "${IMAGE_TAG}"' in run
    assert "--revision" in run, (
        "the revision label is what a resolver compares with the release manifest, and the "
        "build argument that fills it is only proven to arrive by checking it here"
    )
    naming = str(step("Name this cell")["run"])
    assert "IMAGE_TAG=" in naming
    assert "GITHUB_RUN_ID" in naming and "GITHUB_RUN_ATTEMPT" in naming, (
        "per-run names are what keep a retry and a concurrent attempt independently diagnosable"
    )


PARITY = "tests/external/test_resident_mcp_parity.py"

# Copied verbatim from `artifacts` into `mcp`, so Kilo's cases run on the image
# the sandbox cell builds and starts, built and freed the same way.
SHARED_MCP_STEPS = (
    "Free unused SDKs on the hosted sandbox runner",
    "Reuse this runner's builder, or make one",
    "Build ${{ matrix.artifact.name }}",
    "Build ${{ matrix.artifact.name }} (retry)",
    "Free the hosted sandbox builder's unused cache",
    "Isolate uv cache dir",
    "Install uv",
    "Drop this run's containers and image",
    "Drop this pull request's builder",
)


def _mcp_case_step() -> dict[str, Any]:
    return next(
        candidate
        for candidate in workflow()["jobs"]["mcp"]["steps"]
        if "retains MCP through approval" in str(candidate.get("name", ""))
    )


SANDBOX_CELL_SELECTION = "not kilo]"


def test_every_event_gives_kilo_its_own_vms() -> None:
    """Every event runs all fifteen cases: twelve in the sandbox cell, Kilo's apart.

    Each Kilo case needs most of the test's 180s turn timeout on a hosted VM by
    itself, and beside another one it runs past it — the cause of most hosted
    failures of this suite. Three cases of any other runtime take 20-40s
    together. The sandbox cell runs on a hosted VM for every event, so every
    event runs the other twelve there and each Kilo case on a VM of its own.
    """
    jobs = workflow()["jobs"]
    in_cell = step("All five CLIs retain MCP")
    assert in_cell["if"] == "matrix.artifact.name == 'sandbox'"
    assert in_cell["env"]["MCP_TEST_SELECTION"] == SANDBOX_CELL_SELECTION
    assert jobs["mcp"]["if"] == (
        "needs.changes.outputs.docker == 'true' && needs.changes.outputs.image_scope != 'web'"
    )
    assert jobs["mcp"]["needs"] == "changes"
    assert jobs["mcp"]["strategy"]["fail-fast"] is False
    gate = jobs["ci-gate"]
    assert "mcp" in gate["needs"]
    assert "mcp=${{ needs.mcp.result }}" in str(step("Every job succeeded", job="ci-gate")["env"])


def _selects(expression: str, case: str) -> bool:
    """`-k` for the two shapes used here: `<id fragment>` and `not <id fragment>`.

    Each fragment ends in `]`, which only an item name can contain, so a
    substring of the collected id is exactly what `-k` matches.
    """
    negated = expression.startswith("not ")
    fragment = expression.removeprefix("not ").lower()
    return (fragment in case.lower()) != negated


def test_the_mcp_cells_partition_the_parity_suite() -> None:
    """Every case runs exactly once, on every event.

    Collected from the real test file, so a runtime or policy added to its
    parametrization and not to these selections fails here rather than silently
    going untested.
    """
    collected = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", "external", PARITY],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    cases = {line for line in collected.splitlines() if line.startswith(f"{PARITY}::")}
    assert len(cases) == 15
    template = _mcp_case_step()["env"]["MCP_TEST_SELECTION"]
    assert template == "${{ matrix.case }}-kilo]"
    selections = ["not kilo]"] + [
        template.replace("${{ matrix.case }}", case)
        for case in workflow()["jobs"]["mcp"]["strategy"]["matrix"]["case"]
    ]
    selected: list[str] = []
    for selection in selections:
        mine = sorted(case for case in cases if _selects(selection, case))
        assert mine, f"{selection} selects nothing"
        selected.extend(mine)
    assert sorted(selected) == sorted(cases), "the cells overlap or leave a case out"
    assert len([case for case in cases if _selects("not kilo]", case)]) == 12


def test_the_mcp_cells_build_and_clean_up_exactly_like_the_sandbox_cell() -> None:
    jobs = workflow()["jobs"]
    sandbox = next(cell for cell in cells() if cell["name"] == "sandbox")
    assert jobs["mcp"]["strategy"]["matrix"]["artifact"] == [sandbox]
    for name in SHARED_MCP_STEPS:
        assert step(name, job="mcp") == step(name), f"{name} differs between artifacts and mcp"
    ours, theirs = _mcp_case_step(), step("All five CLIs retain MCP")
    assert ours["run"] == theirs["run"], "the cases must run the way the sandbox cell runs them"
    assert ours["timeout-minutes"] == theirs["timeout-minutes"]
    selection = {"MCP_TEST_SELECTION": "compared in the partition test"}
    assert {**ours["env"], **selection} == {**theirs["env"], **selection}
    assert '-k "${MCP_TEST_SELECTION}"' in ours["run"]


def test_each_mcp_cell_removes_only_what_it_started() -> None:
    """The cells of one run share its id, so the label carries the case too."""
    steps = workflow()["jobs"]["mcp"]["steps"]
    naming = str(step("Name this cell", job="mcp")["run"])
    assert "matrix.case" in naming and "GITHUB_RUN_ATTEMPT" in naming
    assert 'echo "DOCKER_CONFIG=${RUNNER_TEMP}/docker-config" >> "${GITHUB_ENV}"' in naming
    assert steps[-1]["name"] == "Drop this pull request's builder"
    assert not any("secrets." in str(candidate) for candidate in steps)


def test_the_web_image_ships_the_node_major_ci_checks_the_app_with() -> None:
    """CI lints, tests and builds the app on one Node major; the image must run that one.

    Both stages stayed on node:20 after CI moved to 22, so every check ran on a
    different runtime from the one serving traffic, and Node 20's end of life
    on 2026-04-30 left that internet-facing server without security fixes.
    """
    majors = re.findall(r"^FROM node:(\d+)\b", WEB_DOCKERFILE.read_text(), re.MULTILINE)
    stages = re.findall(r"^FROM ", WEB_DOCKERFILE.read_text(), re.MULTILINE)
    assert len(majors) == len(stages) == 2, "a builder and a runtime stage, both on Node"
    expected = str(workflow()["env"]["NODE_VERSION"])
    assert set(majors) == {expected}, f"Dockerfile.web uses Node {majors}, CI uses {expected}"
    caches = yaml.safe_load((REPO_ROOT / ".github/workflows/pr-caches.yml").read_text())
    assert str(caches["env"]["NODE_VERSION"]) == expected


def _classify_paths(paths: list[str]) -> dict[str, str]:
    """Execute the classifier with changed paths and a local-only Git double."""
    script = str(step("Classify changed paths", job="changes")["run"])
    with tempfile.TemporaryDirectory(prefix="ci-classifier-") as directory:
        temporary = Path(directory)
        git = temporary / "git"
        git.write_text(
            "#!/bin/sh\n"
            'while [ "$1" = -c ]; do shift 2; done\n'
            'case "$1" in\n'
            "cat-file) exit 0 ;;\n"
            "describe) echo agent-release ;;\n"
            'diff) printf "%s\\n" "$CHANGED_PATH" ;;\n'
            "*) exit 1 ;;\n"
            "esac\n"
        )
        git.chmod(0o755)
        output = temporary / "outputs"
        environment = {
            **os.environ,
            "PATH": f"{temporary}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_SHA": "b" * 40,
            "BEFORE": "a" * 40,
            "GITHUB_OUTPUT": str(output),
            "CHANGED_PATH": "\n".join(paths),
        }
        subprocess.run(
            ["bash", "--noprofile", "--norc", "-c", script],
            env=environment,
            cwd=temporary,
            check=True,
            capture_output=True,
            text=True,
        )
        values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    return values


def _runs_the_image_jobs(path: str) -> bool:
    return _classify_paths([path])["docker"] == "true"


def _copied_paths(dockerfile: Path) -> set[str]:
    """Repository paths one Dockerfile COPYs out of the build context.

    The full relative source, not its first component: the layouts this has to
    survive put the shared packages at the root today and under a common parent
    after the R5 move, and only the full path keeps the check meaningful in both.
    """
    sources = set()
    text = re.sub(r"\\\n\s*", " ", dockerfile.read_text())
    for line in text.splitlines():
        if not line.startswith("COPY") or "--from=" in line:
            continue
        arguments = [word for word in shlex.split(line)[1:] if not word.startswith("--")]
        for source in arguments[:-1]:
            if not source.startswith("/"):
                sources.add(source.rstrip("/"))
    return sources


@pytest.mark.parametrize("path", ["docs/developer/operations.md"])
def test_non_image_inputs_do_not_select_image_checks(path: str) -> None:
    """Full input coverage should preserve useful classification of unrelated changes."""
    assert not _runs_the_image_jobs(path)


def test_new_external_tests_select_image_checks() -> None:
    """New integration files need the image jobs without classifier edits."""
    assert _runs_the_image_jobs("tests/external/test_new_container_integration.py")


def test_the_default_test_tier_runs_whatever_changed() -> None:
    """Its tests read files the classifier counts as docs or the web app.

    The credential backstop scans every tracked file, the environment
    inventory reads apps/frontend/ and ENVIRONMENT.md, and the deployment tests
    read every Markdown file under docs/. Gated on `backend`, a docs- or
    frontend-only change that broke one of them skipped this job, passed the
    gate, and left the failure to the next backend change.
    """
    jobs = workflow()["jobs"]
    assert "if" not in jobs["test"], jobs["test"]["if"]
    assert jobs["test"]["needs"] == "changes"
    assert "test" in jobs["ci-gate"]["needs"]


def _imported_repository_files(path: str) -> set[str]:
    """The repository modules one test file imports, as paths."""
    roots = {"cloud_agent": "apps/backend", "cloud_agent_host": "apps/backend"}
    roots |= {"cloud_agent_shared": "apps/backend", "tests": ".", "scripts": "."}
    found = set()
    for node in ast.walk(ast.parse((REPO_ROOT / path).read_text())):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = [node.module]
        for name in names:
            root = roots.get(name.split(".")[0])
            if root is None:
                continue
            base = REPO_ROOT / root / Path(*name.split("."))
            module = (
                base.with_suffix(".py")
                if base.with_suffix(".py").is_file()
                else base / "__init__.py"
            )
            assert module.is_file(), name
            found.add(module.relative_to(REPO_ROOT).as_posix())
    return found


#: The tests `Real Docker checks` runs, and what else its steps read.
def _docker_check_inputs() -> list[str]:
    job = workflow()["jobs"]["test-docker"]
    text = "\n".join(str(entry.get("run", "")) for entry in job["steps"])
    tests = set(re.findall(r"tests/external/[\w/]+\.py", text))
    contexts = set(re.findall(r"tests/external/\w+(?=\s|$)", text))
    assert tests and contexts, text
    inputs = tests | {f"{context}/Dockerfile" for context in contexts}
    for path in tests:
        inputs |= _imported_repository_files(path)
    # The reason the job may skip a docs- or web-only change: no test it runs,
    # and no test helper those tests import directly, reads a file there. The
    # backend modules further down the imports are not scanned here; they set
    # `backend` themselves. One of them, cloud_agent_host/member_setup/
    # compat_helper.py, copies protocol_compat's NOTICE.md and
    # LICENSE.hybridinference into the helper zipapp byte for byte. A change to
    # only those two files skips the job, and none of its tests reads them.
    for path in inputs:
        if path.startswith("tests/"):
            source = (REPO_ROOT / path).read_text()
            assert "docs/" not in source and "apps/frontend" not in source, path
            assert ".md" not in source, path
    inputs |= {
        "deploy/sandbox/Dockerfile.agent-sandbox",
        "scripts/ci_tests_ran.py",
        "tests/conftest.py",
        "pyproject.toml",
        "uv.lock",
    }
    assert all((REPO_ROOT / path).is_file() for path in inputs), sorted(inputs)
    return sorted(inputs)


def test_the_real_docker_checks_run_for_every_change_they_could_see() -> None:
    """They run whenever `backend` does: their tests and helpers read no docs or web files.

    Each input selects `backend`, alone or beside a docs or web change, and a
    docs- or web-only change does not.
    """
    jobs = workflow()["jobs"]
    assert jobs["test-docker"]["if"] == "needs.changes.outputs.backend == 'true'"
    assert jobs["test-docker"]["needs"] == "changes"
    assert "test-docker" in jobs["ci-gate"]["needs"]
    for path in _docker_check_inputs():
        for change in (
            [path],
            ["docs/developer/web-app.md", "apps/frontend/src/app/page.tsx", path],
        ):
            assert _classify_paths(change)["backend"] == "true", change
    for change in (
        ["docs/developer/web-app.md"],
        ["apps/frontend/src/app/page.tsx", "docs/developer/locale/zh_CN/LC_MESSAGES/web-app.po"],
    ):
        assert _classify_paths(change)["backend"] == "false", change


def _git(repository: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repository, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repository: Path, path: str) -> str:
    target = repository / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"{path}\n")
    _git(repository, "add", path)
    _git(repository, "commit", "--quiet", "-m", f"change {path}")
    return _git(repository, "rev-parse", "HEAD")


def _release(repository: Path, sha: str) -> None:
    """What publication leaves behind: a lightweight `agent-<sha>` tag."""
    _git(repository, "tag", f"agent-{sha}", sha)


def _classify_push(repository: Path, sha: str, *, before: str) -> dict[str, str]:
    """Run the real classifier for a push, against real history and tags."""
    script = str(step("Classify changed paths", job="changes")["run"])
    output = repository.parent / f"outputs-{sha}"
    subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script],
        cwd=repository,
        env={
            **os.environ,
            "GITHUB_EVENT_NAME": "push",
            "GITHUB_SHA": sha,
            "BEFORE": before,
            "GITHUB_OUTPUT": str(output),
        },
        check=True,
        capture_output=True,
        text=True,
    )
    return dict(line.split("=", 1) for line in output.read_text().splitlines())


@pytest.fixture
def history(tmp_path: Path) -> Path:
    repository = tmp_path / "repository"
    repository.mkdir()
    _git(repository, "init", "--quiet", "--initial-branch=dev")
    for key, value in (
        ("user.name", "CI fixture"),
        ("user.email", "ci@example.invalid"),
        ("commit.gpgsign", "false"),
        ("tag.gpgsign", "false"),
        ("core.hooksPath", str(tmp_path / "no-hooks")),
    ):
        _git(repository, "config", key, value)
    return repository


SELECTS_NOTHING = {
    "backend": "false",
    "web": "false",
    "docker": "false",
    "docs": "false",
    "kata": "false",
    "image_scope": "all",
}
SELECTS_EVERYTHING = {
    "backend": "true",
    "web": "true",
    "docker": "true",
    "docs": "true",
    "kata": "true",
    "image_scope": "all",
}


def test_a_push_is_checked_against_the_newest_release_not_the_previous_push(
    history: Path,
) -> None:
    """A docs-only push after an unreleased backend change still checks the backend.

    The backend commit's own run failed, or was cancelled by the push after it,
    so it was never released. Diffing from the previous push left its change
    out: every job skipped, the gate passed, and publication released a commit
    whose backend no run had checked.
    """
    released = _commit(history, "README.md")
    _release(history, released)
    unreleased = _commit(history, "apps/backend/cloud_agent/feature.py")
    docs = _commit(history, "docs/feature.md")
    selected = _classify_push(history, docs, before=unreleased)
    assert selected["backend"] == "true"
    assert selected["docker"] == "true"


def test_the_real_kata_check_runs_for_an_unreleased_runner_change(history: Path) -> None:
    """It is skipped only while the runner and the sandbox stay as released.

    A runner change whose own run was cancelled or failed still reaches the
    check on the next push, whatever that push changed; a control-plane change
    does not, since the images the check starts are the release's own.
    """
    released = _commit(history, "README.md")
    _release(history, released)
    control = _commit(history, "apps/backend/cloud_agent/feature.py")
    assert _classify_push(history, control, before=released)["kata"] == "false"
    runner = _commit(history, "apps/backend/cloud_agent_host/feature.py")
    docs = _commit(history, "docs/feature.md")
    assert _classify_push(history, docs, before=runner)["kata"] == "true"


def test_a_file_moved_out_of_an_image_still_changes_that_image(history: Path) -> None:
    """Git reports a rename by its destination unless told otherwise.

    Moved from the runner's packages to the control plane's, the file would
    have left only a control-plane path in the list, and the runner image it
    no longer contains would have skipped the real-Kata check.
    """
    released = _commit(history, "apps/backend/cloud_agent_host/helper.py")
    _release(history, released)
    (history / "apps/backend/cloud_agent").mkdir(parents=True)
    _git(
        history,
        "mv",
        "apps/backend/cloud_agent_host/helper.py",
        "apps/backend/cloud_agent/helper.py",
    )
    _git(history, "commit", "--quiet", "-m", "move helper")
    moved = _git(history, "rev-parse", "HEAD")
    assert _classify_push(history, moved, before=released)["kata"] == "true"


def test_a_non_ascii_path_is_matched_as_spelled(history: Path) -> None:
    """Git quotes such a name by default, and a quoted path matches nothing."""
    released = _commit(history, "README.md")
    _release(history, released)
    accented = _commit(history, "apps/backend/cloud_agent_host/caf\u00e9.py")
    selected = _classify_push(history, accented, before=released)
    assert selected["kata"] == "true"
    assert selected["docker"] == "true"


def test_a_push_right_after_a_release_keeps_the_path_filter(history: Path) -> None:
    released = _commit(history, "apps/backend/cloud_agent/feature.py")
    _release(history, released)
    docs = _commit(history, "docs/feature.md")
    # A Markdown change builds the documentation site and nothing else.
    assert _classify_push(history, docs, before=released) == {**SELECTS_NOTHING, "docs": "true"}


def test_a_push_with_no_release_behind_it_runs_everything(history: Path) -> None:
    first = _commit(history, "README.md")
    docs = _commit(history, "docs/feature.md")
    assert _classify_push(history, docs, before=first) == SELECTS_EVERYTHING


def test_a_rerun_of_a_released_commit_is_not_compared_with_its_own_release(
    history: Path,
) -> None:
    """Otherwise the re-run would find nothing changed and check nothing."""
    released = _commit(history, "README.md")
    _release(history, released)
    backend = _commit(history, "apps/backend/cloud_agent/feature.py")
    first_run = _classify_push(history, backend, before=released)
    _release(history, backend)
    assert _classify_push(history, backend, before=released) == first_run
    assert first_run["backend"] == "true"


def test_real_upload_limits_are_checked_by_compose_ci() -> None:
    """Static caps also need a real nginx syntax/path/body-limit regression.

    On the nginx the edge runs, pinned: a floating tag would check the configs
    against whatever that tag pointed to on the day of the run.
    """
    check = step("Upload limits match encoded attachments", job="compose")
    edge = yaml.safe_load(CONTROL_PLANE_STACK.read_text())["services"]["edge"]["image"]
    assert artifact_compose.is_pinned(edge), edge
    assert check["env"]["AGENT_UPLOAD_TEST_NGINX_IMAGE"] == edge
    assert "docker --host=unix:///var/run/docker.sock pull" in check["run"]
    assert "pytest -q -m external tests/external/test_upload_edge_limits.py" in check["run"]


def _check_rendered_stack(tmp_path: Path, stack: dict[str, Any]) -> subprocess.CompletedProcess:
    """Run the compose job's security check on ``stack``, as the job runs it."""
    run = str(step("The rendered stack keeps its security properties", job="compose")["run"])
    source = run.split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    (tmp_path / "rendered.yml").write_text(yaml.safe_dump(stack))
    return subprocess.run(
        [sys.executable, "-c", source],
        env={**os.environ, "RUNNER_TEMP": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_compose_job_pins_who_holds_the_docker_socket(tmp_path: Path) -> None:
    """`:ro` does not narrow the Docker API; the holders are what CI can pin.

    Whatever can connect to the socket can start a privileged container with
    the host's root mounted. The check used to fail only a writable mount and
    report "docker socket read-only" as the property, so a third service
    holding the socket read-only passed. The shipped stack is the positive
    control: its values are uninterpolated, and every comparison still holds.
    """
    shipped = yaml.safe_load(HOST_STACK.read_text())
    passed = _check_rendered_stack(tmp_path, shipped)
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert "held by runner and sandbox manager only" in passed.stdout
    assert "read-only" not in passed.stdout

    third = copy.deepcopy(shipped)
    tunnel = third["services"]["control-plane-tunnel"]
    tunnel["volumes"].append("/var/run/docker.sock:/var/run/docker.sock:ro")
    refused = _check_rendered_stack(tmp_path, third)
    assert refused.returncode == 1
    assert "control-plane-tunnel" in refused.stdout

    renamed = copy.deepcopy(shipped)
    renamed["services"]["control-plane-tunnel"]["volumes"].append(
        {
            "type": "bind",
            "source": "/var/run/docker.sock",
            "target": "/run/engine.sock",
            "read_only": True,
        }
    )
    refused = _check_rendered_stack(tmp_path, renamed)
    assert refused.returncode == 1, "a socket mounted under another name is still the socket"
    assert "control-plane-tunnel" in refused.stdout


def test_a_failed_run_leaves_nothing_behind() -> None:
    """On every persistent runner, whatever happened; a hosted VM is deleted whole.

    Six cells of one run share a run id, an attempt — and often a Docker host.
    A label built from the first two is identical for all of them, so the first
    cell to finish removed the others' containers while they were still being
    tested, until the artifact name went into the label.
    """
    naming = str(step("Name this cell")["run"])
    assert "matrix.artifact.name" in naming, (
        "the label has to differ per cell, or cleanup reaches into the other five"
    )
    names = [cell["name"] for cell in cells()]
    assert len(set(names)) == len(names)
    cleanup = step("Drop this run's")
    assert cleanup["if"] == "always() && runner.environment != 'github-hosted'"
    run = str(cleanup["run"])
    assert run.index("docker rm") < run.index("docker image rm"), (
        "containers first: an image with a container still referencing it is not removed, "
        "even with -f, so the other order silently leaves both"
    )
    assert 'label=io.hybridinference.smoke.run=${SUFFIX}"' in run, (
        "cleanup must be scoped to this run: a shared runner hosts two jobs at once, and "
        "`--filter name=smoke-` reaches into the other one — which is how the control cell "
        "lost its application container mid-poll"
    )
    assert "docker image rm -f" not in run, (
        "not forced: two runs of the same commit build the same image id under different "
        "tags on a shared runner, and a forced removal takes their containers with it. That "
        "is how the since-removed egress cell's container disappeared between `docker run` "
        "and its first "
        "`docker inspect`."
    )
