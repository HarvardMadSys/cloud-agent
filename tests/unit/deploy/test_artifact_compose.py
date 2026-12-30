"""The release Compose file differs from its source only in `build` and `image`.

The one other key that may go is the `pull_policy: never` of a service that runs
the image another service of its role builds.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
import yaml
from deploy.release import artifact_compose as ac

from cloud_agent_host.action_receipts import ActionReceipts

if TYPE_CHECKING:
    from collections.abc import Callable

REPO_ROOT = Path(__file__).resolve().parents[3]
LOCAL_SOURCE = REPO_ROOT / "deploy/local/docker-compose.yml"
LOCAL_DEV_SCRIPT = REPO_ROOT / "deploy/local/dev.sh"
SOURCES = {
    "control-plane": REPO_ROOT / "deploy/control-plane/docker-compose.yml",
    "host": REPO_ROOT / "deploy/host/docker-compose.sandbox.yml",
}
STACKS = ("control-plane", "host")


def digest(seed: str) -> str:
    return "sha256:" + hashlib.sha256(seed.encode()).hexdigest()


def reference(role: str, variant: str | None = None) -> str:
    return f"ghcr.io/harvardmadsys/cloud-agent@{digest(f'{role}:{variant}')}"


def manifest() -> dict[str, Any]:
    return {
        "artifacts": [
            {"role": "control", "image": reference("control"), "platforms": ["linux/arm64"]},
            {
                "role": "web",
                "variant": "root",
                "base_path": "",
                "image": reference("web", "root"),
                "platforms": ["linux/arm64"],
            },
            {"role": "runner", "image": reference("runner"), "platforms": ["linux/amd64"]},
            {"role": "sandbox", "image": reference("sandbox"), "platforms": ["linux/amd64"]},
            {"role": "tunnel", "image": reference("tunnel"), "platforms": ["linux/amd64"]},
        ]
    }


def source(stack: str) -> dict[str, Any]:
    return yaml.safe_load(SOURCES[stack].read_text())


def rendered(stack: str) -> dict[str, Any]:
    images = ac.images_from_manifest(manifest())
    return ac.render(source(stack), stack, images)


def refusal(call: Callable[[], object]) -> str:
    """Why ``call`` is refused, or nothing."""
    try:
        call()
    except ac.ComposeError as refused:
        return str(refused)
    return ""


@pytest.mark.parametrize("stack", STACKS)
def test_nothing_but_the_build_and_the_image_changed(stack: str) -> None:
    """`build` is gone, each role's services run its manifest image, nothing else moved."""
    before = source(stack)
    after = rendered(stack)
    images = ac.images_from_manifest(manifest())

    still_building = [name for name, service in after["services"].items() if "build" in service]
    assert not still_building, (
        f"{still_building} still carry `build`, and a required build argument makes the whole "
        "file fail to interpolate on a host that has the images and no source"
    )
    for name, service in after["services"].items():
        assert service.get("image"), f"{name} has no image, so compose would try to build it"
    for role, names in ac.STACKS[stack].items():
        for name in names:
            assert after["services"][name]["image"] == images[role], f"{name} != {role}"

    release_services = {name for names in ac.STACKS[stack].values() for name in names}
    assert set(after["services"]) == set(before["services"])
    for name, service in before["services"].items():
        moved = {"build", "image"} | (
            {"pull_policy"} if _follows_a_builder(before, name) else set()
        )
        expected = {k: v for k, v in service.items() if k not in moved}
        actual = {k: v for k, v in after["services"][name].items() if k not in moved}
        assert actual == expected, f"{name} changed beyond its image"
        if name not in release_services:
            assert after["services"][name]["image"] == service["image"], (
                f"{name} is not a release artifact, so its image must be preserved"
            )

    assert set(after) == set(before), "a top-level section (volumes, networks) went missing"
    assert after.get("networks") == before.get("networks")
    assert after.get("volumes") == before.get("volumes")


def _follows_a_builder(document: dict[str, Any], name: str) -> bool:
    service = document["services"][name]
    return "build" not in service and any(
        "build" in other and other.get("image") == service.get("image")
        for other in document["services"].values()
    )


#: The services each stack runs from someone else's image.
THIRD_PARTY = {"control-plane": {"edge", "pgadmin", "postgres"}, "host": set()}


@pytest.mark.parametrize("stack", sorted(SOURCES))
def test_every_third_party_image_is_pinned_by_version_and_index_digest(stack: str) -> None:
    """A tag alone runs whatever it points to on the day."""
    services = source(stack)["services"]
    owned = {name for names in ac.STACKS[stack].values() for name in names}

    assert set(services) - owned == THIRD_PARTY[stack]
    assert ac.unpinned_third_party_images(source(stack), stack) == []
    for name in THIRD_PARTY[stack]:
        assert ac.is_pinned(services[name]["image"]), services[name]["image"]


PINNED_POSTGRES = "postgres:16.16-alpine@sha256:" + "0" * 64


