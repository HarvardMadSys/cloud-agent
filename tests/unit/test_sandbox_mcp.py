"""Sandbox MCP servers, from a saved connection to the member's CLI config."""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from dataclasses import replace
from types import SimpleNamespace

import pytest
from tests.support.model_urls import connection_url
from tests.support.owners import launch_connection

from cloud_agent.mcp import sandbox_servers
from cloud_agent.mcp.launch import LaunchPlanError, check_launch
from cloud_agent.mcp.models import (
    AuthKind,
    ConnectionConfig,
    ConnectionStatus,
    ExecutionLocation,
    LaunchSpec,
    McpConnection,
    ThreadBinding,
    Transport,
)
from cloud_agent.mcp.registry import ResolvedConnection
from cloud_agent.schemas.workers import WorkerClaimResponse
from cloud_agent_host import sandbox_mcp
from cloud_agent_host.claimed_job import ClaimedJob
from cloud_agent_host.cli_connection import ExactBaseUrl, RuntimeMCPConfig
from cloud_agent_host.container.chat_sandbox_models import MCP_RUNNER_UID_BASE, MCP_SERVICE_UID
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.launch.facets import ResidentLaunch
from cloud_agent_host.resident.resident_launch_config import resident_launch
from cloud_agent_host.resident.resident_transport import ResidentTransport, ResidentTransportFactory
from cloud_agent_host.runtimes import ClaudeCodeRuntime, PiRuntime
from cloud_agent_host.runtimes.base import AgentRuntime
from cloud_agent_host.runtimes.codex.adapter import CodexRuntime
from cloud_agent_shared.contract.manager_start import SharedResidentLaunchConfig
from cloud_agent_shared.sandbox_mcp import (
    MAX_SANDBOX_MCP_ARGS,
    MAX_SANDBOX_MCP_ENV_VALUE,
    MAX_SECRET_BYTES,
    SANDBOX_MCP_URL,
    SANDBOX_TOOLS_LIMIT_S,
    SandboxMcpServer,
    parse_sandbox_mcp_servers,
)

PLAYWRIGHT = SandboxMcpServer(
    alias="playwright",
    command="npx",
    args=("-y", "@playwright/mcp@0.0.83", "--cdp-endpoint", "${CLOUD_AGENT_BROWSER_CDP}"),
)


# -- the launch policy --------------------------------------------------------------


def _check(command, *args, env=None, cwd=None):
    check_launch(LaunchSpec(command=command, args=tuple(args), env=env or {}, cwd=cwd))


def test_a_sandbox_server_is_one_exactly_pinned_package():
    _check("npx", "-y", "@playwright/mcp@0.0.83")
    _check("uvx", "mcp-server-fetch==2025.4.7")


@pytest.mark.parametrize(
    ("command", "args", "kind"),
    [
        ("npx", ("-y", "@playwright/mcp"), "unpinned_package"),
        ("npx", ("pkg@^1.2.0",), "unpinned_package"),
        ("uvx", ("pkg>=1.0",), "unpinned_package"),
        ("node", ("server.js",), "launch_failed"),
        ("/usr/local/bin/npx", ("pkg@1.0.0",), "launch_failed"),
        ("bash", ("-c", "npx pkg@1.0.0"), "launch_failed"),
    ],
)
def test_anything_else_is_refused(command, args, kind):
    with pytest.raises(LaunchPlanError) as refused:
        _check(command, *args)
    assert refused.value.kind == kind


