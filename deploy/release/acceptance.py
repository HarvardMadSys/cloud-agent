#!/usr/bin/env python3
"""Deploy a candidate release the way a distribution will, before it is published.

Runs the real `deploy/control-plane/deploy.sh` out of the extracted recipe, in
artifact mode, against a real Docker daemon that pulls the release's own digests.
Then it asks each running container what it is and compares that with the
manifest (`accept_artifacts.py`).

**The host fence is expected to refuse.** It waits for an execution host running
this commit, and CI has none. Reaching it means that the images pulled, Alembic
migrated a real database and both listeners answered `/healthz`. The services
are then started from the same generated Compose file for the comparison.

    python deploy/release/acceptance.py \\
        --manifest release.json --recipe recipe.tar.gz --variant root \\
        --workdir /tmp/acceptance --project acceptance-1234
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

if __package__:
    from . import accept_artifacts as aa, artifact_catalog, smoke
else:  # direct execution from the release directory
    import accept_artifacts as aa
    import artifact_catalog
    import smoke

if TYPE_CHECKING:  # pragma: no cover - annotations only, and they are strings
    from collections.abc import Mapping, Sequence

#: Short: there is no host, so the refusal is the expected outcome.
FENCE_TIMEOUT_S = 20

#: How long a listener is given to answer `/healthz` after its container starts.
HEALTH_TIMEOUT_S = 180

#: The throwaway database's password; see `synthetic_environment`.
ACCEPTANCE_PASSWORD = "acceptance-only-not-a-secret"

#: Each variant's mount path and browser API path.
VARIANTS: dict[str, tuple[str, str]] = artifact_catalog.site_variants()

#: What the deploy script prints on its way to the fence, in order.
STAGES: tuple[tuple[str, str], ...] = (
    ("pulling release images", "the release's digests were pulled, not built"),
    ("migrating deployment database", "Alembic ran from the control image"),
    ("control plane: ok", "the control plane answered /healthz"),
    ("MCP relay: ok", "the MCP relay answered /healthz"),
    ("waiting for target", "the deployment reached the host readiness fence"),
)

#: Tells the expected stop from a deploy that failed for another reason.
FENCE_REFUSAL = "[deploy-readiness] ERROR: timed out"


class AcceptanceFailure(Exception):
    """The release did not deploy, or what came up is not what it named."""


class HostPortConflict(AcceptanceFailure):
    """Docker could not publish a host port claimed after it was selected."""


#: Every port this process has handed out: the kernel may offer one again as
#: soon as its probe socket closes.
_HANDED_OUT_PORTS: set[int] = set()

#: Bounded, so an exhausted ephemeral range fails instead of spinning.
_FREE_PORT_ATTEMPTS = 100

#: Another process can claim a selected port before Docker publishes it. Retry
#: only that failure, with a fresh stack and ports.
_PORT_CONFLICT_ATTEMPTS = 3


def free_port() -> int:
    """A port nothing is listening on, and one this process has not used."""
    for _ in range(_FREE_PORT_ATTEMPTS):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = int(probe.getsockname()[1])
        if port not in _HANDED_OUT_PORTS:
            _HANDED_OUT_PORTS.add(port)
            return port
    raise AcceptanceFailure(
        f"no port outside the {len(_HANDED_OUT_PORTS)} this process already selected "
        f"was free in {_FREE_PORT_ATTEMPTS} attempts"
    )


def check_host_port_conflict(result: subprocess.CompletedProcess[str]) -> None:
    """Recognize Docker's host binding errors without retrying application failures."""
    if result.returncode == 0:
        return
    log = result.stdout + result.stderr
    for line in log.splitlines():
        message = line.lower()
        binding = any(
            marker in message
            for marker in (
                "bind for ",
                "failed to bind host port",
                "error starting userland proxy:",
            )
        )
        occupied = "port is already allocated" in message or "address already in use" in message
        if binding and occupied:
            raise HostPortConflict(line.strip())


def required_variables(compose: Path) -> set[str]:
    """Every variable the recipe's Compose file refuses to start without.

    The image and commit variables are left out: they are the release's to
    supply.
    """
    names = set(re.findall(r"\$\{([A-Z_]+)[:?]\?", compose.read_text()))
    return {
        name for name in names if not name.endswith("_IMAGE") and name != "AGENT_DEPLOYMENT_SHA"
    }


