"""``sandbox_host.sh`` keeps the images of the serving containers through an update.

``tests/external/test_update_keeps_serving_images.py`` proves what this is for on a real Docker.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from tests.unit.test_retained_deploy import (
    SANDBOX_HOST,
    _add_required_host_paths,
    _host,
    _run,
    _write_executable,
)

if TYPE_CHECKING:
    from pathlib import Path

IMAGE = "a" * 64
KEPT = f"test-retained-serving:{IMAGE}"
SANDBOX = "b" * 64
#: In the sandbox image's own repository, or a chat's ``name@digest`` is not found.
KEPT_SANDBOX = f"test-sandbox:test-retained-serving-{'b' * 12}"
#: What a release leaves alone: other deployments' names, and images in use by name.
OTHERS = ("other-serving:1", "test-sandbox:other-serving-1", "test-sandbox:latest")
_INSPECT_FAILS = f"  'image inspect '*' sha256:{IMAGE}') echo 'Error response from daemon: {{}}' >&2; exit 1 ;;\n"


def _update(
    tmp_path: Path, command: str, answers: str = "", **settings: str
) -> tuple[int, str, list[str]]:
    """Run ``command`` with one image behind both services; its status, stderr and Docker calls."""
    env = _host(tmp_path)
    _add_required_host_paths(env, tmp_path)
    env |= {"AGENT_DEPLOYMENT_SHA": "target-sha", **settings}
    log = tmp_path / "docker-calls"
    env["DOCKER_CALL_LOG"] = str(log)
    docker = tmp_path / "bin/docker"
    docker.rename(tmp_path / "bin/docker-base")
    _write_executable(
        docker,
        "#!/bin/sh\n"
        'case "$*" in\n'
        f"{answers}"
        "  *' ps -q runner sandbox-manager') printf 'runner-1\\nsandbox-manager-1\\n' ;;\n"
        f"  'container inspect --format {{{{.Image}}}} '*) echo sha256:{IMAGE} ;;\n"
        f"  'image inspect --format {{{{.Id}}}} test-sandbox:latest') echo sha256:{SANDBOX} ;;\n"
        f"  'image ls '*) printf '%s\\n' {' '.join((KEPT, KEPT_SANDBOX, *OTHERS))} ;;\n"
        '  *) exec "$0-base" "$@" ;;\n'
        "esac\n"
        'printf \'%s\\n\' "$*" >> "$DOCKER_CALL_LOG"\n',
    )
    result = _run(env, command)
    return result.returncode, result.stderr, log.read_text().splitlines()


def _position(calls: list[str], *words: str) -> int:
    return next(i for i, call in enumerate(calls) if all(word in call for word in words))


def test_an_update_names_the_serving_images_before_it_builds_and_lets_go_after(tmp_path) -> None:
    status, stderr, calls = _update(tmp_path, "up")

    assert status == 0, stderr
    kept = calls.index(f"tag sha256:{IMAGE} {KEPT}")
    released = calls.index(f"image rm {KEPT}")
    assert kept < _position(calls, " build ", "--provenance=false")
    assert _position(calls, " up -d ") < released


def test_an_update_holds_the_sandbox_image_until_it_is_activated(tmp_path) -> None:
    status, stderr, calls = _update(tmp_path, "up")

    assert status == 0, stderr
    kept = calls.index(f"tag sha256:{SANDBOX} {KEPT_SANDBOX}")
    assert kept < _position(calls, "build --provenance=false", "-t test-sandbox:latest")
    assert _position(calls, " up -d ") < calls.index(f"image rm {KEPT_SANDBOX}")
    assert not any(call == f"image rm {name}" for call in calls for name in OTHERS)


@pytest.mark.parametrize(
    ("name", "repository"),
    [
        ("sandbox", "sandbox"),
        ("registry.test:5000/team/sandbox", "registry.test:5000/team/sandbox"),
        ("registry.test:5000/team/sandbox:staging", "registry.test:5000/team/sandbox"),
    ],
)
def test_the_sandbox_image_is_held_in_its_own_repository(
    tmp_path, name: str, repository: str
) -> None:
    status, stderr, calls = _update(
        tmp_path,
        "prepare",
        f"  'image inspect --format {{{{.Id}}}} {name}') echo sha256:{SANDBOX} ;;\n",
        AGENT_SANDBOX_IMAGE=name,
    )

    assert status == 0, stderr
    assert f"tag sha256:{SANDBOX} {repository}:test-retained-serving-{'b' * 12}" in calls


def test_a_new_host_has_no_sandbox_image_to_hold(tmp_path) -> None:
    status, stderr, calls = _update(
        tmp_path,
        "prepare",
        "  'image inspect '*' test-sandbox:latest') echo 'No such image: x' >&2; exit 1 ;;\n",
    )

    assert status == 0, stderr
    assert not any(call.startswith("tag ") and "test-sandbox:" in call for call in calls)


@pytest.mark.parametrize(
    "answer",
    [
        "  'image inspect '*' test-sandbox:latest') echo 'i/o timeout' >&2; exit 1 ;;\n",
        f"  'tag sha256:{SANDBOX} '*) exit 1 ;;\n",
    ],
)
def test_a_sandbox_image_that_cannot_be_held_stops_the_update(tmp_path, answer: str) -> None:
    status, stderr, calls = _update(tmp_path, "up", answer)

    assert status != 0
    assert "refusing to build over it" in stderr
    assert not any(call.startswith(("build ", "stop ")) for call in calls)


def test_a_sandbox_image_that_a_chat_uses_stays(tmp_path) -> None:
    refuses = (
        "echo 'conflict: unable to delete x (must be forced) - container 1 is using its "
        "referenced image 2' >&2; exit 1"
    )
    status, stderr, _ = _update(
        tmp_path, "activate", f"  'image rm {KEPT_SANDBOX}') {refuses} ;;\n"
    )

    assert status == 0, stderr
    assert KEPT_SANDBOX not in stderr


def test_an_image_docker_has_lost_does_not_stop_the_update(tmp_path) -> None:
    status, stderr, calls = _update(tmp_path, "up", _INSPECT_FAILS.format("No such image: x"))

    assert status == 0, stderr
    assert "its sandbox network check will fail" in stderr
    assert not any(call.startswith(f"tag sha256:{IMAGE}") for call in calls)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (
            "  *' ps -q runner sandbox-manager') exit 1 ;;\n",
            "could not list the serving containers",
        ),
        ("  'container inspect '*) exit 1 ;;\n", "could not read the image of serving container"),
        (_INSPECT_FAILS.format("i/o timeout"), "could not look up sha256:"),
        (f"  'tag sha256:{IMAGE} '*) exit 1 ;;\n", "could not keep sha256:"),
    ],
)
def test_an_image_that_cannot_be_kept_stops_the_update_before_it_builds(
    tmp_path, answer: str, reason: str
) -> None:
    status, stderr, calls = _update(tmp_path, "up", answer)

    assert status != 0
    assert reason in stderr
    assert not any("--provenance=false" in call and "compose" in call for call in calls)
    assert not any(call.startswith("stop ") for call in calls)


def test_a_failed_readiness_check_leaves_the_old_images_held(tmp_path) -> None:
    status, stderr, calls = _update(
        tmp_path, "activate", "  *healthz*) exit 1 ;;\n", SHARED_READY_TIMEOUT="1"
    )

    assert status != 0
    assert "the deployment readiness check failed" in stderr
    assert any(" up -d " in call for call in calls)
    assert f"image rm {KEPT}" not in calls


def test_a_name_that_cannot_be_removed_does_not_fail_the_update(tmp_path) -> None:
    status, stderr, _ = _update(tmp_path, "activate", "  'image rm '*) exit 1 ;;\n")

    assert status == 0, stderr
    assert f"could not remove {KEPT}" in stderr


def test_an_artifact_update_builds_nothing_over_the_serving_images() -> None:
    script = SANDBOX_HOST.read_text()
    prepare = script[script.index("cmd_prepare() {") : script.index("# Resolve every process")]
    pulled, built = prepare[prepare.index("pulling host release images") :].split("else", 1)

    assert "keep_serving_images" not in pulled
    assert "keep_serving_images" in built
