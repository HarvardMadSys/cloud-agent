"""The control plane's own deployment files.

`tests/unit/test_deploy_config.py` does this for the *host* stack, which is the
one that executes untrusted code. This file covers the other machine, where the
properties worth pinning are different:

- **Secrets are required, never defaulted.** A default is a deployment that
  looks configured while signing sessions with a value published in a git
  repository.
- **The schema is Alembic's.** Nothing creates a table at startup, so an API
  container that can start before migrations have run is a crash loop against
  tables that do not exist.
- **Every variable it sets is one the code reads.** A compose that configures
  something nothing consumes is documentation that lies — and two such
  variables were found and removed while writing it.

The rule that no gateway signing secret may appear in a deployment file is
checked in ``test_scaffold.py``, beside the Python-source version of the same
rule, so the list of forbidden names has exactly one definition.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import ssl
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_PATH = REPO_ROOT / "deploy" / "control-plane" / "docker-compose.yml"
DOCKERFILE_PATH = REPO_ROOT / "deploy" / "control-plane" / "Dockerfile"
DEPLOY_SCRIPT_PATH = REPO_ROOT / "deploy" / "control-plane" / "deploy.sh"
CERTS_SCRIPT_PATH = REPO_ROOT / "deploy" / "control-plane" / "github-relay-certs.sh"

#: Signing and encryption keys. Each must be `:?` — required — rather than
#: `:-` — defaulted.
REQUIRED_SECRETS = (
    "AGENT_CONTROL_TOKEN_SECRET",
    "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY",
)


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load(COMPOSE_PATH.read_text())


@pytest.fixture(scope="module")
def control_plane_env(compose: dict) -> dict[str, str]:
    return compose["services"]["control-plane"]["environment"]


@pytest.mark.parametrize("variable", REQUIRED_SECRETS)
def test_missing_migrated_secrets_allow_setup_without_using_a_public_default(
    control_plane_env: dict, variable: str, monkeypatch
) -> None:
    """Setup can start with empty imports; credential use still fails closed."""
    from cloud_agent import settings, tokens
    from cloud_agent.source_control.source_control import SourceControlCipher, SourceControlError

    assert control_plane_env[variable] == "${" + variable + ":-}"
    monkeypatch.delenv(variable, raising=False)
    settings.reset_settings()
    operations = {
        "AGENT_CONTROL_TOKEN_SECRET": (tokens._signing_key, ValueError),
        "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY": (SourceControlCipher, SourceControlError),
    }
    operation, error = operations[variable]
    with pytest.raises(error):
        operation()


#: The services that read the deployment keys, and so wait for the `keys` service.
KEY_READERS = ("migrate", "control-plane", "mcp-relay", "github-relay")


def _waits_for_keys(compose: dict, service: str) -> bool:
    """Whether ``service`` starts only after ``keys``, directly or through Postgres."""
    depends = compose["services"][service].get("depends_on", {})
    if depends.get("keys", {}).get("condition") == "service_completed_successfully":
        return True
    return any(_waits_for_keys(compose, name) for name in depends)


def test_the_database_comes_from_the_keys_volume_never_a_default(compose: dict) -> None:
    """Defaulting the DSN points a fresh deployment at whatever is on
    localhost, which in a co-located cutover is the gateway's own database.
    Only the deployment's environment or its own keys volume supplies it."""
    for service in KEY_READERS:
        definition = compose["services"][service]
        assert definition["environment"]["AGENT_DATABASE_URL"] == "${AGENT_DATABASE_URL:-}"
        assert "agent-keys:/run/cloud-agent/keys:ro" in definition["volumes"]
        assert _waits_for_keys(compose, service), service


def test_both_listeners_read_the_account_key(compose: dict) -> None:
    """Both listeners read sessions. The key has no default: the keys volume
    supplies it where the environment does not."""
    for service in ("control-plane", "mcp-relay"):
        environment = compose["services"][service]["environment"]
        assert environment["AGENT_LOCAL_SESSION_SECRET"] == "${AGENT_LOCAL_SESSION_SECRET:-}"