#: Keys acceptance leaves to the stack: `keys` generates them on its new volume.
GENERATED_KEYS = ("AGENT_LOCAL_SESSION_SECRET", "AGENT_SETTINGS_ENCRYPTION_KEY")
#: Where each control-plane container mounts the `agent-keys` volume.
KEYS_DIR = "/run/cloud-agent/keys"


def synthetic_environment(compose: Path, variant: str, project: str) -> dict[str, str]:
    """A deployment's `.env`: real where the stack reads it, placeholder elsewhere.

    The secrets have the right shape and authenticate nothing, and the addresses
    are `.invalid`, so an artifact that needs the internet to start fails here.
    """
    if variant not in VARIANTS:
        raise AcceptanceFailure(
            f"unknown variant {variant!r}; the release builds {sorted(VARIANTS)}"
        )
    # Fixed, so a failure can be reproduced: the database is reachable only from
    # this stack's network and is removed with it.
    password = ACCEPTANCE_PASSWORD

    environment = dict(smoke._control_environment(""))
    # The release supplies it; a deployment may not.
    environment.pop("AGENT_DEPLOYMENT_SHA", None)
    environment.update(
        {
            "COMPOSE_PROJECT": project,
            "AGENT_POSTGRES_USER": "cloudagent",
            "AGENT_POSTGRES_PASSWORD": password,
            "AGENT_POSTGRES_DB": "cloudagent",
            # Bare `postgresql://`: Alembic rewrites it for its synchronous
            # engine.
            "AGENT_DATABASE_URL": f"postgresql://cloudagent:{password}@postgres:5432/cloudagent",
            "AGENT_WEB_VARIANT": variant,
            # The stack's network is named, not project-scoped, so two stacks on
            # one machine would share a bridge with two containers aliased
            # `postgres`, and Docker's DNS would alternate between them.
            "AGENT_NETWORK_NAME": f"{project}-control",
            "AGENT_CONTROL_PLANE_PORT": str(free_port()),
            "AGENT_MCP_RELAY_PORT": str(free_port()),
            "AGENT_WEB_PORT": str(free_port()),
        }
    )
    # Generated by the stack's `keys` service, as on any new installation.
    for generated in GENERATED_KEYS:
        environment.pop(generated, None)
    for name in sorted(required_variables(compose) - set(environment)):
        environment[name] = f"acceptance-{name.lower().replace('_', '-')}"
    return environment


def write_env(root: Path, environment: Mapping[str, str]) -> Path:
    """The deployment's own `.env`, the file a deploy host is told to configure."""
    path = root / ".env"
    path.write_text("".join(f"{key}={value}\n" for key, value in sorted(environment.items())))
    return path


def extract_recipe(archive: Path, into: Path) -> Path:
    """Unpack the release's recipe, and refuse a root that carries the source."""
    into.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive, "r:gz") as tar:
        tar.extractall(into, filter="data")
    root = into / "recipe"
    if not root.is_dir():
        raise AcceptanceFailure(f"{archive} does not unpack to a `recipe/` root")
    aa.source_free(root)
    if list(root.rglob("Dockerfile*")):
        raise AcceptanceFailure(
            "the recipe ships a Dockerfile, so a host could build its own image"
        )
    return root


def run_deploy(
    recipe: Path, root: Path, manifest: Path, *, fence_timeout: int
) -> subprocess.CompletedProcess[str]:
    """The real deploy script, in artifact mode, with no source anywhere near it.

    The manifest path is absolute because `deploy.sh` first changes to the
    deployment root.
    """
    environment = {
        **os.environ,
        "AGENT_DEPLOY_MODE": "artifacts",
        "AGENT_RELEASE_MANIFEST": str(manifest.resolve()),
        # The interpreter that already has the recipe's requirements.
        "AGENT_DEPLOY_PYTHON": sys.executable,
        "DEPLOY_ROOT": str(root),
        "HEALTH_TIMEOUT": str(HEALTH_TIMEOUT_S),
        "SHARED_READY_TIMEOUT": str(fence_timeout),
    }
    for name in ("DEPLOY_SHA", "SOURCE_REPO", "COMPOSE_PROJECT", "ALLOW_DIRTY"):
        environment.pop(name, None)
    result = subprocess.run(
        ["bash", str(recipe / "deploy/control-plane/deploy.sh")],
        env=environment,
        text=True,
        capture_output=True,
        timeout=fence_timeout + HEALTH_TIMEOUT_S * 3,
    )
    check_host_port_conflict(result)
    return result


