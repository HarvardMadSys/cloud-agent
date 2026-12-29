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
        "deploy/release/smoke.py",
        "pyproject.toml",
        ".github/workflows/ci.yml",
    ],
)
def test_shared_inputs_and_mixed_changes_keep_the_complete_catalog(extra: str) -> None:
    selected = _classify_paths(["apps/frontend/src/app/page.tsx", extra])
    assert selected["docker"] == "true"
    assert selected["image_scope"] == "all"
    assert image_matrix(selected["image_scope"]) == cells()


def _image_inputs() -> dict[str, set[str]]:
    """Each copied or embedded input, with every image that ships it."""
    inputs: dict[str, set[str]] = {}
    for cell in cells():
        sources = _copied_paths(REPO_ROOT / cell["dockerfile"]) | {cell["dockerfile"]}
        if cell["name"] == "control":
            sources.update(build_host_bundle.PACKAGE_ROOTS)
            sources.update(build_host_bundle.host_files(REPO_ROOT))
        for source in sources:
            probe = f"{source}/module.py" if (REPO_ROOT / source).is_dir() else source
            inputs.setdefault(probe, set()).add(cell["name"])
    return inputs


def test_each_copied_or_embedded_input_selects_the_image_that_ships_it() -> None:
    missed = {}
    for path, names in sorted(_image_inputs().items()):
        selected = _classify_paths([path])
        built = {cell["name"] for cell in image_matrix(selected["image_scope"])}
        if selected["docker"] != "true" or not names <= built:
            missed[path] = selected
    assert not missed


SOURCE_ONLY = [
    ["apps/frontend/src/app/page.tsx"],
    ["apps/backend/cloud_agent/api/jobs.py", "tests/unit/test_jobs.py"],
    ["apps/backend/cloud_agent_host/runner.py", "apps/frontend/e2e/chat.spec.ts"],
    ["apps/backend/openapi.json", "apps/frontend/eslint-ratchet.json", "docs/feature.md"],
]


@pytest.mark.parametrize("paths", SOURCE_ONLY, ids=lambda paths: paths[0])
def test_a_source_only_pull_request_leaves_the_images_to_the_push_after_it(
    paths: list[str],
) -> None:
    """The images took most of a pull request's hosted VMs, and the push builds them all.

    `compose` still runs: its container tests are the only ones that run some host source.
    """
    pull_request = _classify_paths(paths, event="pull_request")
    push = _classify_paths(paths)
    assert (pull_request["images"], push["images"]) == ("false", "true")
    # Nothing else narrows.
    assert {**pull_request, "images": "true"} == push
    jobs = workflow()["jobs"]
    assert jobs["changes"]["outputs"]["images"] == "${{ steps.classify.outputs.images }}"
    assert "outputs.images == 'true'" in jobs["artifacts"]["if"]
    assert "outputs.images == 'true'" in jobs["mcp"]["if"]
    assert "outputs.images" not in jobs["compose"]["if"]


def test_a_pull_request_that_changes_a_build_input_or_mcp_still_builds_images() -> None:
    """Alone, or beside source."""
    inputs = [
        *sorted(cell["dockerfile"] for cell in cells()),
        ".dockerignore",
        "pyproject.toml",
        "uv.lock",
        "deploy/host/sandbox_host.sh",
        "deploy/release/smoke.py",
        "tests/external/test_resident_mcp_parity.py",
        "apps/backend/migrations/versions/0001_change.py",
        "apps/frontend/package.json",
        "apps/frontend/package-lock.json",
        "apps/frontend/next.config.js",
        "apps/frontend/tailwind.config.ts",
        # Only the image jobs run the real CLIs against these.
        "apps/backend/cloud_agent/mcp/server.py",
        "apps/backend/cloud_agent_host/runtime_mcp.py",
        ".github/workflows/ci.yml",
        "scripts/ci_image_matrix.py",
    ]
    changes = [
        paths
        for path in inputs
        for paths in ([path], ["apps/backend/cloud_agent/api/jobs.py", path])
    ]
    assert not [
        paths
        for paths in changes
        if _classify_paths(paths, event="pull_request")["images"] != "true"
    ]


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


def test_a_change_to_what_the_kata_check_starts_runs_it() -> None:
    """Every input of the runner and the sandbox, their directories, and CI."""
    inputs = [
        *_kata_inputs(),
        "deploy/host/sandbox_host.sh",
        "deploy/host/setup_kata_runtime.sh",
        "deploy/host/docker-compose.sandbox.yml",
        ".gitattributes",
        ".github/workflows/ci.yml",
        "scripts/ci_image_matrix.py",
    ]
    assert not [path for path in inputs if _classify_paths([path])["kata"] != "true"]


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
        "apps/frontend/src/app/page.tsx",
        "deploy/control-plane/Dockerfile",
        "docs/feature.md",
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


def _compose_inputs() -> list[str]:
    """The repository files `Compose resolves` renders, starts or runs."""
    from tests.external.test_upload_edge_limits import EDGE

    text = "\n".join(str(entry.get("run", "")) for entry in workflow()["jobs"]["compose"]["steps"])
    paths = set(re.findall(r"(?:deploy|tests/external)/[\w./-]+\.(?:ya?ml|conf|py)", text))
    paths.add(EDGE.relative_to(REPO_ROOT).as_posix())
    # What the upload test imports, and what every `uv run` resolves.
    paths |= {"apps/backend/cloud_agent/attachments/models.py", "pyproject.toml", "uv.lock"}
    assert all((REPO_ROOT / path).is_file() for path in paths), sorted(paths)
    return sorted(paths)


def test_compose_skips_only_a_change_whose_image_inputs_are_all_web_app() -> None:
    """The web app is none of the job's inputs, so a change to it alone checks nothing new there.

    A change to any input, beside a web app change or alone, still runs it.
    """
    jobs = workflow()["jobs"]
    assert jobs["compose"]["if"] == jobs["mcp"]["if"].replace("outputs.images", "outputs.docker")
    web_only = _classify_paths(["apps/frontend/src/app/page.tsx", "docs/developer/web-app.md"])
    assert (web_only["docker"], web_only["image_scope"]) == ("true", "web")
    inputs = _compose_inputs()
    assert "deploy/host/docker-compose.sandbox.yml" in inputs
    assert "tests/external/test_retained_command_limits.py" in inputs
    for path in inputs:
        for change in ([path], ["apps/frontend/src/app/page.tsx", path]):
            selected = _classify_paths(change)
            assert selected["docker"] == "true", change
            assert selected["image_scope"] != "web", change


def test_unresolved_scopes_fail_open_to_all_images() -> None:
    assert image_matrix("") == image_matrix("unknown") == cells()


@pytest.mark.parametrize("scope", ["web"])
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