def test_the_keys_service_is_isolated_and_the_postgres_password_is_its_file(
    compose: dict,
) -> None:
    """Root to give each key file to its reader, and nothing else."""
    keys = compose["services"]["keys"]
    assert keys["network_mode"] == "none"
    assert keys["read_only"] is True
    assert keys["cap_drop"] == ["ALL"]
    assert sorted(keys["cap_add"]) == ["CHOWN", "DAC_READ_SEARCH"]
    assert "agent-postgres:/run/cloud-agent/database:ro" in keys["volumes"]
    assert "ports" not in keys
    postgres = compose["services"]["postgres"]
    assert "POSTGRES_PASSWORD" not in postgres["environment"]
    assert postgres["environment"]["POSTGRES_PASSWORD_FILE"] == (
        "/run/cloud-agent/keys/AGENT_POSTGRES_PASSWORD"
    )
    assert _waits_for_keys(compose, "postgres")


def test_the_web_app_keeps_the_files_of_earlier_releases(compose: dict) -> None:
    """A page opened before an update asks the new container for the old
    release's scripts. They outlive the container in a volume, which has to be
    the folder the script beside the server uses, and be writable to its user."""
    dockerfile = (COMPOSE_PATH.parent / "Dockerfile.web").read_text()
    script = (REPO_ROOT / "apps/frontend/scripts/keep-release-files.mjs").read_text()
    assert "agent-web-releases:/app/kept-releases" in compose["services"]["web"]["volumes"]
    assert "agent-web-releases" in compose["volumes"]
    assert "join(APP, 'kept-releases')" in script
    assert "RUN install -d -o nextjs -g nodejs ./kept-releases" in dockerfile
    assert "/app/scripts/keep-release-files.mjs ./" in dockerfile
    assert 'CMD ["node", "--import", "./keep-release-files.mjs", "server.js"]' in dockerfile


def test_postgres_publishes_no_port(compose: dict) -> None:
    """The API reaches it over the compose network. A published port is a
    database on the internet one firewall rule later."""
    assert not compose["services"]["postgres"].get("ports")


def test_the_api_cannot_start_before_migrations_have_run(compose: dict) -> None:
    """Alembic owns the schema — `initialize()` is not called at startup — so
    "start and retry" is not a recovery here, it is a crash loop."""
    depends = compose["services"]["control-plane"]["depends_on"]
    assert depends["migrate"]["condition"] == "service_completed_successfully"


def test_the_bind_address_defaults_to_loopback(compose: dict) -> None:
    """This service terminates no TLS and authenticates with a cookie. A
    default of 0.0.0.0 serves that cookie over plain HTTP to anyone routable."""
    published = compose["services"]["control-plane"]["ports"][0]
    assert published.startswith("${AGENT_CONTROL_PLANE_BIND:-127.0.0.1}")


def test_the_cookie_and_proxy_switches_default_to_the_safe_answer(
    control_plane_env: dict,
) -> None:
    """An operator who sets neither gets a Secure cookie and an audit trail
    that records the peer rather than a header the caller chose."""
    assert (
        control_plane_env["AGENT_SESSION_COOKIE_SECURE"] == "${AGENT_SESSION_COOKIE_SECURE:-true}"
    )
    assert control_plane_env["AGENT_TRUST_PROXY_HEADERS"] == "${AGENT_TRUST_PROXY_HEADERS:-false}"


def test_the_container_does_not_run_as_root() -> None:
    """It holds a git credential and a database connection."""
    assert re.search(r"^USER (?!root)", DOCKERFILE_PATH.read_text(), re.MULTILINE)


#: The services that run the control-plane image `keys` builds.
CONTROL_IMAGE_FOLLOWERS = ("migrate", "control-plane", "mcp-relay", "github-relay")