def check_stages(result: subprocess.CompletedProcess[str]) -> list[str]:
    """The deploy reached the fence, and stopped there rather than earlier."""
    log = result.stdout + result.stderr
    evidence: list[str] = []
    position = -1
    for marker, means in STAGES:
        found = log.find(marker, position + 1)
        if found < 0:
            raise AcceptanceFailure(
                f"the deployment never got as far as {marker!r} ({means}). Exit "
                f"{result.returncode}.\n{log}"
            )
        position, _ = found, evidence.append(means)

    if result.returncode == 0:
        raise AcceptanceFailure(
            "the deployment succeeded, which means the readiness fence passed without an "
            "execution host. That fence is the only thing standing between a control plane "
            "and a pool that has not been replaced with it."
        )
    if FENCE_REFUSAL not in log:
        raise AcceptanceFailure(
            f"the deployment failed after the fence was reached but not *at* it: {FENCE_REFUSAL!r} "
            f"is absent. Exit {result.returncode}.\n{log}"
        )
    evidence.append("the host fence refused, as it must with no execution host")
    return evidence


def docker(*arguments: str, check: bool = True, env: Mapping[str, str] | None = None) -> str:
    result = subprocess.run(
        ["docker", *arguments],
        text=True,
        capture_output=True,
        timeout=120,
        env={**os.environ, **(env or {})} if env else None,
    )
    if check and result.returncode != 0:
        check_host_port_conflict(result)
        raise AcceptanceFailure(f"`docker {' '.join(arguments)}` failed: {result.stderr.strip()}")
    return result.stdout.strip()


def compose(
    project: str,
    file: Path,
    root: Path,
    *arguments: str,
    check: bool = True,
    env: Mapping[str, str] | None = None,
) -> str:
    """Compose against the generated file, with the release's own values supplied.

    `env` carries `AGENT_DEPLOYMENT_SHA`, which a deployment's `.env` may not
    set and Compose needs to interpolate the file.
    """
    return docker(
        "compose",
        "-p",
        project,
        "--env-file",
        str(root / ".env"),
        "-f",
        str(file),
        *arguments,
        check=check,
        env=env,
    )


def generated_compose(root: Path) -> Path:
    """The Compose file the deploy rendered from the manifest, under the deployment root."""
    candidates = sorted((root / "deploy/control-plane").glob(".release-*.yml"))
    if len(candidates) != 1:
        raise AcceptanceFailure(
            f"expected one generated Compose file under {root}, found {candidates}"
        )
    return candidates[0]


def observed_services(project: str, services: Sequence[str]) -> dict[str, dict[str, Any]]:
    """What each named service is actually running, as the registry identifies it."""
    observed: dict[str, dict[str, Any]] = {}
    for service in services:
        containers = [
            line
            for line in docker(
                "ps",
                "-q",
                "--filter",
                f"label=com.docker.compose.project={project}",
                "--filter",
                f"label=com.docker.compose.service={service}",
            ).splitlines()
            if line.strip()
        ]
        if not containers:
            continue
        image_id = docker("inspect", containers[0], "--format", "{{.Image}}")
        document = json.loads(docker("image", "inspect", image_id, "--format", "{{json .}}"))
        observed[service] = {
            "repo_digests": document.get("RepoDigests") or [],
            "labels": (document.get("Config") or {}).get("Labels") or {},
        }
    return observed


