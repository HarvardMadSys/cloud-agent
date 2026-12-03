"""Every image a Dockerfile builds from is named by version tag and digest.

A tag alone builds from whatever it points to on the day, so one release's
images would not be the ones its commit reviewed, and a re-pushed or hijacked
tag would reach every image built next. That matters most for the runner,
which copies the ``docker`` client out of ``docker:*-cli``: the runner and the
Sandbox Manager hold the host's Docker socket (AGENTS.md §7). Dependabot
proposes each new digest as a pull request (``.github/dependabot.yml``); it
reads ``FROM`` lines only, so an image used by ``COPY --from`` is a named stage.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml
from deploy.release import artifact_compose as ac

REPO_ROOT = Path(__file__).resolve().parents[3]
DOCKERFILES = sorted((REPO_ROOT / "deploy").rglob("Dockerfile*"))

_FROM = re.compile(
    r"^FROM\s+(?:--platform=\S+\s+)?(?P<image>\S+)(?:\s+AS\s+(?P<stage>\S+))?\s*$", re.I
)
_COPY_FROM = re.compile(r"^COPY\s+.*--from=(?P<source>\S+)", re.I)


def _instructions(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]


def test_the_guard_sees_the_dockerfiles():
    """Guards the guard: an empty list would pass every check below."""
    names = {path.relative_to(REPO_ROOT).as_posix() for path in DOCKERFILES}
    assert {
        "deploy/host/Dockerfile.agent-runner",
        "deploy/sandbox/Dockerfile.agent-sandbox",
        "deploy/control-plane/Dockerfile",
    } <= names


@pytest.mark.parametrize("path", DOCKERFILES, ids=lambda path: path.name)
def test_every_base_image_is_pinned_by_version_and_digest(path: Path) -> None:
    stages: set[str] = set()
    for line in _instructions(path):
        if match := _FROM.match(line):
            image = match["image"]
            if image not in stages:
                assert ac.is_pinned(image), f"{path.name}: {line} can move"
            if match["stage"]:
                stages.add(match["stage"])
        elif match := _COPY_FROM.match(line):
            assert match["source"] in stages, (
                f"{path.name}: {line} copies from an image, not a stage Dependabot updates"
            )


def test_dependabot_proposes_the_new_digests():
    config = yaml.safe_load((REPO_ROOT / ".github/dependabot.yml").read_text(encoding="utf-8"))
    docker = {
        directory
        for update in config["updates"]
        if update["package-ecosystem"] == "docker"
        for directory in update.get("directories", [update.get("directory")])
    }
    assert {f"/{path.parent.relative_to(REPO_ROOT).as_posix()}" for path in DOCKERFILES} <= docker