def test_one_service_builds_the_control_plane_image_and_the_rest_run_it(compose: dict) -> None:
    """Five builds of one Dockerfile are five images: Compose labels each with its
    service. Automatic Server setup refuses an API and MCP relay that run
    different images, so a source deployment could not add a server. `keys`
    builds it because every follower waits for `keys`, so any `up` of one of them
    builds it first; `pull_policy: never` keeps Compose from looking for a name
    only this machine makes in a registry."""
    services = compose["services"]
    builders = [
        name
        for name, service in services.items()
        if (service.get("build") or {}).get("dockerfile") == "deploy/control-plane/Dockerfile"
    ]
    assert builders == ["keys"]
    image = services["keys"]["image"]
    assert image == "${COMPOSE_PROJECT_NAME}-control-plane:${AGENT_DEPLOYMENT_SHA:-unknown}"
    assert services["keys"]["build"]["args"]["SOURCE_COMMIT"] == "${AGENT_DEPLOYMENT_SHA:-unknown}"
    for name in CONTROL_IMAGE_FOLLOWERS:
        service = services[name]
        assert "build" not in service, name
        assert service["image"] == image, name
        assert service["pull_policy"] == "never", name
        assert _waits_for_keys(compose, name), name


def _rendered_services(environment: dict[str, str]) -> dict:
    docker = shutil.which("docker")
    if not docker or subprocess.run([docker, "compose", "version"], capture_output=True).returncode:
        pytest.skip("Docker Compose CLI is needed for its actual interpolation")
    rendered = subprocess.run(
        [
            *(docker, "compose", "-p", "bundled-database", "-f", str(COMPOSE_PATH)),
            *("--profile", "pgadmin", "config", "--format", "json"),
        ],
        env={"PATH": os.environ["PATH"], "AGENT_DEPLOYMENT_SHA": "0" * 40, **environment},
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(rendered.stdout)["services"]


@pytest.mark.parametrize("named", ["", "cloudagent_accounts"])
def test_everything_that_opens_the_bundled_database_opens_the_one_named(named: str) -> None:
    """One setting, `AGENT_POSTGRES_DB`, rather than a literal in each place.

    A deployment that moved `AGENT_DATABASE_URL` to another database on the
    bundled server (the independent-accounts cutover's new one) sets it to that
    database; a new installation leaves it unset and gets `cloudagent` for both.
    """
    services = _rendered_services({"AGENT_POSTGRES_DB": named} if named else {})

    database = named or "cloudagent"
    assert services["postgres"]["environment"]["POSTGRES_DB"] == database
    assert services["postgres"]["healthcheck"]["test"] == [
        "CMD-SHELL",
        f"pg_isready -U cloudagent -d {database}",
    ]
    # The new installation's generated connection, and pgAdmin's bundled server.
    assert services["keys"]["environment"]["AGENT_POSTGRES_DB"] == database
    assert services["pgadmin"]["environment"]["AGENT_POSTGRES_DB"] == database


def test_the_compose_only_sets_variables_the_code_reads(control_plane_env: dict) -> None:
    """A configured variable nothing consumes is documentation that lies.

    `AGENT_LEASE_TTL` and `AGENT_TIMEOUT_S` were in the first draft, from
    ENVIRONMENT.md's "Scheduling" table under the control-plane heading; both
    are read only by the host runner. An operator tuning a lease here would
    have changed nothing and had no way to find that out.
    """
    sources = "\n".join(
        path.read_text()
        for root, pattern in (
            (REPO_ROOT / "apps" / "backend" / "cloud_agent", "*.py"),
            (REPO_ROOT / "apps" / "backend" / "cloud_agent_shared", "operation_profiling.py"),
            (REPO_ROOT / "apps" / "backend" / "cloud_agent_shared" / "profiling", "*.py"),
        )
        for path in root.rglob(pattern)
        if "__pycache__" not in str(path)
    )
    unread = [name for name in control_plane_env if f'"{name}"' not in sources]
    assert not unread, f"the control-plane service sets variables nothing reads: {unread}"


def test_a_default_the_code_relies_on_is_not_blanked_out(control_plane_env: dict) -> None:
    """**`:-` is not "leave it unset".**

    Compose passes an empty string as a *set* variable, and
    `os.getenv(name, "INFO")` returns that empty string rather than the default.
    So `${AGENT_LOG_LEVEL:-}` silently means "log at level `''`", and
    `${AGENT_GITHUB_API:-}` means "talk to an empty API base" — both from a
    compose file that looks like it configured nothing.

    Variables whose *code* carries a default must repeat it here or be omitted
    entirely. Listed by name because the rule only applies to the ones with a
    default behind them; a genuinely optional variable is right to be blank.
    """
    for name, default in (
        ("AGENT_LOG_LEVEL", "INFO"),
        ("AGENT_GITHUB_API", "https://api.github.com"),
    ):
        assert control_plane_env[name].endswith(f":-{default}}}"), (
            f"{name} blanks out the default the code relies on"
        )


def _run_control_deploy(
    tmp_path: Path,
    *,
    readiness_exit: int,
    control_running: bool = True,
    mcp_running: bool = True,
    failed_listing: str = "",
    started_before: tuple[str, ...] = (),
    dotenv: str = "",
    failed_health_match: str = "",
    deploy_protocol: bool | str = True,
    running_edge_config: str | None = None,
    services: tuple[str, ...] = (),
    phase: str = "",
    protected_ranges_exit: int = 0,
) -> tuple[subprocess.CompletedProcess[str], str]:
    """Run the real deploy script against a minimal local git source."""
    source = tmp_path / "source"
    script_target = source / "deploy/control-plane/deploy.sh"
    script_target.parent.mkdir(parents=True)
    shutil.copy2(DEPLOY_SCRIPT_PATH, script_target)
    (script_target.parent / "edge.nginx.conf").write_text("new rules\n")
    if isinstance(deploy_protocol, str):
        (source / "deploy/DEPLOY_PROTOCOL").write_text(deploy_protocol + "\n")
    elif deploy_protocol:
        shutil.copy2(REPO_ROOT / "deploy/DEPLOY_PROTOCOL", source / "deploy/DEPLOY_PROTOCOL")
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Deploy Test",
        "GIT_AUTHOR_EMAIL": "deploy@example.invalid",
        "GIT_COMMITTER_NAME": "Deploy Test",
        "GIT_COMMITTER_EMAIL": "deploy@example.invalid",
    }
    subprocess.run(["git", "init", "-q", "-b", "dev"], cwd=source, env=git_env, check=True)
    subprocess.run(["git", "add", "."], cwd=source, env=git_env, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "deployment fixture"],
        cwd=source,
        env=git_env,
        check=True,
    )
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()

    deploy_root = tmp_path / "deployed"
    subprocess.run(["git", "clone", "-q", str(source), str(deploy_root)], check=True)
    (deploy_root / ".env").write_text(dotenv)
    if started_before:
        (deploy_root / ".bootstrapped-services").write_text("\n".join(started_before) + "\n")

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    docker_log = tmp_path / "docker.log"
    docker = fake_bin / "docker"
    docker.write_text(
        "#!/bin/sh\n"
        'printf "%s\\n" "$*" >> "$DOCKER_LOG"\n'
        'case "$*" in\n'
        '  *" ps --status running -q ${FAILED_LISTING:-none}")\n'
        '    echo "Cannot connect to the Docker daemon" >&2 ; exit 1 ;;\n'
        "  *' ps --status running -q control-plane')\n"
        '    [ "${CONTROL_RUNNING}" = "1" ] && printf "%s\\n" existing-control ; exit 0 ;;\n'
        "  *' ps --status running -q mcp-relay')\n"
        '    [ "${MCP_RUNNING}" = "1" ] && printf "%s\\n" existing-mcp ; exit 0 ;;\n'
        "  *' config --services')\n"
        '    [ -n "${RUNNING_EDGE_CONFIG:-}" ] && printf "%s\\n" edge\n'
        '    printf "%s\\n" ${COMPOSE_SERVICES} ; exit 0 ;;\n'
        "  *' exec -T edge cat '*)\n"
        '    printf "%s\\n" "${RUNNING_EDGE_CONFIG:-}" ; exit 0 ;;\n'
        "  *' run --rm --no-deps control-plane python -c '*'protected_cidrs()')\n"
        '    exit "${PROTECTED_RANGES_EXIT}" ;;\n'
        "  *' run --rm --no-deps control-plane python -m cloud_agent.deployment.deploy_readiness '*)\n"
        '    exit "${READINESS_EXIT}" ;;\n'
        "esac\n"
        "exit 0\n"
    )
    docker.chmod(0o755)
    curl = fake_bin / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        'if [ -n "${FAILED_HEALTH_MATCH:-}" ]; then\n'
        '  for arg in "$@"; do\n'
        '    case "$arg" in\n'
        '      *"${FAILED_HEALTH_MATCH}"*) exit 1 ;;\n'
        "    esac\n"
        "  done\n"
        "fi\n"
        "exit 0\n"
    )
    curl.chmod(0o755)

    # Failed health probes exercise the real deadline loop without spending
    # three wall-clock seconds on each retry. Bash's SECONDS is the clock the
    # script reads, so advancing it preserves the timeout condition.
    bash_env = tmp_path / "bash-env"
    bash_env.write_text("sleep() { SECONDS=$((SECONDS + $1)); }\n")

    result = subprocess.run(
        ["bash", str(DEPLOY_SCRIPT_PATH), *(("--phase", phase) if phase else ()), sha],
        env={
            **os.environ,
            "BASH_ENV": str(bash_env),
            "PATH": f"{fake_bin}:{os.environ['PATH']}",
            "SOURCE_REPO": str(source),
            "DEPLOY_ROOT": str(deploy_root),
            "SHARED_READY_TIMEOUT": "1",
            "HEALTH_TIMEOUT": "1",
            "DOCKER_LOG": str(docker_log),
            "READINESS_EXIT": str(readiness_exit),
            "PROTECTED_RANGES_EXIT": str(protected_ranges_exit),
            "CONTROL_RUNNING": "1" if control_running else "0",
            "MCP_RUNNING": "1" if mcp_running else "0",
            "FAILED_LISTING": failed_listing,
            "FAILED_HEALTH_MATCH": failed_health_match,
            "RUNNING_EDGE_CONFIG": running_edge_config or "",
            "COMPOSE_SERVICES": " ".join(services),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result, docker_log.read_text() if docker_log.exists() else ""


@pytest.mark.parametrize(
    ("service", "dotenv", "probe"),
    [
        ("model-relay", "", "http://127.0.0.1:8002/healthz"),
        ("model-relay", "AGENT_MODEL_RELAY_PORT=9002\n", "http://127.0.0.1:9002/healthz"),
        ("model-relay", "AGENT_MODEL_RELAY_BIND=10.0.0.5\n", "http://10.0.0.5:8002/healthz"),
        ("github-relay", "", "https://127.0.0.1:8443/"),
        ("github-relay", "AGENT_GITHUB_RELAY_BIND=0.0.0.0\n", "https://127.0.0.1:8443/"),
        ("control-plane", "AGENT_CONTROL_PLANE_BIND=10.0.0.5\n", "http://10.0.0.5:8000/healthz"),
        ("mcp-relay", "AGENT_MCP_RELAY_BIND=10.0.0.5\n", "http://10.0.0.5:8001/healthz"),
        ("web", "AGENT_WEB_BIND=10.0.0.5\n", "http://10.0.0.5:3002/"),
        ("edge", "AGENT_EDGE_BIND=10.0.0.5\n", "http://10.0.0.5:3003/"),
        ("edge", "AGENT_EDGE_BIND=10.0.0.5\n", "http://10.0.0.5:3003/api/healthz"),
    ],
)
def test_a_release_fails_when_a_service_it_replaced_does_not_answer(
    tmp_path: Path, service: str, dotenv: str, probe: str
) -> None:
    result, _ = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        dotenv=dotenv,
        failed_health_match=probe,
        services=("control-plane", service),
    )

    assert result.returncode != 0
    assert "health check timed out" in result.stderr
    assert not (tmp_path / "deployed/.deployed-sha").exists()


def test_a_deployment_without_the_optional_relays_is_not_asked_about_them(tmp_path: Path) -> None:
    result, _ = _run_control_deploy(
        tmp_path, readiness_exit=0, failed_health_match=":8443", services=("model-relay",)
    )
    assert result.returncode == 0, result.stderr
    assert "GitHub relay" not in result.stdout


def test_the_github_relay_s_probe_takes_any_answer_over_tls(tmp_path: Path) -> None:
    """The relay answers 421 to a request for this host, with a certificate for github.com."""
    subprocess.run(["bash", CERTS_SCRIPT_PATH, tmp_path], check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "relay.pem", tmp_path / "relay.key")

    class Refuses(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(421)
            # As the relay does. Without it the answer ends with the connection, which this
            # server closes without TLS's own goodbye, and some versions of curl call that an
            # error (exit 56).
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_args: object) -> None:
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Refuses) as server:
        server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        deploy = DEPLOY_SCRIPT_PATH.read_text()
        function = deploy[deploy.index("wait_for() {") :]
        function = function[: function.index("\n}\n") + 3]
        url = f"https://127.0.0.1:{server.server_port}/"
        script = (
            "log() { :; }; die() { exit 1; }; compose() { :; }; sleep() { command sleep 0.2; }\n"
            f"SHA=a PREVIOUS=b\n{function}\n"
        )
        # Until it answers, so that a slow machine only takes longer.
        answered = subprocess.run(
            ["bash", "-c", f"{script} HEALTH_TIMEOUT=60 wait_for relay {url} --insecure"]
        )
        refused = subprocess.run(["bash", "-c", f"{script} HEALTH_TIMEOUT=1 wait_for relay {url}"])
        curl = subprocess.run(["curl", "-sS", "--insecure", url], capture_output=True, text=True)
        server.shutdown()
    assert answered.returncode == 0, f"curl exits with {curl.returncode}: {curl.stderr}"
    assert refused.returncode == 1