def database_credentials(project: str) -> list[str]:
    """Whether the stack's two halves agree about the database password.

    Alembic and the service read one setting through two parsers, and Postgres
    reads a file in the `agent-keys` volume. Reports length and hash, never the
    values: this log is public.
    """
    findings: list[str] = []
    for service, variable in (
        ("postgres", "POSTGRES_PASSWORD_FILE"),
        ("control-plane", "AGENT_DATABASE_URL"),
    ):
        containers = [
            line
            for line in docker(
                "ps",
                "-aq",
                "--filter",
                f"label=com.docker.compose.project={project}",
                "--filter",
                f"label=com.docker.compose.service={service}",
                check=False,
            ).splitlines()
            if line.strip()
        ]
        if not containers:
            findings.append(f"{service}: no container to inspect")
            continue
        document = json.loads(
            docker("inspect", containers[0], "--format", "{{json .Config.Env}}", check=False)
            or "[]"
        )
        values = [entry.split("=", 1)[1] for entry in document if entry.startswith(variable + "=")]
        if not values:
            findings.append(f"{service}: {variable} is not set on the container")
            continue
        value = values[0]
        if variable.endswith("_FILE") or not value:
            path = value if variable.endswith("_FILE") else f"{KEYS_DIR}/{variable}"
            value = docker("exec", containers[0], "cat", path, check=False)
            if not value:
                findings.append(f"{service}: {path} could not be read from the container")
                continue
        secret = (
            value.partition("://")[2].partition("@")[0].partition(":")[2]
            if variable.endswith("URL")
            else value
        )
        findings.append(
            f"{service}: {variable} carries a password of {len(secret)} characters, "
            f"sha256 {hashlib.sha256(secret.encode()).hexdigest()[:12]}"
        )
    return findings


def teardown(project: str) -> None:
    """Remove this run's containers and its database volume, whatever happened.

    By label rather than through Compose, whose generated file may not exist.
    """
    containers = docker(
        "ps", "-aq", "--filter", f"label=com.docker.compose.project={project}", check=False
    ).split()
    if containers:
        docker("rm", "-fv", *containers, check=False)
    for volume in docker("volume", "ls", "-q", "--filter", f"name={project}", check=False).split():
        docker("volume", "rm", "-f", volume, check=False)
    # By name too: the stack's network has no project prefix.
    for selector in (f"label=com.docker.compose.project={project}", f"name={project}-control"):
        for network in docker("network", "ls", "-q", "--filter", selector, check=False).split():
            docker("network", "rm", network, check=False)


def accept(
    manifest_path: Path, recipe: Path, variant: str, workdir: Path, project: str
) -> list[str]:
    """Deploy the release and answer whether what came up is what it named."""
    attempt = 0
    while True:
        attempt += 1
        try:
            return _accept_once(manifest_path, recipe, variant, workdir, project)
        except HostPortConflict as error:
            if attempt >= _PORT_CONFLICT_ATTEMPTS:
                raise HostPortConflict(
                    f"host port allocation failed after {attempt} attempts: {error}"
                ) from error
            print(
                f"acceptance: host port conflict on attempt {attempt}; "
                f"removing {project} and retrying with new ports: {error}",
                file=sys.stderr,
                flush=True,
            )
            teardown(project)
            if docker(
                "ps", "-aq", "--filter", f"label=com.docker.compose.project={project}"
            ).strip():
                raise AcceptanceFailure(
                    f"cannot retry port allocation: containers for {project} remain after cleanup"
                ) from error