@pytest.mark.parametrize(
    ("command", "args"),
    [
        ("npx", ("pkg@1.2.3",)),
        ("npx", ("-y", "--prefer-offline", "@scope/pkg@1.2.3-rc.1", "--package=other", "-c", "x")),
        ("npx", ("--silent", "@_scope/pkg@1.2.3")),
        ("uvx", ("--no-build", "--python-preference", "only-managed", "pkg==1.2.3")),
        ("npx", ("-y", "--", "pkg@1.2.3", "--with", "other")),
        ("npx", ("-y", "--package", "@scope/pkg@1.2.3", "pkg-server", "--stdio")),
        ("npx", ("--registry=https://npm.example/", "pkg@1.2.3")),
        ("npx", ("--loglevel", "error", "--registry", "https://npm.example/", "pkg@1.2.3")),
        (
            "npx",
            (
                "--@scope:registry=https://npm.example/",
                "--//npm.example/:_authToken=${NPM_KEY}",
                "@scope/pkg@1.2.3",
            ),
        ),
        ("uvx", ("--python", "3.12", "pkg[cli]==1.2", "--from", "other")),
        ("uvx", ("--python=3.12", "-q", "--from", "pkg==1.2.3", "pkg-server", "--with", "x")),
        ("uvx", ("--index", "https://pypi.example/simple", "pkg==1.2.3")),
    ],
)
def test_a_runner_may_be_given_options_that_leave_the_package_as_it_is(command, args):
    """What follows the package, or its command, is the server's own."""
    _check(command, *args)


@pytest.mark.parametrize(
    ("command", "args", "option"),
    [
        ("npx", ("--package=other", "pkg@1.2.3"), "--package"),
        ("npx", ("-p", "pkg@1.2.3", "--package", "other@1.2.3", "server"), "--package"),
        ("npx", ("--call=other", "pkg@1.2.3"), "--call"),
        ("npx", ("-y", "--package", "pkg@1.2.3", "-c", "other"), "-c"),
        ("npx", ("--userconfig=/workspace/.npmrc", "pkg@1.2.3"), "--userconfig"),
        ("npx", ("--registry", "--call", "pkg@1.2.3"), "--registry"),
        ("npx", ("-yc", "pkg@1.2.3"), "-yc"),
        # npx reads each as an option with a value, and takes the next argument for it.
        ("npx", ("--no-install", "pkg@1.2.3"), "--no-install"),
        ("npx", ("--no-audit", "pkg@1.2.3"), "--no-audit"),
        ("npx", ("--no-fund", "pkg@1.2.3"), "--no-fund"),
        ("uvx", ("--from=other==1.2.3", "pkg==1.2.3"), "--from"),
        ("uvx", ("--with=other", "pkg==1.2.3"), "--with"),
        ("uvx", ("--from", "pkg==1.2.3", "--with", "other", "server"), "--with"),
        ("uvx", ("--with-requirements=/workspace/r.txt", "pkg==1.2.3"), "--with-requirements"),
        ("uvx", ("--find-links=/workspace", "pkg==1.2.3"), "--find-links"),
        ("uvx", ("-y", "pkg==1.2.3"), "-y"),
    ],
)
def test_a_runner_is_given_one_package_and_no_command_of_its_own(command, args, option):
    with pytest.raises(LaunchPlanError, match=rf"{option}\b"):
        _check(command, *args)


@pytest.mark.parametrize(
    ("command", "reference"),
    [
        ("npx", "pkg==1.2.3"),
        ("npx", "pkg@1.2"),
        ("npx", "./pkg@1.2.3"),
        ("npx", "owner/pkg@1.2.3"),
        ("npx", "github:owner/pkg@1.2.3"),
        ("npx", "git+https://git.example/pkg@1.2.3"),
        ("uvx", "pkg@1.2.3"),
        ("uvx", "pkg==1.2.3@1.2.3"),
        ("uvx", "git+https://git.example/pkg@1.2.3"),
    ],
)
def test_a_package_is_a_release_of_the_runners_registry(command, reference):
    with pytest.raises(LaunchPlanError) as refused:
        _check(command, reference)
    assert refused.value.kind == "unpinned_package"


