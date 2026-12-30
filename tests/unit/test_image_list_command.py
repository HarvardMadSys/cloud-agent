"""The command of the operations guide that lists this product's images on a machine.

It runs as written there, against a stand-in for Docker.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

from cloud_agent_host.container.chat_sandbox_models import CHECKPOINT_IMAGE_REPOSITORY
from cloud_agent_host.container.runtime_images import repository
from cloud_agent_shared.environment_snapshots import SNAPSHOT_IMAGE_REPOSITORY

_ROOT = Path(__file__).resolve().parents[2]
_ROLE = "io.hybridinference.artifact.role"

#: A container is named after its image. `FAILS` is the command that ends with an error.
_DOCKER = rf"""#!/bin/bash
if [ "$1 $2" = "$FAILS" ]; then echo "Cannot connect to the Docker daemon" >&2; exit 1; fi
case "$*" in
  "ps --all --quiet") printf '%s' "$CONTAINERS" ;;
  "inspect --type container --format {{{{.Image}}}} "*) shift 5; printf '%s\n' "$@" ;;
  # Without --all, Docker 29 leaves out images without a tag, so every one pulled by digest.
  "image ls --all --no-trunc --filter label={_ROLE} --format "\
"{{{{.ID}}}}|{{{{.CreatedAt}}}}|{{{{.Size}}}}|{{{{.Repository}}}}|{{{{.Tag}}}}|{{{{.Digest}}}}")
    printf '%s' "$IMAGES" ;;
  *) echo "unexpected: $*" >&2; exit 64 ;;
esac
"""

_A, _B, _C, _D = (f"sha256:{digit * 64}" for digit in "abcd")
_EARLY, _LATE = "2026-12-01 10:00:00 +0000 UTC", "2026-12-20 10:00:00 +0000 UTC"
_IMAGES = f"""\
{_A}|{_LATE}|900MB|app-control-plane|v2|<none>
{_B}|{_EARLY}|890MB|app-control-plane|v1|<none>
{_C}|{_EARLY}|2.1GB|registry.example/sandbox|<none>|{_C}
{_D}|{_EARLY}|2.1GB|<none>|<none>|<none>
"""


def _section() -> str:
    guide = (_ROOT / "docs/developer/operations.md").read_text()
    _, _, section = guide.partition("\n### Removing the images of earlier releases\n")
    return section.partition("\n### ")[0]


def _list(
    tmp_path: Path, *, images: str = _IMAGES, containers: str = "", fails: str = ""
) -> subprocess.CompletedProcess[str]:
    (command,) = re.findall(r"```bash\n(.*?)```", _section(), re.DOTALL)
    docker = tmp_path / "docker"
    docker.write_text(_DOCKER)
    docker.chmod(0o755)
    return subprocess.run(
        ["bash", "-c", command],
        env={
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "IMAGES": images,
            "CONTAINERS": containers,
            "FAILS": fails,
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_each_image_is_listed_with_its_use(tmp_path: Path) -> None:
    result = _list(tmp_path, containers=f"{_A}\n{_A}\n{_C}\n")
    assert (result.returncode, result.stderr) == (0, "")
    header, *rows = [re.split(r"  +", line) for line in result.stdout.splitlines()]
    assert header == ["IN USE", "ID", "CREATED", "SIZE", "IMAGE"]
    assert rows == [
        ["yes", "a" * 12, _LATE, "900MB", "app-control-plane:v2"],
        ["no", "b" * 12, _EARLY, "890MB", "app-control-plane:v1"],
        ["yes", "c" * 12, _EARLY, "2.1GB", f"registry.example/sandbox@{_C}"],
        ["no", "d" * 12, _EARLY, "2.1GB", "<none>:<none>"],
    ]


def test_a_machine_without_containers_or_images(tmp_path: Path) -> None:
    rows = _list(tmp_path).stdout.splitlines()[1:]
    assert [row.split()[0] for row in rows] == ["no"] * 4
    result = _list(tmp_path, images="")
    assert (result.returncode, len(result.stdout.splitlines())) == (0, 1)


@pytest.mark.parametrize("fails", ["ps --all", "inspect --type", "image ls"])
def test_nothing_is_listed_as_unused_when_docker_fails(tmp_path: Path, fails: str) -> None:
    result = _list(tmp_path, containers=f"{_A}\n", fails=fails)
    assert result.returncode != 0
    assert result.stdout == ""
    assert "Cannot connect" in result.stderr


def test_the_guide_names_what_the_code_and_the_dockerfiles_use() -> None:
    labelled = {
        role
        for path in (_ROOT / "deploy").glob("*/Dockerfile*")
        for role in re.findall(rf'{re.escape(_ROLE)}="(\w+)"', path.read_text())
    }
    assert labelled == {"control", "web", "runner", "tunnel", "sandbox"}
    section = _section()
    for name, part in (
        (repository("a-host"), "-agent-runtime-"),
        (f"{CHECKPOINT_IMAGE_REPOSITORY}/", "-checkpoint/"),
        (f"{SNAPSHOT_IMAGE_REPOSITORY}/", "-environment/"),
    ):
        assert part in name
        assert f"`{part}`" in section