def _accept_once(
    manifest_path: Path, recipe: Path, variant: str, workdir: Path, project: str
) -> list[str]:
    """Run one acceptance attempt, including a newly selected set of host ports."""
    manifest = json.loads(manifest_path.read_text())
    recipe_root = extract_recipe(recipe, workdir / "recipe")
    evidence = [f"the recipe unpacks to a root with no source, no Dockerfile ({recipe_root.name})"]

    root = workdir / "deployment"
    root.mkdir(parents=True, exist_ok=True)
    environment = synthetic_environment(
        recipe_root / "deploy/control-plane/docker-compose.yml", variant, project
    )
    write_env(root, environment)

    result = run_deploy(recipe_root, root, manifest_path, fence_timeout=FENCE_TIMEOUT_S)
    try:
        evidence += check_stages(result)
    except AcceptanceFailure as failure:
        # Two DSN parsers read one setting, so show which password each half
        # got.
        detail = "; ".join(database_credentials(project))
        raise AcceptanceFailure(
            f"{failure}\n\ndatabase credentials as the containers got them: {detail}"
        ) from failure
    if (root / ".deployed-sha").exists():
        raise AcceptanceFailure(
            "the deployment recorded itself as deployed even though the fence refused; "
            "`.deployed-sha` is what an operator reads to answer what is running here"
        )
    evidence.append("nothing was recorded as deployed, because nothing finished deploying")

    # The fence leaves nothing running: `web` starts after it, and `deploy.sh`'s
    # EXIT trap stops the listeners it had bootstrapped. So start them here from
    # the same generated file, with no build and no implicit pull.
    file = generated_compose(root)
    release_values = {"AGENT_DEPLOYMENT_SHA": str(manifest["source_commit"])}
    services = sorted(aa.SERVICES)
    compose(
        project,
        file,
        root,
        "up",
        "-d",
        "--no-build",
        "--pull",
        "never",
        *services,
        env=release_values,
    )
    evidence.append(
        f"{', '.join(services)} run from {file.name} with no build and no implicit pull"
    )

    expected = aa.expected_services(manifest, variant)
    evidence += aa.check_running(expected, observed_services(project, list(expected)))
    return evidence


def refuses_a_host_chosen_image(
    manifest_path: Path, recipe: Path, variant: str, workdir: Path, project: str
) -> list[str]:
    """A deployment that names its own image is refused before anything is pulled.

    Otherwise the readiness fence would compare two values the deployment set.
    """
    manifest = json.loads(manifest_path.read_text())
    other = next(a["image"] for a in manifest["artifacts"] if a["role"] == "tunnel")

    root = workdir / "refusal"
    root.mkdir(parents=True, exist_ok=True)
    recipe_root = workdir / "recipe/recipe"
    environment = synthetic_environment(
        recipe_root / "deploy/control-plane/docker-compose.yml", variant, f"{project}-refusal"
    )
    environment["AGENT_CONTROL_IMAGE"] = other
    write_env(root, environment)

    result = run_deploy(recipe_root, root, manifest_path, fence_timeout=FENCE_TIMEOUT_S)
    log = result.stdout + result.stderr
    if result.returncode == 0:
        raise AcceptanceFailure("a deployment naming its own control image was accepted")
    if "A host does not get to choose what runs on it" not in log:
        raise AcceptanceFailure(f"refused, but not for naming its own image:\n{log[-2000:]}")
    if "pulling release images" in log:
        raise AcceptanceFailure("the conflict was found only after images had been pulled")
    return ["a deployment naming its own control image is refused before anything is pulled"]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--recipe", type=Path, required=True)
    parser.add_argument("--variant", default="root", choices=sorted(VARIANTS))
    parser.add_argument("--workdir", type=Path, required=True)
    parser.add_argument("--project", required=True, help="Compose project, unique to this run.")
    parser.add_argument("--keep", action="store_true", help="Leave the stack up for inspection.")
    arguments = parser.parse_args(argv)
    # Resolved here, because the deploy script runs from the deployment root.
    arguments.manifest = arguments.manifest.resolve()
    arguments.recipe = arguments.recipe.resolve()
    arguments.workdir = arguments.workdir.resolve()

    print(f"acceptance: deploying the control-plane stack, {arguments.variant} variant")
    try:
        evidence = accept(
            arguments.manifest,
            arguments.recipe,
            arguments.variant,
            arguments.workdir,
            arguments.project,
        )
        evidence += refuses_a_host_chosen_image(
            arguments.manifest,
            arguments.recipe,
            arguments.variant,
            arguments.workdir,
            arguments.project,
        )
    except (AcceptanceFailure, aa.AcceptanceError, subprocess.TimeoutExpired) as error:
        print(f"::error title=Release does not deploy::{error}", file=sys.stderr)
        return 1
    finally:
        if not arguments.keep:
            teardown(arguments.project)
            teardown(f"{arguments.project}-refusal")
            shutil.rmtree(arguments.workdir / "recipe", ignore_errors=True)

    for line in evidence:
        print(f"  proved: {line}")
    print("acceptance: the release deploys, and runs what it named")
    return 0


if __name__ == "__main__":  # pragma: no cover - the CLI is the entry point
    raise SystemExit(main())