def test_a_third_party_image_named_any_other_way_is_refused() -> None:
    named = {
        "a tag alone": "postgres:16-alpine",
        "a digest without its version": "postgres@sha256:" + "0" * 64,
        "a truncated digest": "postgres:16.16-alpine@sha256:" + "0" * 63,
        "a host-chosen image": f"${{AGENT_POSTGRES_IMAGE:-{PINNED_POSTGRES}}}",
        "no image at all": None,
    }
    document = source("control-plane")
    postgres = document["services"]["postgres"]
    images = ac.images_from_manifest(manifest())
    said = {}
    for name, image in named.items():
        postgres.pop("image", None)
        if image is not None:
            postgres["image"] = image
        said[name] = (
            refusal(lambda: ac.render(document, "control-plane", images)),
            refusal(lambda: ac.recipe_template(document, "control-plane")),
        )
    rule = r"version tag and the digest.*postgres runs"
    assert {
        name: refusals
        for name, refusals in said.items()
        if not re.search(rule, refusals[0]) or "postgres runs" not in refusals[1]
    } == {}


def test_a_third_party_service_on_the_host_is_held_to_the_same_rule() -> None:
    """The host stack has none today; the first one must arrive pinned."""
    document = source("host")
    images = ac.images_from_manifest(manifest())
    document["services"]["cache"] = {"image": "redis:7-alpine"}
    with pytest.raises(ac.ComposeError, match="cache runs 'redis:7-alpine'"):
        ac.render(document, "host", images)

    pinned = "registry.example:5000/library/redis:7.4.1-alpine@sha256:" + "a" * 64
    document["services"]["cache"]["image"] = pinned
    assert ac.render(document, "host", images)["services"]["cache"]["image"] == pinned


def test_the_local_stack_runs_the_third_party_images_the_deployment_pins() -> None:
    """Locally as deployed: the pinned image, never whatever a tag means today."""
    postgres = source("control-plane")["services"]["postgres"]["image"]
    assert ac.is_pinned(postgres)

    local = yaml.safe_load(LOCAL_SOURCE.read_text())["services"]
    assert local["local-bootstrap"]["image"] == postgres
    # An image reference, not the `@postgres:5432` of a database URL.
    named = re.findall(r"(?<![@\w.-])postgres:[^\s\\'\"]+", LOCAL_DEV_SCRIPT.read_text())
    assert named and set(named) == {postgres}


CONTROL_FOLLOWERS = ("migrate", "control-plane", "mcp-relay", "github-relay")


def test_the_control_image_is_pulled_once_for_every_service_that_runs_it() -> None:
    """The source builds it in `keys` alone; the release pulls it for all five.

    A `pull_policy: never` left in would stop `compose pull` fetching it.
    """
    before = source("control-plane")["services"]
    assert [name for name in ac.STACKS["control-plane"]["control"] if "build" in before[name]] == [
        "keys"
    ]
    for name in CONTROL_FOLLOWERS:
        assert before[name]["image"] == before["keys"]["image"], name
        assert before[name]["pull_policy"] == "never", name

    for document in (
        rendered("control-plane"),
        ac.recipe_template(source("control-plane"), "control-plane"),
    ):
        services = document["services"]
        for name in ("keys", *CONTROL_FOLLOWERS):
            assert services[name]["image"] == services["keys"]["image"], name
            assert "pull_policy" not in services[name], name
            assert "build" not in services[name], name

    # The packaged recipe is rendered again at deploy time, its followers now
    # carrying the placeholder like their builder.
    template = ac.recipe_template(source("control-plane"), "control-plane")
    images = ac.images_from_manifest(manifest())
    deployed = ac.render(template, "control-plane", images)["services"]
    assert {deployed[name]["image"] for name in ("keys", *CONTROL_FOLLOWERS)} == {images["control"]}


def test_a_follower_must_run_exactly_its_roles_built_image() -> None:
    drifts = {
        "a follower names an image nobody here builds": lambda services: services[
            "mcp-relay"
        ].update(image="cloudagent-mcp-relay:latest"),
        "a follower that may pull a name only the builder makes": lambda services: services[
            "mcp-relay"
        ].pop("pull_policy"),
        "a follower of another role's build": lambda services: services["mcp-relay"].update(
            image=services["web"]["image"]
        ),
        "a builder that names no image": lambda services: services["keys"].pop("image"),
    }
    images = ac.images_from_manifest(manifest())
    accepted = []
    for name, mutate in drifts.items():
        document = source("control-plane")
        document["services"]["web"]["image"] = "cloudagent-web:local"
        mutate(document["services"])
        said = refusal(lambda document=document: ac.render(document, "control-plane", images))
        if "drifted apart" not in said:
            accepted.append((name, said))
    assert accepted == []


def test_kata_epoch_mount_is_host_wide_read_only_and_tracks_atomic_replacements():
    document = source("host")
    mounts = document["services"]["runner"]["volumes"]
    matches = [
        item
        for item in mounts
        if isinstance(item, dict) and item.get("target") == "/run/agent-kata-runtime"
    ]
    assert matches == [
        {
            "type": "bind",
            "source": "/var/lib/freeinference/kata-runtime",
            "target": "/run/agent-kata-runtime",
            "read_only": True,
            "bind": {"create_host_path": True},
        }
    ]