def test_a_failed_readiness_probe_never_replaces_the_running_stack(
    tmp_path: Path,
) -> None:
    result, docker_calls = _run_control_deploy(tmp_path, readiness_exit=17)

    assert result.returncode == 17
    assert (
        docker_calls.index(" build")
        < docker_calls.index("protected_cidrs()")
        < docker_calls.index(" up -d --wait --wait-timeout 1 postgres")
        < docker_calls.index(" run --rm --no-deps migrate")
        < docker_calls.index("cloud_agent.deployment.deploy_readiness")
    )
    assert " up -d --remove-orphans" not in docker_calls


@pytest.mark.parametrize("phase", ["prepare", ""])
@pytest.mark.parametrize("running", [True, False], ids=["running", "cold"])
def test_protected_ranges_the_new_release_cannot_read_end_the_deployment_first(
    tmp_path: Path, phase: str, running: bool
) -> None:
    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        control_running=running,
        mcp_running=running,
        phase=phase,
        protected_ranges_exit=1,
    )

    assert result.returncode == 1
    assert "cannot read AGENT_EGRESS_PROTECTED_CIDRS" in result.stderr
    assert " up " not in docker_calls
    assert " migrate" not in docker_calls


@pytest.mark.parametrize("failed_listing", ["control-plane", "mcp-relay"])
@pytest.mark.parametrize("started_before", [(), ("control-plane", "mcp-relay")])
def test_a_failed_listing_ends_the_deployment_with_everything_still_running(
    tmp_path: Path, failed_listing: str, started_before: tuple[str, ...]
) -> None:
    """Also when an earlier phase of the same deployment started the services that run."""
    result, docker_calls = _run_control_deploy(
        tmp_path, readiness_exit=17, failed_listing=failed_listing, started_before=started_before
    )

    assert result.returncode == 1
    assert "Cannot connect to the Docker daemon" in result.stderr
    assert "nothing that was serving has been replaced or stopped" in result.stderr
    assert "run the same deployment again" in result.stderr
    calls = docker_calls.splitlines()
    assert [call for call in calls if " stop " in call] == []
    [started] = [call for call in calls if " up " in call]
    assert started.endswith(" postgres")
    record = tmp_path / "deployed/.bootstrapped-services"
    assert record.exists() == bool(started_before), "a retry or an abandon still needs it"