@pytest.mark.parametrize(
    "name",
    [
        "PATH",
        "HOME",
        "LD_PRELOAD",
        "npm_config_package",
        "NPM_CONFIG_CALL",
        "npm_config_prefix",
        "UV_OVERRIDE",
        "UV_FIND_LINKS",
        "UV_CONFIG_FILE",
        "UV_ENV_FILE",
    ],
)
def test_a_launch_does_not_set_what_the_sandbox_or_the_pinned_package_decides(name):
    with pytest.raises(LaunchPlanError, match=f"cannot set {name}"):
        _check("npx", "pkg@1.2.3", env={"MODE": "fast", name: "/workspace/x"})


def test_a_launch_may_set_its_servers_and_runners_other_settings():
    names = ["npm_config_registry", "npm_config_userconfig", "npm_config_ignore_scripts", "path"]
    names += ["NODE_OPTIONS", "UV_DEFAULT_INDEX", "UV_INDEX_CORP_PASSWORD", "PYTHONPATH"]
    _check("npx", "pkg@1.2.3", env=dict.fromkeys(names, "x"))


def test_a_launch_is_no_larger_than_the_host_takes():
    values = {"MODE": "x" * MAX_SANDBOX_MCP_ENV_VALUE}
    args = ["pkg@1.2.3", *["x"] * (MAX_SANDBOX_MCP_ARGS - 1)]
    _check("npx", *args, env=values)
    SandboxMcpServer(alias="a", command="npx", args=tuple(args), env=values)
    with pytest.raises(LaunchPlanError, match="longer than the sandbox will accept"):
        _check("npx", *args, "x")
    with pytest.raises(LaunchPlanError, match="the value of MODE is longer than 4096"):
        _check("npx", "pkg@1.2.3", env={"MODE": values["MODE"] + "x"})


@pytest.mark.parametrize("arg", ["secret://KEY", "--key=${KEY}"])
def test_a_servers_own_key_is_refused_in_an_argument(arg):
    """Every process of a sandbox can read an argument; a variable of the chat may be one."""
    env = {"TOKEN": "secret://KEY", "SITE": "${SITE}"}
    _check("npx", "pkg@1.2.3", "--site=${SITE}", "${CLOUD_AGENT_BROWSER_CDP}", env=env)
    with pytest.raises(LaunchPlanError, match="the key KEY is given to a sandbox server in its"):
        _check("npx", "pkg@1.2.3", arg, env=env)


def test_npms_own_option_for_a_registrys_credential_may_name_a_key():
    option = "--//npm.example/:_authToken=${KEY}"
    _check("npx", option, "pkg@1.2.3", env={"KEY": "secret://KEY"})


@pytest.mark.parametrize("args", [(), ("-y",), ("--package", "pkg@1.2.3"), ("--package",)])
def test_a_runner_needs_a_package_and_a_command_of_one_that_an_option_names(args):
    with pytest.raises(LaunchPlanError, match="needs a package"):
        _check("npx", *args)


def test_a_sandbox_server_takes_keys_but_no_working_directory():
    _check("npx", "pkg@1.0.0", env={"TOKEN": "secret://TOKEN", "HOME_URL": "${SITE}"})
    with pytest.raises(LaunchPlanError):
        _check("npx", "pkg@1.0.0", cwd="/workspace")


@pytest.mark.parametrize("template", sandbox_servers.TEMPLATES, ids=lambda t: t["name"])
def test_each_sandbox_template_passes_the_policy_it_is_held_to(template):
    assert template["location"] == ExecutionLocation.SANDBOX.value
    assert template["auth_kind"] == AuthKind.NONE.value
    _check(template["launch"]["command"], *template["launch"]["args"])
    assert "${CLOUD_AGENT_BROWSER_CDP}" in template["launch"]["args"]


