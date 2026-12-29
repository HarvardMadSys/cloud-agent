"""The image job builds every artifact, starts it where it runs, and cannot publish.

The checks themselves are covered by `test_artifact_smoke.py`.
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
    return {f"--role {role}" for role in smoke.ROLES}


def test_every_artifact_a_release_carries_is_built_and_started_once() -> None:
    covered = [cell["smoke_args"] for cell in cells()]
    assert sorted(covered) == sorted(expected_smoke_args()), (
        "the matrix and the start checks disagree; every artifact in the release contract is "
        "built and started exactly once"
    )
    assert len(covered) == len(set(covered)), "a cell is duplicated"


def test_each_cell_runs_on_its_own_architecture() -> None:
    """The pool label and the declared architecture have to be the same machine."""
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
    """A pull request must not be able to reach a registry, however it changes the file."""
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
# the sandbox cell builds and starts.
SHARED_MCP_STEPS = (
    "Free unused SDKs on the hosted sandbox runner",
    "Reuse this runner's builder, or make one",
    "Build ${{ matrix.artifact.name }}",
    "Build ${{ matrix.artifact.name }} (retry)",
    "Free the hosted sandbox builder's unused cache",
    "Isolate uv cache dir",
    "Install uv",
    "Drop this run's containers and image",
)


def _mcp_case_step() -> dict[str, Any]:
    return next(
        candidate
        for candidate in workflow()["jobs"]["mcp"]["steps"]
        if "retains MCP through resume" in str(candidate.get("name", ""))
    )


SANDBOX_CELL_SELECTION = "not kilo]"


def test_every_event_gives_kilo_its_own_vms() -> None:
    """Every event runs all ten cases: eight in the sandbox cell, Kilo's apart.

    Each Kilo case needs most of the test's 180s turn timeout by itself, and
    beside another one it runs past it.
    """
    jobs = workflow()["jobs"]
    in_cell = step("All five CLIs retain MCP")
    assert in_cell["if"] == "matrix.artifact.name == 'sandbox'"
    assert in_cell["env"]["MCP_TEST_SELECTION"] == SANDBOX_CELL_SELECTION
    assert jobs["mcp"]["if"] == (
        "needs.changes.outputs.images == 'true' && needs.changes.outputs.image_scope != 'web'"
    )
    assert jobs["mcp"]["needs"] == "changes"
    assert jobs["mcp"]["strategy"]["fail-fast"] is False
    gate = jobs["ci-gate"]
    assert "mcp" in gate["needs"]
    assert "mcp=${{ needs.mcp.result }}" in str(step("Every job succeeded", job="ci-gate")["env"])


def _selects(expression: str, case: str) -> bool:
    """`-k` for the two shapes used here: `<id fragment>` and `not <id fragment>`."""
    negated = expression.startswith("not ")
    fragment = expression.removeprefix("not ").lower()
    return (fragment in case.lower()) != negated


def test_the_mcp_cells_partition_the_parity_suite() -> None:
    """Every case runs exactly once, on every event.

    Collected from the real test file, so a new parametrization cannot go
    untested.
    """
    collected = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-m", "external", PARITY],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    cases = {line for line in collected.splitlines() if line.startswith(f"{PARITY}::")}
    assert len(cases) == 10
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
    assert len([case for case in cases if _selects("not kilo]", case)]) == 8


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
    assert steps[-1]["name"] == "Drop this run's containers and image"
    assert not any("secrets." in str(candidate) for candidate in steps)


def test_the_web_image_ships_the_node_major_ci_checks_the_app_with() -> None:
    """CI lints, tests and builds the app on one Node major; the image must run that one."""
    majors = re.findall(r"^FROM node:(\d+)\b", WEB_DOCKERFILE.read_text(), re.MULTILINE)
    stages = re.findall(r"^FROM ", WEB_DOCKERFILE.read_text(), re.MULTILINE)
    assert len(majors) == len(stages) == 2, "a builder and a runtime stage, both on Node"
    expected = str(workflow()["env"]["NODE_VERSION"])
    assert set(majors) == {expected}, f"Dockerfile.web uses Node {majors}, CI uses {expected}"
    caches = yaml.safe_load((REPO_ROOT / ".github/workflows/pr-caches.yml").read_text())
    assert str(caches["env"]["NODE_VERSION"]) == expected


def _classify_paths(paths: list[str], event: str = "push") -> dict[str, str]:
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
            "GITHUB_EVENT_NAME": event,
            "GITHUB_SHA": "b" * 40,
            "BEFORE": "a" * 40,
            "PR_BASE_SHA": "a" * 40,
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
    """Repository paths one Dockerfile COPYs out of the build context."""
    sources = set()
    text = re.sub(r"\\\n\s*", " ", dockerfile.read_text())
    for line in text.splitlines():
        if not line.startswith("COPY") or "--from=" in line:
            continue
        arguments = [word for word in shlex.split(line)[1:] if not word.startswith("--")]
        for source in arguments[:-1]:
            if "*" in source:
                matched = {str(p.relative_to(REPO_ROOT)) for p in REPO_ROOT.glob(source)}
                assert matched, f"{dockerfile.name} copies {source}, which matches nothing"
                sources |= matched
            elif not source.startswith("/"):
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
    """Its tests read files the classifier counts as docs or the web app."""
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
    # A docs- or web-only change may skip the job because no test it runs, and
    # no helper those import directly, reads a file there. Backend modules set
    # `backend` themselves; protocol_compat's NOTICE.md and license, which one
    # of them packages, are read by none of the tests.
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
    """They run whenever `backend` does: their tests and helpers read no docs or web files."""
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
    "images": "false",
    "docs": "false",
    "kata": "false",
    "image_scope": "all",
}
SELECTS_EVERYTHING = {
    "backend": "true",
    "web": "true",
    "docker": "true",
    "images": "true",
    "docs": "true",
    "kata": "true",
    "image_scope": "all",
}


def test_a_push_is_checked_against_the_newest_release_not_the_previous_push(
    history: Path,
) -> None:
    """A docs-only push after an unreleased backend change still checks the backend.

    Diffed from the previous push, the backend commit would be released
    unchecked.
    """
    released = _commit(history, "README.md")
    _release(history, released)
    unreleased = _commit(history, "apps/backend/cloud_agent/feature.py")
    docs = _commit(history, "docs/feature.md")
    selected = _classify_push(history, docs, before=unreleased)
    assert selected["backend"] == "true"
    assert selected["docker"] == "true"


def test_the_real_kata_check_runs_for_an_unreleased_runner_change(history: Path) -> None:
    """It is skipped only while the runner and the sandbox stay as released."""
    released = _commit(history, "README.md")
    _release(history, released)
    control = _commit(history, "apps/backend/cloud_agent/feature.py")
    assert _classify_push(history, control, before=released)["kata"] == "false"
    runner = _commit(history, "apps/backend/cloud_agent_host/feature.py")
    docs = _commit(history, "docs/feature.md")
    assert _classify_push(history, docs, before=runner)["kata"] == "true"


def test_a_file_moved_out_of_an_image_still_changes_that_image(history: Path) -> None:
    """Git reports a rename by its destination unless told otherwise."""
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
    """The upload caps are checked against the pinned nginx the edge runs."""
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
    """`:ro` does not narrow the Docker API; the holders are what CI can pin."""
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

    The label names the artifact, because one run's cells often share a Docker
    host.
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
