#!/usr/bin/env python3
"""Start an artifact the way its deployment does, and assert what only starting shows.

A build proves only that the Dockerfile parses: an egress proxy that built fine
once exited on every start, 2814 times on staging. CI runs this over the images
of a pull request, and the publication workflow over the images it is about to
push. `ROLES` says what starting proves for each artifact and what it does not.

    uv run --with-editable . python deploy/release/smoke.py \\
        --role web --variant root --image cloud-agent-web:ci-123-1 --suffix 123-1
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

if __package__:
    from . import artifact_catalog
else:  # direct execution from the release directory
    import artifact_catalog

if TYPE_CHECKING:  # pragma: no cover - annotations only, and they are strings
    from collections.abc import Callable, Sequence

REPO_ROOT = Path(__file__).resolve().parents[2]

#: Its `postgres` service names the database image the control check migrates.
CONTROL_PLANE_COMPOSE = REPO_ROOT / "deploy/control-plane/docker-compose.yml"

SMOKE_RUN_LABEL = "io.hybridinference.smoke.run"

#: The runtime label namespace the sandbox image writes and the host reads.
RUNTIME_LABEL_PREFIX = "org.freeinference.runtime."
RUNTIME_LABEL_SUFFIX = ".version"

#: Every runtime in the sandbox image, and the binary that reports its version.
RUNTIME_COMMANDS: dict[str, str] = {
    "claude-code": "claude",
    "codex": "codex",
    "pi": "pi",
    "opencode": "opencode",
    "kilo": "kilo",
    "grok": "grok",
}

STARTUP_TIMEOUT_S = 90
POLL_INTERVAL_S = 1.0


class SmokeFailure(Exception):
    """The artifact did not do what starting it has to prove."""


@dataclass(frozen=True)
class Role:
    """One artifact's start check, and the limits of what it proves."""

    name: str
    arch: str
    proves: str
    does_not_prove: str
    variants: tuple[str, ...] = ()


@dataclass(frozen=True)
class SmokeCase:
    """An artifact identity bound to the behavior that must really start it."""

    role: str
    variant: str | None
    start: Callable[..., list[str]]


def _role_platform(role: str) -> str:
    platforms = {entry.platform for entry in artifact_catalog.artifacts() if entry.role == role}
    if len(platforms) != 1:
        raise artifact_catalog.CatalogError(
            f"smoke role {role!r} needs exactly one native platform; found {sorted(platforms)}"
        )
    return next(iter(platforms))


def _role_variants(role: str) -> tuple[str, ...]:
    return tuple(
        entry.variant or "" for entry in artifact_catalog.artifacts() if entry.role == role
    )


ROLES: dict[str, Role] = {
    "control": Role(
        name="control",
        arch=_role_platform("control"),
        proves="it migrates a real database and answers /healthz",
        does_not_prove="that an account can sign in; that needs the web app and a browser",
    ),
    "web": Role(
        name="web",
        arch=_role_platform("web"),
        proves="it serves its sign-in page with the identity read at runtime",
        does_not_prove="sign-in end to end; that needs the control plane",
        variants=_role_variants("web"),
    ),
    "runner": Role(
        name="runner",
        arch=_role_platform("runner"),
        proves="its modules import and the Docker CLI it shells out to is present",
        does_not_prove="that it can claim work; that needs a host, a socket and a credential",
    ),
    "sandbox": Role(
        name="sandbox",
        arch=_role_platform("sandbox"),
        proves="every Agent CLI reports the version its own image label claims",
        does_not_prove="isolation; that needs Kata and a real job",
    ),
    "tunnel": Role(
        name="tunnel",
        arch=_role_platform("tunnel"),
        proves="the entrypoint runs and refuses an unreachable peer loudly",
        does_not_prove="a working hop; that needs the far end",
    ),
}


