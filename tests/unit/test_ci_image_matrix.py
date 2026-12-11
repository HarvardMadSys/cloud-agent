"""Image selection covers changed inputs while keeping unrelated builds out."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from deploy.release import build_host_bundle
from scripts.ci_image_matrix import image_matrix

if TYPE_CHECKING:
    from pathlib import Path
from tests.unit.deploy.test_artifacts_workflow import (
    REPO_ROOT,
    _classify_paths,
    _copied_paths,
    cells,
    step,
    workflow,
)


@pytest.mark.parametrize(
    ("paths", "scope", "names"),
    [
        (["apps/frontend/src/app/page.tsx"], "web", {"web-root"}),
        (
            ["apps/frontend/package-lock.json", "docs/feature.md", "tests/unit/test_ui.py"],
            "web",
            {"web-root"},
        ),
        (["apps/backend/cloud_agent/api/jobs.py"], "backend", {"control", "runner", "sandbox"}),
        (["apps/backend/cloud_agent_host/runner.py"], "backend", {"control", "runner", "sandbox"}),
        (
            ["apps/backend/migrations/versions/next.py"],
            "backend",
            {"control", "runner", "sandbox"},
        ),
    ],
)
def test_source_only_changes_select_their_images(
    paths: list[str], scope: str, names: set[str]
) -> None:
    selected = _classify_paths(paths)
    assert selected["docker"] == "true"
    assert selected["image_scope"] == scope
    assert {cell["name"] for cell in image_matrix(scope)} == names


@pytest.mark.parametrize(
    "extra",
    [
        "apps/backend/cloud_agent/app.py",
        "deploy/control-plane/Dockerfile.web",
        "deploy/release/smoke.py",
        "deploy/sandbox/install-runtimes.sh",
        "tests/external/test_new_container_integration.py",
        "pyproject.toml",
        "uv.lock",
        "README.md",
        "LICENSE",
        ".dockerignore",
        ".github/workflows/ci.yml",
        "scripts/ci_image_matrix.py",
    ],
)
def test_shared_inputs_and_mixed_changes_keep_the_complete_catalog(extra: str) -> None:
    selected = _classify_paths(["apps/frontend/src/app/page.tsx", extra])
    assert selected["docker"] == "true"
    assert selected["image_scope"] == "all"
    assert image_matrix(selected["image_scope"]) == cells()


def _image_inputs() -> list[tuple[str, str]]:
    inputs = []
    for cell in cells():
        sources = _copied_paths(REPO_ROOT / cell["dockerfile"]) | {cell["dockerfile"]}
        if cell["name"] == "control":
            sources.update(build_host_bundle.PACKAGE_ROOTS)
            sources.update(build_host_bundle.HOST_FILES)
        for source in sorted(sources):
            probe = f"{source}/module.py" if (REPO_ROOT / source).is_dir() else source
            inputs.append((cell["name"], probe))
    return inputs


@pytest.mark.parametrize(("name", "path"), _image_inputs())
def test_each_copied_or_embedded_input_selects_the_image_that_ships_it(
    name: str, path: str
) -> None:
    selected = _classify_paths([path])
    assert selected["docker"] == "true"
    assert name in {cell["name"] for cell in image_matrix(selected["image_scope"])}


KATA_DOCKERFILES = (
    "deploy/host/Dockerfile.agent-runner",
    "deploy/sandbox/Dockerfile.agent-sandbox",
)


def _kata_inputs() -> list[str]:
    """What the two images the real-Kata check starts are built from."""
    sources = {".dockerignore", *KATA_DOCKERFILES}
    for dockerfile in KATA_DOCKERFILES:
        sources |= _copied_paths(REPO_ROOT / dockerfile)
    return [
        f"{source}/module.py" if (REPO_ROOT / source).is_dir() else source
        for source in sorted(sources)
    ]


@pytest.mark.parametrize(
    "path",
    [
        *_kata_inputs(),
        "deploy/host/sandbox_host.sh",
        "deploy/host/setup_kata_runtime.sh",
        "deploy/host/docker-compose.sandbox.yml",
        ".gitattributes",
        ".github/workflows/ci.yml",
        "scripts/ci_image_matrix.py",
    ],
)
def test_a_change_to_what_the_kata_check_starts_runs_it(path: str) -> None:
    """Every input of the runner and the sandbox, their directories, and CI."""
    assert _classify_paths([path])["kata"] == "true"


@pytest.mark.parametrize("dockerfile", KATA_DOCKERFILES)
def test_the_kata_images_take_repository_files_only_through_copy(dockerfile: str) -> None:
    """The inputs above are read from COPY lines, so nothing else may bring one in."""
    text = (REPO_ROOT / dockerfile).read_text()
    assert not re.search(r"^\s*ADD\s", text, re.MULTILINE)
    for mount in re.findall(r"--mount=type=bind,\S*", text):
        assert "from=" in mount, mount


@pytest.mark.parametrize(
    "path",
    [
        "apps/backend/cloud_agent/api/jobs.py",
        "apps/backend/migrations/versions/next.py",
        "apps/backend/openapi.json",
        "apps/frontend/src/app/page.tsx",
        "deploy/control-plane/Dockerfile",
        "deploy/release/smoke.py",
        "deploy/ci-runner/provision.sh",
        "tests/external/test_new_container_integration.py",
        "tests/unit/test_ui.py",
        "docs/feature.md",
        "LICENSE",
        "Makefile",
    ],
)
def test_a_change_the_kata_check_never_starts_leaves_it_out(path: str) -> None:
    """Neither image the check starts is built from these."""
    assert _classify_paths([path])["kata"] == "false"


def test_the_kata_job_runs_on_its_own_classification() -> None:
    jobs = workflow()["jobs"]
    assert jobs["changes"]["outputs"]["kata"] == "${{ steps.classify.outputs.kata }}"
    assert jobs["kata"]["if"] == (
        "github.event_name != 'pull_request' && github.ref == 'refs/heads/dev' && "
        "needs.changes.outputs.kata == 'true'"
    )


@pytest.mark.parametrize("scope", ["all", "", "unknown"])
def test_unresolved_scopes_fail_open_to_all_images(scope: str) -> None:
    assert image_matrix(scope) == cells()


@pytest.mark.parametrize("scope", ["all", "web", "backend"])
def test_the_workflow_emits_the_matrix_its_image_job_consumes(tmp_path: Path, scope: str) -> None:
    job = workflow()["jobs"]["changes"]
    assert job["outputs"]["artifacts"] == "${{ steps.images.outputs.artifacts }}"
    planner = step("Plan image checks", job="changes")
    assert planner["env"]["IMAGE_SCOPE"] == "${{ steps.classify.outputs.image_scope }}"
    output = tmp_path / "outputs"
    script = planner["run"].replace("python3", sys.executable, 1)
    subprocess.run(
        ["bash", "-c", script],
        cwd=REPO_ROOT,
        env={**os.environ, "IMAGE_SCOPE": scope, "GITHUB_OUTPUT": str(output)},
        check=True,
    )
    key, value = output.read_text().strip().split("=", 1)
    assert key == "artifacts"
    assert json.loads(value) == image_matrix(scope)
