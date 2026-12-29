"""A host rollout keeps the images its serving containers run from.

Docker's containerd image store forgets an image once a build or a pull takes its
last tag. The network guard of the serving sandbox manager starts helpers from that
image, and stops every running sandbox when it cannot.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.unit.test_retained_deploy import _add_required_host_paths, _host, _run, _write_executable

if TYPE_CHECKING:
    from pathlib import Path

OLD = "a" * 64
NEW = "b" * 64
KEPT = f"test-retained-running:{OLD}"


def _image_store(
    tmp_path: Path,
    *,
    lost: bool = False,
    lookup_fails: bool = False,
    tag_fails: bool = False,
    build_fails: bool = False,
    turn_starts: bool = True,
) -> dict[str, str]:
    """A host whose Docker keeps an image only while a tag names it.

    ``tags`` holds one ``<tag> <id>`` line per tag. Every command the image store does
    not answer goes to the ordinary fake.
    """
    env = _host(tmp_path, turn_starts=turn_starts)
    _add_required_host_paths(env, tmp_path)
    env["AGENT_DEPLOYMENT_SHA"] = "target-sha"
    env["COMPOSE_PROJECT"] = "test-retained"
    store = tmp_path / "store"
    store.mkdir()
    (store / "tags").write_text("" if lost else f"test-retained-runner:latest {OLD}\n")
    (store / "log").touch()
    _write_executable(
        store / "docker",
        f"""#!/bin/bash
tags={store}/tags
echo "$*" >> {store}/log
case "$*" in
  *' build --provenance=false')
    {"exit 1" if build_fails else ":"}
    sed -i '/^test-retained-runner:latest /d' "$tags"
    echo 'test-retained-runner:latest {NEW}' >> "$tags" ;;
  'container inspect --format {{{{.Image}}}} '*) echo 'sha256:{OLD}' ;;
  'image inspect '*)
    {"echo 'Cannot connect to the Docker daemon' >&2; exit 1" if lookup_fails else ":"}
    grep -q " ${{3#sha256:}}$" "$tags" && exit 0
    echo "Error response from daemon: No such image: $3" >&2
    exit 1 ;;
  'image tag '*)
    {"exit 1" if tag_fails else ":"}
    grep -q " ${{3#sha256:}}$" "$tags" || exit 1
    grep -qx "$4 ${{3#sha256:}}" "$tags" || echo "$4 ${{3#sha256:}}" >> "$tags" ;;
  'image ls --format {{{{.Repository}}}}:{{{{.Tag}}}} '*) grep -o "^$5:[^ ]*" "$tags" || true ;;
  'image rm '*) sed -i "/^$3 /d" "$tags" ;;
  *) exec {tmp_path}/bin/docker "$@" ;;
esac
""",
    )
    env["PATH"] = f"{store}:{env['PATH']}"
    return env


def _tags(tmp_path: Path) -> dict[str, str]:
    lines = (tmp_path / "store/tags").read_text().splitlines()
    return dict(line.split(" ") for line in lines)


def _built(tmp_path: Path) -> bool:
    log = (tmp_path / "store/log").read_text()
    return " build --provenance=false\n" in log


def test_prepare_keeps_the_image_the_serving_containers_run_from(tmp_path: Path) -> None:
    result = _run(_image_store(tmp_path), "prepare")

    assert result.returncode == 0, result.stderr
    assert _tags(tmp_path) == {"test-retained-runner:latest": NEW, KEPT: OLD}


def test_a_failed_build_and_its_retry_keep_the_serving_image(tmp_path: Path) -> None:
    env = _image_store(tmp_path, build_fails=True)
    assert _run(env, "prepare").returncode != 0
    assert _run(env, "prepare").returncode != 0

    assert _tags(tmp_path)[KEPT] == OLD


def test_activate_releases_the_image_once_its_containers_are_replaced(tmp_path: Path) -> None:
    result = _run(_image_store(tmp_path), "up")

    assert result.returncode == 0, result.stderr
    assert _tags(tmp_path) == {"test-retained-runner:latest": NEW}
    calls = (tmp_path / "store/log").read_text().splitlines()
    replaced = next(i for i, call in enumerate(calls) if " up -d --no-build" in call)
    assert calls.index(f"image rm {KEPT}") > replaced


def test_down_releases_an_image_kept_by_an_update_that_never_activated(tmp_path: Path) -> None:
    env = _image_store(tmp_path)
    assert _run(env, "prepare").returncode == 0
    assert KEPT in _tags(tmp_path)

    result = _run(env, "down")

    assert result.returncode == 0, result.stderr
    assert KEPT not in _tags(tmp_path)


def test_a_serving_image_that_cannot_be_kept_stops_the_rollout_before_the_build(
    tmp_path: Path,
) -> None:
    result = _run(_image_store(tmp_path, tag_fails=True), "prepare")

    assert result.returncode != 0
    assert "could not keep the image" in result.stderr
    assert not _built(tmp_path)


def test_a_failed_image_lookup_is_not_read_as_an_image_already_gone(tmp_path: Path) -> None:
    result = _run(_image_store(tmp_path, lookup_fails=True), "prepare")

    assert result.returncode != 0
    assert "Cannot connect to the Docker daemon" in result.stderr
    assert not _built(tmp_path)


def test_an_activation_that_fails_its_checks_keeps_the_image(tmp_path: Path) -> None:
    env = _image_store(tmp_path, turn_starts=False)
    env["SHARED_READY_TIMEOUT"] = "1"

    result = _run(env, "up")

    assert result.returncode != 0
    assert "deployment readiness check failed" in result.stderr
    assert _tags(tmp_path)[KEPT] == OLD


def test_a_serving_image_already_gone_does_not_block_the_repairing_rollout(tmp_path: Path) -> None:
    result = _run(_image_store(tmp_path, lost=True), "up")

    assert result.returncode == 0, result.stderr
    assert "is already gone" in result.stderr
    assert _tags(tmp_path) == {"test-retained-runner:latest": NEW}


@pytest.mark.parametrize("failing", ["runner_ps_exit", "sandbox_manager_ps_exit"])
def test_prepare_refuses_to_build_when_it_cannot_find_the_serving_containers(
    tmp_path: Path, failing: str
) -> None:
    env = _host(tmp_path, **{failing: 23})
    _add_required_host_paths(env, tmp_path)
    log = tmp_path / "docker-calls"
    env["DOCKER_CALL_LOG"] = str(log)

    result = _run(env, "prepare")

    assert result.returncode != 0
    assert "refusing to replace the image they use" in result.stderr
    assert " build --provenance=false" not in log.read_text()