def test_online_rollback_to_a_pre_fence_commit_is_refused_before_docker(tmp_path: Path) -> None:
    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        deploy_protocol=False,
    )

    assert result.returncode != 0
    assert "pre-fence or protocol-incompatible" in result.stderr
    assert docker_calls == ""


def test_online_rollback_to_an_old_protocol_is_refused_before_docker(tmp_path: Path) -> None:
    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        deploy_protocol="shared-live-exact-sha-v1",
    )

    assert result.returncode != 0
    assert "does not implement shared-live-exact-sha-v4" in result.stderr
    assert docker_calls == ""


def test_private_override_is_the_last_compose_file_for_every_source_stack_call(
    tmp_path: Path,
) -> None:
    """Also the successful readiness probe that allows the shared-only service."""
    override = tmp_path / "control-plane-private.yml"
    override.write_text("services:\n  control-plane:\n    environment:\n      TEST_OVERRIDE: set\n")

    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        dotenv=f"AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE={override}\n",
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "cloud_agent.deployment.deploy_readiness" in docker_calls
    assert re.search(r"--expected-deployment-sha [0-9a-f]{40}(?:\s|$)", docker_calls)
    assert " up -d --remove-orphans" in docker_calls
    compose_calls = [
        line.split() for line in docker_calls.splitlines() if line.startswith("compose ")
    ]
    assert compose_calls
    for arguments in compose_calls:
        compose_files = [
            arguments[index + 1] for index, argument in enumerate(arguments) if argument == "-f"
        ]
        assert compose_files[-1] == str(override)