def test_a_program_has_no_sign_in_only_environment_values():
    sandbox = ExecutionLocation.SANDBOX
    assert sandbox_servers.refusal(sandbox, AuthKind.NONE) is None
    assert sandbox_servers.refusal(sandbox, "none") is None
    assert "environment values" in sandbox_servers.refusal(sandbox, AuthKind.STATIC)
    assert sandbox_servers.refusal(sandbox, AuthKind.OAUTH)
    assert sandbox_servers.refusal(ExecutionLocation.REMOTE, AuthKind.STATIC) is None


# -- what a claim carries -------------------------------------------------------------


def _resolved(location, *, launch=None, url=None, status=ConnectionStatus.ACTIVE, error=None):
    transport = (
        Transport.STDIO if location is not ExecutionLocation.REMOTE else Transport.STREAMABLE_HTTP
    )
    connection = McpConnection(
        connection_id="7",
        user_id="u",
        label="x",
        config=ConnectionConfig(transport=transport, location=location, url=url, launch=launch),
        status=status,
    )
    return ResolvedConnection(connection=connection, error=error)


def _binding(alias, *, enabled=True):
    return ThreadBinding(
        thread_id="t",
        connection_id="7",
        alias=alias,
        config_revision=1,
        authorization_epoch=1,
        capability_revision=1,
        enabled=enabled,
    )


def test_a_claim_sends_sandbox_servers_to_the_host_and_the_rest_to_the_relay():
    pinned = LaunchSpec(command="npx", args=("-y", "@playwright/mcp@0.0.83"))
    stale = LaunchSpec(command="npx", args=("-y", "@playwright/mcp@latest"))
    bindings = [
        (_resolved(ExecutionLocation.REMOTE, url="https://example.com/mcp"), _binding("github")),
        (_resolved(ExecutionLocation.SANDBOX, launch=pinned), _binding("browser")),
        (_resolved(ExecutionLocation.SANDBOX, launch=pinned), _binding("off", enabled=False)),
        (_resolved(ExecutionLocation.SANDBOX, launch=stale), _binding("stale")),
        (
            _resolved(ExecutionLocation.SANDBOX, launch=pinned, status=ConnectionStatus.ERROR),
            _binding("failing"),
        ),
    ]

    aliases, servers = sandbox_servers.split_bindings(bindings)

    assert aliases == ["github"]
    assert [server.alias for server in servers] == ["browser"]
    assert servers[0].args == ("-y", "@playwright/mcp@0.0.83")


def test_the_claim_schema_and_the_host_agree_on_the_servers():
    wire = [PLAYWRIGHT.model_dump(mode="json")]
    field = WorkerClaimResponse.model_fields["sandbox_mcp_servers"]
    assert field.default_factory() == []
    assert parse_sandbox_mcp_servers(wire) == (PLAYWRIGHT,)
    assert parse_sandbox_mcp_servers([]) == ()
    with pytest.raises(ValueError):
        parse_sandbox_mcp_servers(None)
    with pytest.raises(ValueError):
        parse_sandbox_mcp_servers([*wire, *wire])
    # A key is named in ``env`` and carried, by the claim alone, in ``secret_env``.
    keyed = {**wire[0], "env": {"T": "secret://T"}, "secret_env": {"T": "v"}}
    assert parse_sandbox_mcp_servers([keyed])[0].secret_env == {"T": "v"}
    with pytest.raises(ValueError):
        parse_sandbox_mcp_servers([{**wire[0], "env": {"T": "secret://T"}}])
    with pytest.raises(ValueError):
        parse_sandbox_mcp_servers([{**wire[0], "secret_env": {"T": "v"}}])
    with pytest.raises(ValueError):
        parse_sandbox_mcp_servers([{**wire[0], "command": "bash"}])
    assert hasattr(ClaimedJob, "__dataclass_fields__")
    assert "sandbox_mcp_servers" in ClaimedJob.__dataclass_fields__