def test_supported_services_receive_the_opt_in_profiling_descriptor() -> None:
    """Values in a Compose .env are inert unless each producer passes them.

    The runner measures nothing: it only passes the Admin's choice on to its sandbox manager.
    """
    names = {
        "AGENT_OPERATION_PROFILING_RUN",
        "AGENT_OPERATION_PROFILING_SINK",
        "AGENT_OPERATION_PROFILING_MODE",
    }
    control = source("control-plane")["services"]["control-plane"]["environment"]
    host = source("host")["services"]

    assert names <= set(control)
    assert names <= set(host["sandbox-manager"]["environment"])
    assert names & set(host["runner"]["environment"]) == {"AGENT_OPERATION_PROFILING_MODE"}


def test_host_stacks_share_receipts_without_the_credential_root():
    cases = (
        (
            rendered("host")["services"],
            "${AGENT_HOST_STATE_ROOT:-/var/lib/hybridinference/agent-host}/upload-receipts",
            "/var/lib/hybridinference/upload-receipts",
            "${AGENT_HOST_STATE_ROOT:-/var/lib/hybridinference/agent-host}:"
            "${AGENT_HOST_STATE_ROOT:-/var/lib/hybridinference/agent-host}",
        ),
        (
            yaml.safe_load(LOCAL_SOURCE.read_text())["services"],
            "local-upload-receipts",
            "/var/lib/freeinference/upload-receipts",
            "local-host-state:/var/lib/freeinference/agent-host",
        ),
    )
    for services, source_path, target_path, credential_mount in cases:
        receipt_mount = f"{source_path}:{target_path}"
        for name in ("runner", "sandbox-manager"):
            assert services[name]["environment"]["AGENT_UPLOAD_RECEIPT_DIR"] == target_path
            assert receipt_mount in services[name]["volumes"]
        assert {
            name
            for name, service in services.items()
            if receipt_mount in service.get("volumes", [])
        } == {"runner", "sandbox-manager"}
        assert credential_mount not in services["sandbox-manager"]["volumes"]


def test_action_receipts_outlive_the_sandbox_managers_container(monkeypatch):
    """An update replaces that container, and every file no mount keeps is lost with it."""
    monkeypatch.delenv("AGENT_HOST_CREDENTIAL_FILE", raising=False)
    manager = rendered("host")["services"]["sandbox-manager"]
    # No setting names the directory, so the mount must be where the code looks.
    assert "AGENT_HOST_CREDENTIAL_FILE" not in manager["environment"]
    # In the short form Docker creates it on a server that has none yet.
    assert (
        "${AGENT_HOST_STATE_ROOT:-/var/lib/hybridinference/agent-host}/environment-actions:"
        f"{ActionReceipts().root}"
    ) in manager["volumes"]


def test_a_manifest_that_cannot_describe_a_deployment_is_refused() -> None:
    """A role the stack runs is not optional, and a tag is not a digest."""
    control, *others = manifest()["artifacts"]
    tag = "ghcr.io/harvardmadsys/cloud-agent:latest"
    manifests = {
        "a role this stack needs is missing": others,
        "a tag instead of a digest": [{**control, "image": tag}, *others],
        "a role appears twice": [control, *others, control],
    }
    accepted = [
        name
        for name, artifacts in manifests.items()
        if not refusal(
            lambda artifacts=artifacts: ac.render(
                source("control-plane"),
                "control-plane",
                ac.images_from_manifest({"artifacts": artifacts}),
            )
        )
    ]
    assert accepted == []


def test_the_cli_writes_a_file_with_no_build_left(tmp_path: Path) -> None:
    manifest_path = tmp_path / "release.json"
    manifest_path.write_text(json.dumps(manifest()))
    output = tmp_path / "compose.yml"
    code = ac.main(
        [
            "--manifest",
            str(manifest_path),
            "--compose",
            str(SOURCES["control-plane"]),
            "--stack",
            "control-plane",
            "--output",
            str(output),
        ]
    )
    assert code == 0
    written = yaml.safe_load(output.read_text())
    assert "build" not in yaml.safe_dump(written)
    assert written["services"]["web"]["image"] == reference("web", "root")


def test_the_cli_writes_nothing_when_it_refuses(tmp_path: Path) -> None:
    broken = manifest()
    broken["artifacts"] = [a for a in broken["artifacts"] if a["role"] != "tunnel"]
    manifest_path = tmp_path / "release.json"
    manifest_path.write_text(json.dumps(broken))
    output = tmp_path / "compose.yml"
    assert (
        ac.main(
            [
                "--manifest",
                str(manifest_path),
                "--compose",
                str(SOURCES["host"]),
                "--stack",
                "host",
                "--output",
                str(output),
            ]
        )
        == 1
    )
    assert not output.exists()