def test_private_override_path_must_be_absolute_before_source_compose_runs(
    tmp_path: Path,
) -> None:
    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        dotenv="AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE=relative.yml\n",
    )

    assert result.returncode != 0
    assert "must be an absolute path" in result.stderr
    assert docker_calls == ""


def test_private_override_path_must_name_a_regular_file_before_source_compose_runs(
    tmp_path: Path,
) -> None:
    override = tmp_path / "private-override-directory"
    override.mkdir()

    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        dotenv=f"AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE={override}\n",
    )

    assert result.returncode != 0
    assert "must name a regular file" in result.stderr
    assert docker_calls == ""


def test_a_cold_start_bootstraps_both_services_needed_for_host_readiness(
    tmp_path: Path,
) -> None:
    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        control_running=False,
        mcp_running=False,
    )

    assert result.returncode == 0, result.stderr
    bootstrap = docker_calls.index(" up -d --no-deps control-plane mcp-relay")
    readiness = docker_calls.index("cloud_agent.deployment.deploy_readiness")
    full_up = docker_calls.index(" up -d --remove-orphans")
    assert bootstrap < readiness < full_up
    assert "parallel host readiness" in result.stdout
    assert "bootstrap MCP relay" in result.stdout


def test_a_failed_cold_start_gate_stops_the_bootstrap_api(tmp_path: Path) -> None:
    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=17,
        control_running=False,
        mcp_running=False,
    )

    assert result.returncode == 17
    assert " up -d --no-deps control-plane mcp-relay" in docker_calls
    assert " stop control-plane mcp-relay" in docker_calls
    assert " up -d --remove-orphans" not in docker_calls