def test_a_shared_launch_carries_the_servers_only_with_mcp():
    base = {
        "runtime_id": "claude-code",
        "model": "m",
        "slot_id": 1,
        **launch_connection("claude-code"),
        "sandbox_mcp_servers": [PLAYWRIGHT.model_dump(mode="json")],
    }
    with_mcp = resident_launch("t", SharedResidentLaunchConfig(**base, mcp_server_ids=["memory"]))
    without = resident_launch("t", SharedResidentLaunchConfig(**base))
    assert with_mcp.sandbox_mcp_servers == (PLAYWRIGHT,)
    assert without.sandbox_mcp_servers == ()


# -- the host's admission ----------------------------------------------------------------


class _Manager:
    def __init__(self, fail_at=None, status=1, error=None):
        self.backend = SimpleNamespace(gid=10001)
        self.fail_at = fail_at
        self.status = status
        self.error = error
        self.calls = []
        self.installed_after = None

    def install_program(self):
        self.installed_after = [argv for argv, _kwargs in self.calls]
        if self.fail_at == "install":
            raise SandboxError("could not install the sandbox MCP program")

    def exec_capture(self, spec, argv, **kwargs):
        self.calls.append((argv[1:], kwargs))
        if self.fail_at is not None and argv[1] == self.fail_at:
            if self.error is not None:
                raise self.error
            return subprocess.CompletedProcess(argv, self.status, b"", b"refused")
        return subprocess.CompletedProcess(argv, 0, b"", b"")


@pytest.fixture(autouse=True)
def _fresh_host(monkeypatch):
    monkeypatch.setattr(sandbox_mcp, "_known_clean", set())
    monkeypatch.setattr(
        sandbox_mcp, "install_sandbox_mcp_once", lambda commands, _spec: commands.install_program()
    )


def _spec(name="chat-1"):
    return SimpleNamespace(container_name=name, sandbox_id=f"sandbox-{name}")


def _steps(manager):
    return [(argv, kwargs["user_uid"]) for argv, kwargs in manager.calls]


def test_the_host_remembers_whose_credential_it_admitted(monkeypatch):
    """A failure the runner journals under a digest is that member's, whoever has the slot now."""
    from cloud_agent_host.sandbox_incidents import MemberCredentials

    members = MemberCredentials()
    monkeypatch.setattr(sandbox_mcp, "MEMBER_CREDENTIALS", members)
    digest = hashlib.sha256(b"cred").hexdigest()

    sandbox_mcp.admit_sandbox_mcp(
        _Manager(), _spec(), slot_id=2, credential="cred", servers=(PLAYWRIGHT,), thread_id="t-1"
    )
    assert members.thread("sandbox-chat-1", digest) == "t-1"
    assert members.slots("sandbox-chat-1") == {2}
    # A revoke admits nobody, and a launch with no thread names nobody.
    sandbox_mcp.admit_sandbox_mcp(_Manager(), _spec("other"), slot_id=0, credential="c", servers=())
    sandbox_mcp.admit_sandbox_mcp(
        _Manager(), _spec("third"), slot_id=0, credential="c", servers=(PLAYWRIGHT,)
    )
    assert members.slots("sandbox-other") == set() and members.slots("sandbox-third") == set()


def test_the_host_admits_as_root_then_starts_the_gateway_then_the_slots_runner():
    manager = _Manager()

    assert sandbox_mcp.admit_sandbox_mcp(
        manager, _spec(), slot_id=2, credential="cred", servers=(PLAYWRIGHT,)
    )

    assert _steps(manager) == [
        (["admit", "2"], 0),
        # The gateway holds the fixed address before any server can start.
        (["service", "start"], MCP_SERVICE_UID),
        (["runner", "start", "2"], MCP_RUNNER_UID_BASE + 2),
    ]
    # The gateway and the runner are this host's program, whatever the container's image holds.
    assert manager.installed_after == [["admit", "2"]]
    admit_kwargs = manager.calls[0][1]
    assert admit_kwargs["user_gid"] == 0
    assert json.loads(admit_kwargs["input_bytes"]) == {
        "token_sha256": hashlib.sha256(b"cred").hexdigest(),
        "servers": [PLAYWRIGHT.admission()],
    }
    assert b"cred" not in admit_kwargs["input_bytes"]
    assert json.loads(manager.calls[2][1]["input_bytes"]) == {"secrets": {"playwright": {}}}