def run(
    *args: str,
    check: bool = True,
    timeout: int = 300,
    stdin: str | None = None,
) -> str:
    """Run a command, capture it, and turn a non-zero exit into a failure."""
    result = subprocess.run(
        args,
        capture_output=True,
        text=True,
        timeout=timeout,
        input=stdin,
    )
    if check and result.returncode != 0:
        raise SmokeFailure(
            f"`{' '.join(args)}` exited {result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result.stdout


def docker(*args: str, **kwargs: object) -> str:
    return run("docker", *args, **kwargs)  # type: ignore[arg-type]


@dataclass
class Container:
    """A container this run owns, removed whatever happens.

    Labelled with its run, because a shared runner hosts two jobs at once and
    cleanup by name prefix once removed another job's container.
    """

    name: str
    run: str
    published: dict[int, int] = field(default_factory=dict)

    @classmethod
    def for_run(cls, kind: str, run: str) -> Container:
        return cls(name=f"smoke-{kind}-{run}", run=run)

    def start(
        self,
        image: str,
        *,
        env: dict[str, str] | None = None,
        publish: Sequence[int] = (),
        network: str | None = None,
        volumes: dict[Path, str] | None = None,
        entrypoint: str | None = None,
        command: Sequence[str] = (),
    ) -> None:
        args = [
            "run",
            "-d",
            "--name",
            self.name,
            "--label",
            f"{SMOKE_RUN_LABEL}={self.run}",
        ]
        for key, value in (env or {}).items():
            args += ["-e", f"{key}={value}"]
        for port in publish:
            args += ["-p", f"127.0.0.1::{port}"]
        if network:
            args += ["--network", network]
        for host_path, container_path in (volumes or {}).items():
            args += ["-v", f"{host_path}:{container_path}:ro"]
        if entrypoint:
            args += ["--entrypoint", entrypoint]
        args.append(image)
        args += list(command)
        docker(*args)
        for port in publish:
            mapping = docker("port", self.name, f"{port}/tcp").strip()
            # `0.0.0.0:49153` or `127.0.0.1:49153`, one per line.
            self.published[port] = int(mapping.rsplit(":", 1)[1])

    def url(self, port: int, path: str = "/") -> str:
        return f"http://127.0.0.1:{self.published[port]}{path}"

    def state(self) -> str:
        return docker("inspect", self.name, "--format", "{{.State.Status}}").strip()

    def exit_code(self) -> int:
        value = docker("inspect", self.name, "--format", "{{.State.ExitCode}}").strip()
        return int(value)

    def logs(self) -> str:
        """Everything the container wrote, in order, stderr included.

        Postgres announces that it is ready on stderr.
        """
        result = subprocess.run(
            ["docker", "logs", self.name],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=120,
        )
        return result.stdout

    def wait(self, timeout: int = STARTUP_TIMEOUT_S) -> None:
        """Block until the container exits, and fail if it does not in time."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.state() in {"exited", "dead"}:
                return
            time.sleep(POLL_INTERVAL_S)
        raise SmokeFailure(
            f"{self.name} neither ran nor exited within {timeout}s; "
            f"state={self.state()}\n{self.logs()}"
        )

    def stop(self) -> None:
        # `-v`: postgres declares its data directory a volume.
        run("docker", "rm", "-fv", self.name, check=False)


@dataclass
class Network:
    """A network this check creates, and removes after its containers are gone.

    Not a context manager: a `return` inside one would remove the network first,
    which fails and leaves it on the runner.
    """

    name: str

    def create(self) -> None:
        docker("network", "create", self.name)

    def remove(self) -> None:
        run("docker", "network", "rm", self.name, check=False)


def http_status(url: str) -> tuple[int | None, str]:
    """The status and body, or (None, reason) while nothing is listening yet."""
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")
    except OSError as error:
        return None, str(error)


def wait_for_http(
    url: str, timeout: int = STARTUP_TIMEOUT_S, container: Container | None = None
) -> tuple[int, str]:
    """Poll until something answers, then say why nothing did.

    A failure carries the container's state and log.
    """
    deadline = time.monotonic() + timeout
    last = "no attempt made"
    while time.monotonic() < deadline:
        status, body = http_status(url)
        if status is not None:
            return status, body
        last = body
        time.sleep(POLL_INTERVAL_S)

    detail = ""
    if container is not None:
        detail = f"\nstate={container.state()}\n{container.logs()[-4000:]}"
    raise SmokeFailure(f"{url} did not answer within {timeout}s: {last}{detail}")


def image_labels(image: str) -> dict[str, str]:
    labels = docker("inspect", image, "--format", "{{json .Config.Labels}}")
    return json.loads(labels) if labels.strip() not in {"", "null"} else {}


# ---------------------------------------------------------------- the artifacts


def _drop_image(image: str) -> None:
    """Remove this cell's image tag.

    Without `-f`, which would untag an image another run is starting from.
    """
    run("docker", "image", "rm", image, check=False)


def verify_web(image: str, *, variant: str, suffix: str, keep: bool) -> list[str]:
    """The sign-in page, with the identity the container was given at runtime."""
    container = Container.for_run(f"web-{variant}", suffix)
    try:
        container.start(
            image,
            env={
                "AGENT_WEB_APP_NAME": "Smoke Test Agent",
                "AGENT_WEB_ORG_NAME": "",
                "AGENT_WEB_ORG_URL": "",
                "AGENT_WEB_STATUS_URL": "",
            },
            publish=(3000,),
        )
        status, body = wait_for_http(container.url(3000, "/login"), container=container)
        if status != 200:
            raise SmokeFailure(f"/login answered {status}\n{container.logs()}")
        if "Smoke Test Agent" not in body:
            raise SmokeFailure(
                "the page does not carry the name the container was given; the identity is "
                f"still resolved at build time\n{body[:2000]}"
            )
        if "Cloud Agent" in body:
            raise SmokeFailure(
                "the page carries the neutral default as well as the configured name"
            )

        return [
            "GET /login answered 200",
            "the rendered identity is the one the container was given (Smoke Test Agent)",
            "the neutral default does not appear",
        ]
    finally:
        container.stop()
        if not keep:
            _drop_image(image)


def verify_control(image: str, *, suffix: str, keep: bool) -> list[str]:
    """Migrate a real database, then answer /healthz.

    The deployment's `migrate` service runs this same image.
    """
    network = Network(f"smoke-control-{suffix}")
    postgres = Container.for_run("control-pg", suffix)
    app = Container.for_run("control-app", suffix)
    migrate = Container.for_run("control-migrate", suffix)

    network.create()
    try:
        # Before the network is removed, which fails while an endpoint is
        # attached.
        try:
            postgres.start(
                deployed_postgres_image(),
                env={
                    "POSTGRES_USER": "cloudagent",
                    "POSTGRES_PASSWORD": "smoke",
                    "POSTGRES_DB": "cloudagent",
                },
                network=network.name,
            )
            deadline = time.monotonic() + STARTUP_TIMEOUT_S
            while time.monotonic() < deadline:
                if "database system is ready to accept connections" in postgres.logs():
                    break
                time.sleep(POLL_INTERVAL_S)
            else:
                raise SmokeFailure(f"postgres never became ready\n{postgres.logs()}")

            # Bare `postgresql://`, as in a deployment: asyncpg refuses a
            # `postgresql+asyncpg://` DSN, and Alembic rewrites it
            # (`cloud_agent.storage.dsn`).
            dsn = f"postgresql://cloudagent:smoke@{postgres.name}:5432/cloudagent"
            environment = _control_environment(dsn)

            migrate.start(
                image,
                env=environment,
                network=network.name,
                entrypoint="alembic",
                command=("upgrade", "head"),
            )
            migrate.wait(timeout=STARTUP_TIMEOUT_S * 2)
            if migrate.exit_code() != 0:
                raise SmokeFailure(
                    f"`alembic upgrade head` exited {migrate.exit_code()} in the image the "
                    f"deploy runs it from\n{migrate.logs()}"
                )

            app.start(image, env=environment, network=network.name, publish=(8000,))
            status, _ = wait_for_http(app.url(8000, "/healthz"), container=app)
            if status != 200:
                raise SmokeFailure(f"/healthz answered {status}\n{app.logs()}")
            return [
                "`alembic upgrade head` ran to completion in this image",
                "the API answered /healthz 200 against a real database",
            ]
        finally:
            app.stop()
            migrate.stop()
            postgres.stop()
    finally:
        network.remove()
        if not keep:
            _drop_image(image)


def deployed_postgres_image() -> str:
    """The Postgres image the control-plane stack runs, as that file pins it."""
    import yaml

    stack = yaml.safe_load(CONTROL_PLANE_COMPOSE.read_text())
    return str(stack["services"]["postgres"]["image"])


def _control_environment(dsn: str) -> dict[str, str]:
    """The smallest environment a control plane boots in.

    Placeholders with the right shape. Addresses are `.invalid`, so an artifact
    that needs the internet to start fails here.
    """
    import base64
    import os

    return {
        "AGENT_DATABASE_URL": dsn,
        # The two must differ. A Compose deployment keeps them in its agent-keys
        # volume (`cloud_agent.deployment.deployment_keys`).
        "AGENT_LOCAL_SESSION_SECRET": base64.b64encode(os.urandom(32)).decode(),
        "AGENT_SETTINGS_ENCRYPTION_KEY": base64.b64encode(os.urandom(32)).decode(),
        "AGENT_CONTROL_TOKEN_SECRET": base64.b64encode(os.urandom(32)).decode(),
        "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY": _fernet_key(),
        "AGENT_SANDBOX_MANAGER_TOKEN": "smoke-sandbox-manager-token",
        "AGENT_PUBLIC_API_URL": "https://agents.smoke.invalid/api",
        "AGENT_WEB_BASE_URL": "https://agents.smoke.invalid",
        "AGENT_SESSION_COOKIE_SECURE": "false",
        "AGENT_DEPLOYMENT_SHA": "0" * 40,
        "AGENT_REPO_ALLOWLIST": "smoke/demo",
    }


def _fernet_key() -> str:
    from cryptography.fernet import Fernet

    return Fernet.generate_key().decode()


def verify_runner(image: str, *, suffix: str, keep: bool) -> list[str]:
    """Its modules import, and the Docker CLI and `nft` it drives are there."""
    container = Container.for_run("runner", suffix)
    try:
        container.start(
            image,
            entrypoint="python",
            command=(
                "-c",
                "import cloud_agent_host.runner, cloud_agent_host.sandbox_manager, "
                "cloud_agent_host.container.sandbox, cloud_agent_host.network.network_guard; print('imports ok')",
            ),
        )
        container.wait()
        if container.exit_code() != 0:
            raise SmokeFailure(f"the runner's modules do not import\n{container.logs()}")

        cli = Container.for_run("runner-docker", suffix)
        try:
            cli.start(image, entrypoint="docker", command=("--version",))
            cli.wait()
            if cli.exit_code() != 0:
                raise SmokeFailure(
                    "the Docker CLI is missing from the runner image, so no sandbox could ever "
                    f"be started\n{cli.logs()}"
                )
            version = cli.logs().strip().splitlines()[-1] if cli.logs().strip() else ""
        finally:
            cli.stop()

        nft = Container.for_run("runner-nft", suffix)
        try:
            nft.start(image, entrypoint="nft", command=("--version",))
            nft.wait()
            if nft.exit_code() != 0:
                raise SmokeFailure(
                    "nft is missing from the runner image, so no host could install its "
                    f"sandbox rules and every runner would refuse to start\n{nft.logs()}"
                )
            nft_version = nft.logs().strip().splitlines()[-1] if nft.logs().strip() else ""
        finally:
            nft.stop()
        return [
            "the runner's modules import in the image",
            f"docker CLI present: {version}",
            f"nft present: {nft_version}",
        ]
    finally:
        container.stop()
        if not keep:
            _drop_image(image)


def verify_sandbox(image: str, *, suffix: str, keep: bool) -> list[str]:
    """Each CLI reports the version its own label claims.

    `install-runtimes.sh` checks this while building; a later layer could have
    changed what is on `PATH`.
    """
    labels = image_labels(image)
    claims = {
        key[len(RUNTIME_LABEL_PREFIX) : -len(RUNTIME_LABEL_SUFFIX)]: value
        for key, value in labels.items()
        if key.startswith(RUNTIME_LABEL_PREFIX) and key.endswith(RUNTIME_LABEL_SUFFIX)
    }
    if not claims:
        raise SmokeFailure(
            f"{image} carries no {RUNTIME_LABEL_PREFIX}*{RUNTIME_LABEL_SUFFIX} labels, so a "
            "release cannot say which runtimes it contains"
        )

    unknown = sorted(set(claims) - set(RUNTIME_COMMANDS))
    if unknown:
        raise SmokeFailure(
            f"these runtimes are labelled but this check has no command for them: {unknown}. "
            "Add them to RUNTIME_COMMANDS rather than letting them go unverified."
        )

    evidence: list[str] = []
    for runtime, claimed in sorted(claims.items()):
        container = Container.for_run(f"sandbox-{runtime}", suffix)
        try:
            # As the build asks: the version may arrive on stderr, and on the
            # last line after a banner.
            container.start(
                image,
                command=(
                    "/bin/bash",
                    "-lc",
                    f"{RUNTIME_COMMANDS[runtime]} --version 2>&1 | tail -1",
                ),
            )
            container.wait()
            output = container.logs()
            if container.exit_code() != 0:
                raise SmokeFailure(
                    f"`{RUNTIME_COMMANDS[runtime]} --version` exited {container.exit_code()} "
                    f"in the finished image\n{output}"
                )
            if claimed not in output:
                raise SmokeFailure(
                    f"{runtime} is labelled {claimed!r}, but the binary reports {output.strip()!r}"
                )
            evidence.append(f"{runtime} reports {claimed}")
        finally:
            container.stop()
    if not keep:
        _drop_image(image)
    return evidence


def verify_tunnel(image: str, *, suffix: str, keep: bool) -> list[str]:
    """The entrypoint runs, and an unreachable peer is a loud failure.

    A tunnel that seems to run while forwarding nothing fails a whole host's
    jobs.
    """
    probe = Container.for_run("tunnel-ssh", suffix)
    try:
        probe.start(image, entrypoint="ssh", command=("-V",))
        probe.wait()
        if probe.exit_code() != 0:
            raise SmokeFailure(f"the image has no usable ssh client\n{probe.logs()}")
    finally:
        probe.stop()

    hop = Container.for_run("tunnel-hop", suffix)
    try:
        hop.start(
            image,
            env={
                "TUNNEL_SSH_DESTINATION": "nobody@127.0.0.1",
                "TUNNEL_SSH_PORT": "1",
                "TUNNEL_SSH_KEY": "/dev/null",
                "TUNNEL_SSH_KNOWN_HOSTS": "/dev/null",
            },
        )
        hop.wait(timeout=60)
        logs = hop.logs()
        if hop.exit_code() == 0:
            raise SmokeFailure(
                "the entrypoint exited 0 with no reachable peer, so a dead tunnel would look "
                f"like a working one\n{logs}"
            )
        return [
            "the entrypoint executed with a complete environment and attempted the hop",
            f"an unreachable peer is a non-zero exit ({hop.exit_code()}), not a silent stall",
        ]
    finally:
        hop.stop()
        if not keep:
            _drop_image(image)


def verify_identity(image: str, role: str, variant: str | None, revision: str | None) -> list[str]:
    """The labels a release manifest will be checked against, inside the image.

    Checked before the push, or the refusal would land on the deployment.
    """
    labels = image_labels(image)
    evidence: list[str] = []

    declared_role = labels.get("io.hybridinference.artifact.role")
    if declared_role != role:
        raise SmokeFailure(
            f"the image declares artifact role {declared_role!r}, expected {role!r}; a role is "
            "verified against the image, so an unlabelled one can stand in for nothing"
        )
    evidence.append(f"artifact role label says {role}")

    if variant is not None:
        expected_path = artifact_catalog.artifact_for(role, variant).base_path
        declared_path = labels.get("io.hybridinference.artifact.base_path")
        if declared_path != expected_path:
            raise SmokeFailure(
                f"the image declares base path {declared_path!r}, expected {expected_path!r} for "
                f"variant {variant!r}"
            )
        evidence.append(f"base path label says {expected_path or '(root)'}")

    declared_revision = labels.get("org.opencontainers.image.revision")
    if revision:
        if declared_revision != revision:
            raise SmokeFailure(
                f"the revision label is {declared_revision!r}, expected {revision!r}; a release "
                "whose images cannot name their commit is refused by every resolver"
            )
        evidence.append(f"revision label says {revision[:12]}")
    elif declared_revision in {None, "", "unknown"}:
        evidence.append("no --revision given, and the image does not claim one")

    return evidence


# Independent of the catalog on purpose: a new cell must bind to real behavior
# here.
SMOKE_CASES: dict[str, SmokeCase] = {
    "control": SmokeCase("control", None, verify_control),
    "web-root": SmokeCase("web", "root", partial(verify_web, variant="root")),
    "runner": SmokeCase("runner", None, verify_runner),
    "sandbox": SmokeCase("sandbox", None, verify_sandbox),
    "tunnel": SmokeCase("tunnel", None, verify_tunnel),
}


def verify(
    role: str,
    variant: str | None,
    image: str,
    suffix: str,
    keep: bool,
    revision: str | None = None,
) -> list[str]:
    """Run one artifact's start check and return what it proved."""
    if role not in ROLES:
        raise SmokeFailure(f"unknown role {role!r}; this check knows {sorted(ROLES)}")
    if role == "web":
        if variant not in ROLES["web"].variants:
            raise SmokeFailure(f"web needs --variant, one of {list(ROLES['web'].variants)}")
    elif variant is not None:
        raise SmokeFailure(f"role {role!r} does not have variant {variant!r}")
    try:
        target = artifact_catalog.artifact_for(role, variant)
    except artifact_catalog.CatalogError as error:
        raise SmokeFailure(str(error)) from error
    case = SMOKE_CASES.get(target.smoke_key)
    if case is None or (case.role, case.variant) != (role, variant):
        raise SmokeFailure(
            f"artifact {target.name!r} uses smoke key {target.smoke_key!r}, but no reviewed "
            "behavior check owns it"
        )

    identity = verify_identity(image, role, variant, revision)
    started = case.start(image, suffix=suffix, keep=keep)
    return [*identity, *started]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    # Not `required=True`, so `--list` works alone.
    parser.add_argument("--role", choices=sorted(ROLES))
    parser.add_argument("--variant", default=None, help="web only: root")
    parser.add_argument("--image", help="The image reference to start.")
    parser.add_argument(
        "--suffix",
        default=str(int(time.time())),
        help="Names this run's containers, so concurrent runs do not collide.",
    )
    parser.add_argument(
        "--revision",
        default=None,
        help="The 40-hex commit the image should name in its revision label. "
        "Passed by the workflow that built it; omitted when checking an image by hand.",
    )
    parser.add_argument(
        "--keep",
        action="store_true",
        help="Leave the container and image behind for inspection.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Print every role, its architecture and what starting proves.",
    )
    arguments = parser.parse_args(argv)

    if arguments.list:
        for role in ROLES.values():
            print(
                f"{role.name} ({role.arch}): proves {role.proves}; does not prove {role.does_not_prove}"
            )
        return 0

    if not arguments.role or not arguments.image:
        parser.error("--role and --image are required unless --list is given")

    role = ROLES[arguments.role]
    target = f"{role.name}/{arguments.variant}" if arguments.variant else role.name
    print(f"smoke: {target} ({role.arch}) proves {role.proves}")
    try:
        evidence = verify(
            arguments.role,
            arguments.variant,
            arguments.image,
            arguments.suffix,
            arguments.keep,
            arguments.revision,
        )
    except SmokeFailure as error:
        print(f"::error title=Artifact does not start::{target}: {error}", file=sys.stderr)
        return 1
    except subprocess.TimeoutExpired as error:
        print(f"::error title=Artifact does not start::{target}: {error}", file=sys.stderr)
        return 1

    for line in evidence:
        print(f"  proved: {line}")
    print(f"smoke: {target} is up")
    return 0


if __name__ == "__main__":  # pragma: no cover - the CLI is the entry point
    raise SystemExit(main())
