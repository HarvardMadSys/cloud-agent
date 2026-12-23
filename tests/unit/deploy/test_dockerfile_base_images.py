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

import fnmatch
import re
from pathlib import Path
from typing import Any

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


def test_dependabot_reads_this_repositorys_own_actions():
    """`/` alone covers the workflows, so an action's own pins would never move."""
    config = yaml.safe_load((REPO_ROOT / ".github/dependabot.yml").read_text(encoding="utf-8"))
    (update,) = (u for u in config["updates"] if u["package-ecosystem"] == "github-actions")
    assert list((REPO_ROOT / ".github/actions").glob("*/action.yml")), "guards the guard"
    assert {"/", "/.github/actions/*"} <= set(update["directories"])


def test_dependabot_proposes_the_new_digests():
    config = yaml.safe_load((REPO_ROOT / ".github/dependabot.yml").read_text(encoding="utf-8"))
    docker = {
        directory
        for update in config["updates"]
        if update["package-ecosystem"] == "docker"
        for directory in update.get("directories", [update.get("directory")])
    }
    assert {f"/{path.parent.relative_to(REPO_ROOT).as_posix()}" for path in DOCKERFILES} <= docker


def _base_images() -> set[str]:
    """The name Dependabot knows each image by that a Dockerfile builds from."""
    names: set[str] = set()
    for path in DOCKERFILES:
        stages: set[str] = set()
        for line in _instructions(path):
            if match := _FROM.match(line):
                if match["image"] not in stages:
                    names.add(match["image"].split("@", 1)[0].rsplit(":", 1)[0])
                if match["stage"]:
                    stages.add(match["stage"])
    return names


def _ignored(update: dict[str, Any], name: str) -> set[str]:
    """What Dependabot ignores for ``name``: every rule whose name pattern matches it."""
    every = [
        "version-update:semver-major",
        "version-update:semver-minor",
        "version-update:semver-patch",
    ]
    return {
        kind
        for rule in update.get("ignore", [])
        if fnmatch.fnmatchcase(name, rule["dependency-name"])
        for kind in rule.get("update-types", every)
    }


def test_node_minor_releases_come_through_in_a_pull_request_of_their_own():
    """Node publishes security releases on its newest minor only.

    With its minors ignored, Dependabot proposes nothing once Node 22 has a
    newer minor, and the web server and the sandbox stay on the old one
    without Node's fixes, which the floating ``node:22-*`` tags they replaced
    picked up at the next build. A new major stays a decision (CI pins Node's
    beside Dockerfile.web), and so does a new minor of every other image.
    """
    config = yaml.safe_load((REPO_ROOT / ".github/dependabot.yml").read_text(encoding="utf-8"))
    (update,) = (u for u in config["updates"] if u["package-ecosystem"] == "docker")
    images = _base_images()
    assert "node" in images, "guards the guard: the web server and the sandbox run Node"
    for name in images:
        ignored = _ignored(update, name)
        assert "version-update:semver-major" in ignored, name
        assert ("version-update:semver-minor" in ignored) == (name != "node"), name
        assert "version-update:semver-patch" not in ignored, name
    # A dependency joins the first group it matches: Node's minors must reach
    # their own before the catch-all, where one would hold every refresh back.
    groups = list(update["groups"].values())
    (node,) = (group for group in groups if group.get("update-types") == ["minor"])
    assert node["patterns"] == ["node"]
    (refreshes,) = (group for group in groups if group["patterns"] == ["*"])
    assert groups.index(node) < groups.index(refreshes)