def test_a_programs_keys_reach_its_runner_and_never_the_admission():
    """Every slot can read the admission; only the slot's runner gets a value."""
    keyed = SandboxMcpServer(
        alias="search",
        command="uvx",
        args=("search-mcp==1.0.0", "--site", "${SITE_URL}"),
        env={"API_KEY": "secret://API_KEY", "REGION": "${REGION}"},
        secret_env={"API_KEY": "sealed-key"},
    )
    manager = _Manager()

    assert sandbox_mcp.admit_sandbox_mcp(
        manager,
        _spec(),
        slot_id=1,
        credential="cred",
        servers=(keyed,),
        environment={"SITE_URL": "https://a.example", "REGION": "eu", "OTHER": "unrelated"},
        mcp_base_url="https://cp.example/v1",
    )

    admission = manager.calls[0][1]["input_bytes"]
    assert b"sealed-key" not in admission and b"https://a.example" not in admission
    assert json.loads(admission)["report_url"] == "https://cp.example/v1/agent/mcp"
    assert json.loads(admission)["servers"][0]["env"] == {
        "API_KEY": "secret://API_KEY",
        "REGION": "${REGION}",
    }
    assert manager.calls[1][1]["input_bytes"] is None  # the gateway gets nothing
    assert json.loads(manager.calls[2][1]["input_bytes"]) == {
        "secrets": {
            "search": {"API_KEY": "sealed-key", "REGION": "eu", "SITE_URL": "https://a.example"}
        }
    }
    assert "sealed-key" not in repr(keyed)


def test_a_slot_known_clean_costs_no_exec_until_it_is_admitted_again():
    # A fresh (or restarted) host revokes a slot it does not know to be clean:
    # Codex's P2 was a restarted host that forgot what it admitted and skipped it.
    manager = _Manager()
    sandbox_mcp.admit_sandbox_mcp(manager, _spec(), slot_id=0, credential="c", servers=())
    sandbox_mcp.admit_sandbox_mcp(manager, _spec(), slot_id=0, credential="c", servers=())
    assert len(manager.calls) == 1  # revoked once, then known clean
    assert manager.installed_after is None  # nothing is about to run

    sandbox_mcp.admit_sandbox_mcp(
        manager, _spec(), slot_id=0, credential="c", servers=(PLAYWRIGHT,)
    )
    manager.calls.clear()
    assert not sandbox_mcp.admit_sandbox_mcp(
        manager, _spec(), slot_id=0, credential="c", servers=()
    )
    assert _steps(manager) == [(["admit", "0"], 0)]
    assert json.loads(manager.calls[0][1]["input_bytes"])["servers"] == []


def test_a_failed_revoke_is_tried_again_at_the_next_launch():
    manager = _Manager(fail_at="admit")
    sandbox_mcp.admit_sandbox_mcp(manager, _spec(), slot_id=0, credential="c", servers=())
    sandbox_mcp.admit_sandbox_mcp(manager, _spec(), slot_id=0, credential="c", servers=())
    assert len(manager.calls) == 2


@pytest.mark.parametrize(
    ("manager", "logged"),
    [
        (_Manager(fail_at="admit"), "admission failed (status 1): refused"),
        (_Manager(fail_at="install"), "program failed: could not install the sandbox MCP program"),
        (_Manager(fail_at="runner"), "server runner failed (status 1): refused"),
        (_Manager(fail_at="admit", error=SandboxError("exec failed")), "exec failed"),
    ],
)
def test_an_admission_that_fails_never_blocks_the_member(manager, logged, caplog):
    with caplog.at_level(logging.WARNING):
        assert not sandbox_mcp.admit_sandbox_mcp(
            manager, _spec(), slot_id=0, credential="c", servers=(PLAYWRIGHT,)
        )
    assert logged in caplog.text