def test_post_gate_health_failure_does_not_stop_bootstrap_services(tmp_path: Path) -> None:
    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        control_running=False,
        mcp_running=False,
        failed_health_match="127.0.0.1:3002",
    )

    assert result.returncode != 0
    assert "cloud_agent.deployment.deploy_readiness" in docker_calls
    assert " up -d --remove-orphans" in docker_calls
    assert " stop control-plane" not in docker_calls
    assert " stop mcp-relay" not in docker_calls
    assert not (tmp_path / "deployed" / ".deployed-sha").exists()


def test_replaced_mcp_relay_must_pass_its_post_gate_health_check(tmp_path: Path) -> None:
    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        control_running=True,
        mcp_running=True,
        failed_health_match="127.0.0.1:8001",
    )

    assert result.returncode != 0
    assert " up -d --remove-orphans" in docker_calls
    assert "MCP relay health check timed out" in result.stderr
    assert not (tmp_path / "deployed" / ".deployed-sha").exists()


@pytest.mark.parametrize(("running", "restarted"), [("old rules", True), ("new rules", False)])
def test_the_edge_restarts_only_when_its_mounted_configuration_changed(
    tmp_path: Path, running: str, restarted: bool
) -> None:
    """``up`` compares the mount's path, so a changed file alone never reaches the edge."""
    result, docker_calls = _run_control_deploy(
        tmp_path, readiness_exit=0, running_edge_config=running
    )

    assert result.returncode == 0, result.stderr
    assert (" restart edge" in docker_calls) is restarted