@pytest.mark.parametrize("step", ["install", "service", "runner"])
def test_an_admission_whose_servers_do_not_start_is_taken_back(step):
    """A runner that was already up started them, without this launch's keys."""
    manager = _Manager(fail_at=step)
    assert not sandbox_mcp.admit_sandbox_mcp(
        manager, _spec(), slot_id=2, credential="cred", servers=(PLAYWRIGHT,)
    )
    assert _steps(manager)[-1] == (["admit", "2"], 0)
    assert json.loads(manager.calls[-1][1]["input_bytes"])["servers"] == []


def test_servers_without_an_mcp_credential_are_revoked_not_admitted(caplog):
    manager = _Manager()
    with caplog.at_level(logging.WARNING):
        assert not sandbox_mcp.admit_sandbox_mcp(
            manager, _spec(), slot_id=0, credential="", servers=(PLAYWRIGHT,)
        )
    assert "need an MCP credential" in caplog.text
    assert _steps(manager) == [(["admit", "0"], 0)]
    assert json.loads(manager.calls[0][1]["input_bytes"])["servers"] == []


# -- the member's CLI -----------------------------------------------------------------------


def _launch(runtime_id="claude-code", **changes):
    return replace(
        ResidentLaunch(
            thread_id="athr",
            runtime_id=runtime_id,
            runtime_version=None,
            native_session_id=None,
            model="m",
            reasoning_effort=None,
            credential="grant",
            mcp_server_ids=("memory",),
            mcp_base_url="http://relay:18093",
            mcp_credential="mcp-cred",
            **launch_connection(runtime_id),
        ),
        **changes,
    )


def test_a_changed_server_list_restarts_the_member():
    held = ResidentTransport.__new__(ResidentTransport)
    held.launch = _launch(sandbox_mcp_servers=(PLAYWRIGHT,))
    assert "mcp" not in held.incompatible_fields(_launch(sandbox_mcp_servers=(PLAYWRIGHT,)))
    assert "mcp" in held.incompatible_fields(_launch())
    pinned_again = PLAYWRIGHT.model_copy(update={"args": ("-y", "@playwright/mcp@0.0.84")})
    assert "mcp" in held.incompatible_fields(_launch(sandbox_mcp_servers=(pinned_again,)))


@pytest.mark.parametrize(
    ("servers", "served"), [((), True), ((PLAYWRIGHT,), False), ((PLAYWRIGHT,), True)]
)
def test_the_cli_is_told_of_the_gateway_only_with_servers_it_serves(servers, served):
    """Only a launch whose servers this host admitted, behind a started gateway, is told."""
    manager = SimpleNamespace(backend=SimpleNamespace(gid=10001, base_env=dict))
    spec = SimpleNamespace(container_name="c", runtime_id="claude-code", sandbox_id="asbx_1")
    context = ResidentTransportFactory(manager)._launch_context(
        spec, _launch(sandbox_mcp_servers=servers), credential="grant", sandbox_served=served
    )

    told = bool(servers) and served
    assert context.mcp_config.sandbox is told
    endpoints = AgentRuntime.relay_urls(context.mcp_config)
    assert ("sandbox" in endpoints) is told
    if told:
        assert endpoints["sandbox"] == SANDBOX_MCP_URL


def test_every_dialect_reaches_the_gateway_with_the_relays_one_header():
    config = RuntimeMCPConfig(
        server_ids=("memory",), base_url="http://relay:1", credential="c", sandbox=True
    )

    claude = ClaudeCodeRuntime._mcp_endpoints(config)
    assert claude["sandbox"]["url"] == SANDBOX_MCP_URL
    assert claude["sandbox"]["headers"] == claude["session"]["headers"]

    codex = CodexRuntime()._mcp_args(config)
    assert codex[0] == "-c"
    assert (
        f'sandbox = {{ url = "{SANDBOX_MCP_URL}", bearer_token_env_var = "AGENT_MCP_TOKEN", required = false, startup_timeout_sec = 180'
        in codex[1]
    )
    assert "session = {" in codex[1] and "required = true, startup_timeout_sec = 30" in codex[1]

    env = PiRuntime()._wrapper_env(ExactBaseUrl("https://gw.example/v1"), "key", config)
    assert json.loads(env["AGENT_MCP_SERVERS"])["sandbox"] == SANDBOX_MCP_URL


@pytest.mark.parametrize("sandbox", [False, True])
def test_claude_code_waits_for_the_gateway_only_with_sandbox_servers(sandbox):
    """It gave up on the tool list after 30 s and had no sandbox tools until it restarted.

    Its limit is one for every server, so a run without them keeps the CLI's own.
    """
    _, env = ClaudeCodeRuntime().prepare_live(
        workdir="/tmp/x",
        model="glm-5.1",
        model_base_url=connection_url("claude-code"),
        credential="key",
        mcp_config=RuntimeMCPConfig(
            server_ids=("memory",), base_url="http://relay:1", credential="c", sandbox=sandbox
        ),
    )
    assert env.get("MCP_TIMEOUT") == (str(SANDBOX_TOOLS_LIMIT_S * 1000) if sandbox else None)


# -- a program's keys, and package extras --------------------------------------------


@pytest.mark.parametrize(
    "args",
    [
        ("mcp-server-git[cli]==1.2.3",),
        ("--from", "mcp-server-git[cli,http]==1.2.3", "mcp-git"),
    ],
)
def test_a_pinned_package_may_name_its_extras(args):
    _check("uvx", *args)


def test_a_claim_carries_a_programs_keys_opened_and_only_its_own(monkeypatch):
    from cloud_agent.mcp.registry import mcp_cipher

    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "sandbox-mcp-test-key")
    cipher = mcp_cipher()
    launch = replace(
        LaunchSpec(command="npx", args=("-y", "search-mcp@1.0.0"), env={"KEY": "secret://KEY"}),
        sealed_env={"KEY": cipher.encrypt("the-key"), "UNUSED": cipher.encrypt("other")},
    )
    server = sandbox_servers.sandbox_mcp_server(
        _resolved(ExecutionLocation.SANDBOX, launch=launch).connection, "search"
    )
    assert server is not None
    assert server.secret_env == {"KEY": "the-key"}
    assert "the-key" not in json.dumps(server.admission())

    # A key named but never stored leaves the program out, rather than empty.
    missing = replace(launch, sealed_env={})
    assert (
        sandbox_servers.sandbox_mcp_server(
            _resolved(ExecutionLocation.SANDBOX, launch=missing).connection, "search"
        )
        is None
    )


def test_a_refused_programs_log_line_gives_the_reason_and_no_key(monkeypatch, caplog):
    from cloud_agent.mcp.registry import mcp_cipher

    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "sandbox-mcp-test-key")
    keys = {"LONG_KEY": "x" * (MAX_SECRET_BYTES + 1), "OTHER_KEY": "made-up-value"}
    launch = LaunchSpec(
        command="npx",
        args=("-y", "search-mcp@1.0.0"),
        env={name: f"secret://{name}" for name in keys},
        sealed_env={name: mcp_cipher().encrypt(value) for name, value in keys.items()},
    )
    connection = _resolved(ExecutionLocation.SANDBOX, launch=launch).connection
    with caplog.at_level(logging.WARNING):
        assert sandbox_servers.sandbox_mcp_server(connection, "search") is None

    [refused] = caplog.records
    assert refused.connection_id == "7"
    assert "the value of LONG_KEY is too long" in refused.detail
    assert "made-up-value" not in refused.detail