def test_a_missing_mcp_relay_is_bootstrapped_without_replacing_the_live_api(
    tmp_path: Path,
) -> None:
    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        control_running=True,
        mcp_running=False,
    )

    assert result.returncode == 0, result.stderr
    assert " up -d --no-deps mcp-relay" in docker_calls
    assert " up -d --no-deps control-plane" not in docker_calls
    assert docker_calls.index(" up -d --no-deps mcp-relay") < docker_calls.index(
        "cloud_agent.deployment.deploy_readiness"
    )


def test_a_failed_partial_bootstrap_only_restores_the_service_that_was_stopped(
    tmp_path: Path,
) -> None:
    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=17,
        control_running=True,
        mcp_running=False,
    )

    assert result.returncode == 17
    assert " stop mcp-relay" in docker_calls
    assert " stop control-plane" not in docker_calls


def test_a_missing_api_is_bootstrapped_without_restarting_a_live_mcp_relay(
    tmp_path: Path,
) -> None:
    result, docker_calls = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        control_running=False,
        mcp_running=True,
    )

    assert result.returncode == 0, result.stderr
    assert " up -d --no-deps control-plane" in docker_calls
    assert " up -d --no-deps control-plane mcp-relay" not in docker_calls
    assert "bootstrap MCP relay" not in result.stdout


def test_every_configured_file_path_is_actually_mounted(compose: dict) -> None:
    """A path names a location *inside* the container.

    Setting `AGENT_GITHUB_APP_PRIVATE_KEY_PATH` without mounting anything
    produces a service that starts, offers Integrations, and fails at the first
    publish. It was exactly that until review caught it. `AGENT_MCP_CONFIG` had
    the same shape and is no longer here at all — see
    `test_no_mcp_registry_is_configurable` below.
    """
    service = compose["services"]["control-plane"]
    env = service["environment"]
    # Split from the right: the host side is still `${VAR:-/dev/null}` in the
    # unrendered file and carries a colon of its own, so counting from the left
    # lands inside the interpolation.
    mounted = set()
    for mount in service.get("volumes") or []:
        if isinstance(mount, dict):
            mounted.add(mount.get("target"))
            continue
        parts = str(mount).rsplit(":", 2)
        mounted.add(parts[1] if len(parts) == 3 else parts[-1])
    for name in ("AGENT_GITHUB_APP_PRIVATE_KEY_PATH",):
        default = env[name].split(":-", 1)[1].rstrip("}")
        assert default in mounted, f"{name} defaults to {default}, which nothing mounts"


def test_no_mcp_registry_is_configurable(compose: dict) -> None:
    """The stack offers no way to supply a deployment-wide MCP server list.

    Checked at the compose layer as well as in the loader, because this is
    where an operator would look for the knob: a variable left behind here
    would read as "configurable, just undocumented", and the mount is what
    made the old registry reachable at all.
    """
    for name, service in compose["services"].items():
        env = service.get("environment") or {}
        offenders = sorted(key for key in env if "MCP_CONFIG" in key)
        assert not offenders, f"{name} still takes {offenders}"
        for mount in service.get("volumes") or []:
            target = mount.get("target") if isinstance(mount, dict) else str(mount)
            assert "mcp" not in str(target).lower(), f"{name} still mounts {target}"


@pytest.mark.parametrize(
    ("missing", "dotenv", "probe"),
    [
        ("control", "AGENT_CONTROL_PLANE_BIND=10.0.0.5\n", "http://10.0.0.5:8000/healthz"),
        ("mcp", "AGENT_MCP_RELAY_BIND=10.0.0.5\n", "http://10.0.0.5:8001/healthz"),
    ],
)
def test_a_bootstrap_probe_asks_the_address_the_service_is_published_on(
    tmp_path: Path, missing: str, dotenv: str, probe: str
) -> None:
    result, _ = _run_control_deploy(
        tmp_path,
        readiness_exit=0,
        control_running=missing != "control",
        mcp_running=missing != "mcp",
        dotenv=dotenv,
        failed_health_match=probe,
    )

    assert result.returncode != 0
    assert "bootstrap" in result.stderr and "health check timed out" in result.stderr
