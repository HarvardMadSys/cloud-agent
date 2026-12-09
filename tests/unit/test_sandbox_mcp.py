"""Sandbox MCP servers, from a saved connection to the member's CLI config."""

from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.support.owners import launch_connection
from tests.unit.test_deploy_config import _MCP_WRAPPERS, _run_mcp_wrapper

from cloud_agent.mcp import sandbox_servers
from cloud_agent.mcp.launch import LaunchPlanError, build_launch_plan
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
from cloud_agent_host import resident_transport, sandbox_mcp
from cloud_agent_host.claimed_job import ClaimedJob
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import MCP_RUNNER_UID_BASE, MCP_SERVICE_UID
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.launch import inference as inference_facet
from cloud_agent_host.resident_launch_config import SharedResidentLaunchConfig, resident_launch
from cloud_agent_host.resident_transport import (
    ResidentLaunch,
    ResidentTransport,
    ResidentTransportFactory,
)
from cloud_agent_host.runtimes.base import AgentRuntime, RuntimeMCPConfig
from cloud_agent_host.runtimes.claude import member as claude_member
from cloud_agent_host.runtimes.claude.adapter import ClaudeCodeRuntime
from cloud_agent_host.runtimes.codex.adapter import CodexRuntime
from cloud_agent_shared.sandbox_mcp import (
    SANDBOX_MCP_TOKEN_PREFIX,
    SANDBOX_MCP_URL,
    SandboxMcpServer,
    parse_sandbox_mcp_servers,
)

PLAYWRIGHT = SandboxMcpServer(
    alias="playwright",
    command="npx",
    args=("-y", "@playwright/mcp@0.0.83", "--cdp-endpoint", "${CLOUD_AGENT_BROWSER_CDP}"),
)


# -- the launch policy --------------------------------------------------------------


def _plan(command, *args, env=None, cwd=None):
    spec = LaunchSpec(command=command, args=tuple(args), env=env or {}, cwd=cwd)
    return build_launch_plan(spec, connection_id="c", location=ExecutionLocation.SANDBOX)


def test_a_sandbox_server_is_one_exactly_pinned_package():
    assert _plan("npx", "-y", "@playwright/mcp@0.0.83").install.version == "0.0.83"
    assert _plan("uvx", "mcp-server-fetch==2025.4.7").install.package == "mcp-server-fetch"


@pytest.mark.parametrize(
    ("command", "args", "kind"),
    [
        ("npx", ("-y", "@playwright/mcp"), "unpinned_package"),
        ("npx", ("-y", "@playwright/mcp@latest"), "unpinned_package"),
        ("npx", ("pkg@^1.2.0",), "unpinned_package"),
        ("uvx", ("pkg>=1.0",), "unpinned_package"),
        ("node", ("server.js",), "launch_failed"),
        ("/usr/local/bin/npx", ("pkg@1.0.0",), "launch_failed"),
        ("bash", ("-c", "npx pkg@1.0.0"), "launch_failed"),
    ],
)
def test_anything_else_is_refused(command, args, kind):
    with pytest.raises(LaunchPlanError) as refused:
        _plan(command, *args)
    assert refused.value.kind == kind


def test_a_sandbox_server_takes_keys_but_no_working_directory():
    keyed = _plan("npx", "pkg@1.0.0", env={"TOKEN": "secret://TOKEN", "HOME_URL": "${SITE}"})
    assert keyed.env == {"TOKEN": "secret://TOKEN", "HOME_URL": "${SITE}"}
    with pytest.raises(LaunchPlanError):
        _plan("npx", "pkg@1.0.0", cwd="/workspace")
    assert _plan("npx", "pkg@1.0.0", env={"MODE": "plain"}).env == {"MODE": "plain"}


@pytest.mark.parametrize("template", sandbox_servers.TEMPLATES, ids=lambda t: t["name"])
def test_each_sandbox_template_passes_the_policy_it_is_held_to(template):
    assert template["location"] == ExecutionLocation.SANDBOX.value
    assert template["auth_kind"] == AuthKind.NONE.value
    plan = _plan(template["launch"]["command"], *template["launch"]["args"])
    assert plan.install is not None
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

    def exec_capture(self, spec, argv, **kwargs):
        self.calls.append((argv[1:], kwargs))
        if self.fail_at is not None and argv[1] == self.fail_at:
            if self.error is not None:
                raise self.error
            return subprocess.CompletedProcess(argv, self.status, b"", b"refused")
        return subprocess.CompletedProcess(argv, 0, b"", b"")


@pytest.fixture(autouse=True)
def _fresh_host(monkeypatch):
    """A host that has just started: it knows no slot to be clean."""
    monkeypatch.setattr(sandbox_mcp, "_known_clean", set())


def _spec(name="chat-1"):
    return SimpleNamespace(container_name=name, sandbox_id=f"sandbox-{name}")


def _steps(manager):
    return [(argv, kwargs["user_uid"]) for argv, kwargs in manager.calls]


def test_the_host_remembers_whose_credential_it_admitted(monkeypatch):
    """A failure the runner journals under a digest is that member's, whoever has the slot now."""
    from cloud_agent_host.sandbox_incidents import MemberCredentials

    members = MemberCredentials()
    monkeypatch.setattr(sandbox_mcp, "MEMBER_CREDENTIALS", members)
    # The digest the admission names, and the runner journals: the gateway token's.
    digest = hashlib.sha256(sandbox_mcp.gateway_token("cred").encode()).hexdigest()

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

    token = sandbox_mcp.admit_sandbox_mcp(
        manager, _spec(), slot_id=2, credential="cred", servers=(PLAYWRIGHT,)
    )

    # What the CLI opens the gateway with: the gateway's own token, not the credential.
    assert token == sandbox_mcp.gateway_token("cred")
    assert token.startswith(SANDBOX_MCP_TOKEN_PREFIX) and token != "cred"
    assert _steps(manager) == [
        (["admit", "2"], 0),
        # The gateway holds its address before any server can start, and is
        # handed the relay credential it reports with, on stdin.
        (["service", "start", "2"], MCP_SERVICE_UID),
        (["runner", "start", "2"], MCP_RUNNER_UID_BASE + 2),
    ]
    digest = hashlib.sha256(token.encode()).hexdigest()
    admit_kwargs = manager.calls[0][1]
    assert admit_kwargs["user_gid"] == 0
    assert json.loads(admit_kwargs["input_bytes"]) == {
        "token_sha256": digest,
        "servers": [PLAYWRIGHT.admission()],
    }
    assert b"cred" not in admit_kwargs["input_bytes"]
    # The gateway alone gets the relay credential, bound to the admission it
    # reports that slot's tools for, on stdin.
    assert json.loads(manager.calls[1][1]["input_bytes"]) == {
        "token_sha256": digest,
        "credential": "cred",
    }
    assert json.loads(manager.calls[2][1]["input_bytes"]) == {"secrets": {"playwright": {}}}


def test_a_gateway_token_is_the_gateways_alone():
    """Derived, so the turn masks it too; one-way, so it gives away no relay credential."""
    token = sandbox_mcp.gateway_token("amr.residency-credential")
    assert token == sandbox_mcp.gateway_token("amr.residency-credential")
    assert token != sandbox_mcp.gateway_token("amr.another-residency")
    assert token.startswith(SANDBOX_MCP_TOKEN_PREFIX) and len(token) == 68
    assert sandbox_mcp.gateway_token("") == ""
    # An admission names a gateway token's digest, never a relay credential's.
    with pytest.raises(ValueError, match="never a relay credential"):
        sandbox_mcp.admission("amr.residency-credential", (PLAYWRIGHT,))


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
    # The gateway gets the relay credential it reports with, and no key.
    assert set(json.loads(manager.calls[1][1]["input_bytes"])) == {"token_sha256", "credential"}
    assert b"sealed-key" not in manager.calls[1][1]["input_bytes"]
    assert json.loads(manager.calls[2][1]["input_bytes"]) == {
        "secrets": {
            "search": {"API_KEY": "sealed-key", "REGION": "eu", "SITE_URL": "https://a.example"}
        }
    }
    assert "sealed-key" not in repr(keyed)


def test_turning_servers_off_revokes_even_after_the_host_restarts(monkeypatch):
    """Codex's P2: a restarted host forgot what it admitted and skipped the revoke."""
    manager = _Manager()
    sandbox_mcp.admit_sandbox_mcp(
        manager, _spec(), slot_id=0, credential="c", servers=(PLAYWRIGHT,)
    )
    monkeypatch.setattr(sandbox_mcp, "_known_clean", set())  # the host restarts
    manager.calls.clear()

    assert not sandbox_mcp.admit_sandbox_mcp(
        manager, _spec(), slot_id=0, credential="c", servers=()
    )

    [(argv, uid)] = _steps(manager)
    assert (argv, uid) == (["admit", "0"], 0)
    assert json.loads(manager.calls[0][1]["input_bytes"])["servers"] == []


def test_a_slot_known_clean_costs_no_exec_until_it_is_admitted_again():
    manager = _Manager()
    sandbox_mcp.admit_sandbox_mcp(manager, _spec(), slot_id=0, credential="c", servers=())
    sandbox_mcp.admit_sandbox_mcp(manager, _spec(), slot_id=0, credential="c", servers=())
    assert len(manager.calls) == 1  # revoked once, then known clean

    sandbox_mcp.admit_sandbox_mcp(
        manager, _spec(), slot_id=0, credential="c", servers=(PLAYWRIGHT,)
    )
    manager.calls.clear()
    sandbox_mcp.admit_sandbox_mcp(manager, _spec(), slot_id=0, credential="c", servers=())
    assert _steps(manager) == [(["admit", "0"], 0)]


def test_a_failed_revoke_is_tried_again_at_the_next_launch():
    manager = _Manager(fail_at="admit")
    sandbox_mcp.admit_sandbox_mcp(manager, _spec(), slot_id=0, credential="c", servers=())
    sandbox_mcp.admit_sandbox_mcp(manager, _spec(), slot_id=0, credential="c", servers=())
    assert len(manager.calls) == 2


@pytest.mark.parametrize(
    ("manager", "logged"),
    [
        (_Manager(fail_at="admit"), "admission failed (status 1): refused"),
        (_Manager(fail_at="service"), "gateway failed (status 1): refused"),
        (_Manager(fail_at="runner"), "server runner failed (status 1): refused"),
        (_Manager(fail_at="admit", error=SandboxError("exec failed")), "exec failed"),
    ],
)
def test_an_admission_that_fails_never_blocks_the_member(manager, logged, caplog):
    with caplog.at_level(logging.WARNING):
        token = sandbox_mcp.admit_sandbox_mcp(
            manager, _spec(), slot_id=0, credential="c", servers=(PLAYWRIGHT,)
        )
    # No token: the CLI is not told of the gateway.
    assert token == ""
    assert logged in caplog.text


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


@pytest.mark.parametrize("token", ["", "asm.gateway-token"])
def test_the_cli_is_told_of_the_gateway_only_with_the_token_its_admission_returned(token):
    manager = SimpleNamespace(backend=SimpleNamespace(gid=10001, base_env=dict))
    spec = SimpleNamespace(container_name="c", runtime_id="claude-code")
    factory = ResidentTransportFactory(manager)
    context = factory._launch_context(
        spec,
        _launch(sandbox_mcp_servers=(PLAYWRIGHT,)),
        credential="grant",
        sandbox_mcp_token=token,
    )

    assert context.mcp_config.sandbox is bool(token)
    assert context.mcp_config.sandbox_credential == token
    endpoints = AgentRuntime.relay_urls(context.mcp_config)
    assert ("sandbox" in endpoints) is bool(token)
    if token:
        assert endpoints["sandbox"] == SANDBOX_MCP_URL
    # A launch without tools has no relay to reach, and is told of no gateway either.
    without_tools = factory._launch_context(
        spec,
        _launch(mcp_server_ids=(), sandbox_mcp_servers=(PLAYWRIGHT,)),
        credential="grant",
        sandbox_mcp_token=token,
    )
    assert not without_tools.mcp_config.sandbox


class _Sandbox(_Manager):
    """A sandbox a member's launch opens in, whose gateway step ``fail_at`` fails."""

    def __init__(self, fail_at=None):
        super().__init__(fail_at)
        self.backend = SimpleNamespace(gid=10001, base_env=dict)
        self.spawned = []

    def exec_capture(self, spec, argv, **kwargs):
        if argv[0] != sandbox_mcp.GATEWAY:  # the browser service, which starts
            return subprocess.CompletedProcess(argv, 0, b"", b"")
        return super().exec_capture(spec, argv, **kwargs)

    def spawn(self, _spec, argv, **_kwargs):
        self.spawned.append(argv)
        return SimpleNamespace()

    def reap_member_processes(self, *_args, **_kwargs):
        return None

    def await_member_launch(self, *_args, **_kwargs):
        return None

    def ensure_mcp_helpers(self, *_args):
        return None


@pytest.mark.parametrize("fail_at", [None, "admit", "service", "runner"])
def test_the_cli_reaches_the_gateway_only_once_this_launch_started_it(monkeypatch, caplog, fail_at):
    """SBX-1: a failed gateway start was ignored, so the CLI sent its credential to a squatter.

    A member that listens on the gateway's loopback port first makes the
    gateway's start fail. The CLI was told of the gateway all the same, and
    sent its relay credential, which also opens the relay, to that member.
    Now a failed step leaves the CLI without the ``sandbox`` server, the
    member still starts, and what the CLI sends the gateway is a token for
    it alone.
    """
    sandbox = _Sandbox(fail_at)
    contexts = []
    monkeypatch.setattr(claude_member, "prepare_member_state", lambda *_args: None)
    monkeypatch.setattr(inference_facet, "install_compat_helper", lambda *_args: None)

    def launch_live(context):
        contexts.append(context)
        return SimpleNamespace(
            ensure_started=lambda **_kwargs: context.spawn_live(["claude"], {}),
            process_alive=lambda: True,
        )

    monkeypatch.setattr(
        resident_transport, "get_driver", lambda _runtime: SimpleNamespace(launch_live=launch_live)
    )
    spec = ChatSandboxSpec(
        thread_id="athr",
        sandbox_id="asbx",
        generation=1,
        runtime_id="claude-code",
        resident_slot_capacity=4,
    )

    with caplog.at_level(logging.WARNING):
        ResidentTransportFactory(sandbox).open(spec, _launch(sandbox_mcp_servers=(PLAYWRIGHT,)))

    # The member's CLI starts either way (behind its request meter, on a direct plan).
    assert [argv[-1] for argv in sandbox.spawned] == ["claude"]
    [context] = contexts
    config = context.mcp_config
    endpoints = AgentRuntime._mcp_endpoints(config)
    tokens = AgentRuntime.mcp_tokens(config)
    assert tokens["AGENT_MCP_TOKEN"] == "mcp-cred"
    if fail_at is None:
        assert endpoints["sandbox"]["url"] == SANDBOX_MCP_URL
        assert endpoints["sandbox"]["headers"] == {
            "Authorization": "Bearer ${AGENT_MCP_SANDBOX_TOKEN}"
        }
        assert tokens["AGENT_MCP_SANDBOX_TOKEN"] == sandbox_mcp.gateway_token("mcp-cred")
    else:
        assert "sandbox" not in endpoints and set(endpoints) == {"session"}
        assert tokens["AGENT_MCP_SANDBOX_TOKEN"] == ""
        assert "its CLI starts without the sandbox server" in caplog.text
    # The relay's credential reaches the relay's entry alone.
    assert "mcp-cred" not in json.dumps(endpoints)
    assert tokens["AGENT_MCP_SANDBOX_TOKEN"] != "mcp-cred"


def test_every_dialect_reaches_the_gateway_with_its_own_token_never_the_relays():
    config = RuntimeMCPConfig(
        server_ids=("memory",),
        base_url="http://relay:1",
        credential="relay-credential",
        sandbox_credential="asm.gateway-token",
    )
    assert "asm.gateway-token" not in repr(config)

    claude = AgentRuntime._mcp_endpoints(config)
    assert claude["sandbox"]["url"] == SANDBOX_MCP_URL
    assert claude["sandbox"]["headers"] == {"Authorization": "Bearer ${AGENT_MCP_SANDBOX_TOKEN}"}
    assert claude["session"]["headers"] == {"Authorization": "Bearer ${AGENT_MCP_TOKEN}"}
    _argv, claude_env = ClaudeCodeRuntime().prepare_live(
        workdir="/workspace",
        model="m",
        model_base_url="http://gateway:1",
        credential="inference",
        mcp_config=config,
    )
    assert claude_env["AGENT_MCP_TOKEN"] == "relay-credential"
    assert claude_env["AGENT_MCP_SANDBOX_TOKEN"] == "asm.gateway-token"

    codex = CodexRuntime()._mcp_args(config)
    assert codex[0] == "-c"
    assert (
        f'sandbox = {{ url = "{SANDBOX_MCP_URL}", bearer_token_env_var = "AGENT_MCP_SANDBOX_TOKEN", required = false, startup_timeout_sec = 180'
        in codex[1]
    )
    assert (
        'bearer_token_env_var = "AGENT_MCP_TOKEN", required = true, startup_timeout_sec = 30'
        in codex[1]
    )
    _argv, codex_env = CodexRuntime().prepare_live(
        workdir="/workspace",
        model="m",
        model_base_url="http://gateway:1",
        credential="inference",
        mcp_config=config,
    )
    assert codex_env["AGENT_MCP_SANDBOX_TOKEN"] == "asm.gateway-token"
    assert codex_env["AGENT_MCP_TOKEN"] == "relay-credential"

    env: dict[str, str] = {}
    AgentRuntime._wrapper_mcp_env(CodexRuntime(), config, env=env)
    assert json.loads(env["AGENT_MCP_SERVERS"])["sandbox"] == SANDBOX_MCP_URL
    assert env["AGENT_MCP_SANDBOX_TOKEN"] == "asm.gateway-token"
    assert env["AGENT_MCP_TOKEN"] == "relay-credential"

    # Without the gateway's token, no dialect is told of it, and the variable is empty.
    plain = RuntimeMCPConfig(server_ids=("memory",), base_url="http://relay:1", credential="c")
    assert "sandbox" not in AgentRuntime._mcp_endpoints(plain)
    assert "sandbox = {" not in CodexRuntime()._mcp_args(plain)[1]
    env = {}
    AgentRuntime._wrapper_mcp_env(CodexRuntime(), plain, env=env)
    assert "sandbox" not in json.loads(env["AGENT_MCP_SERVERS"])
    assert env["AGENT_MCP_SANDBOX_TOKEN"] == ""


#: What the host sets for a wrapper told of the gateway (AgentRuntime._wrapper_mcp_env).
_BOTH_SERVERS = json.dumps(
    {"session": "http://agent-mcp:8000/v1/agent/mcp", "sandbox": SANDBOX_MCP_URL}
)


@pytest.mark.parametrize("name,wrapper,prefix,model_var,config_var", _MCP_WRAPPERS)
def test_the_wrapper_sends_the_sandbox_gateway_its_own_token_never_the_relays(
    tmp_path, name, wrapper, prefix, model_var, config_var
):
    """The OpenCode family's wrappers write the token references themselves.

    The gateway's entry, ``sandbox``, references the gateway's own token, and
    only the relay's entry references the relay's: what reaches the loopback
    address opens nothing else.
    """
    result, seen = _run_mcp_wrapper(
        tmp_path,
        wrapper,
        prefix,
        model_var,
        config_var,
        AGENT_MCP_SERVERS=_BOTH_SERVERS,
        AGENT_MCP_TOKEN="ajt.mcp.attempt.token",
        AGENT_MCP_SANDBOX_TOKEN="asm.gateway.token",
    )
    assert result.returncode == 0, result.stderr

    written = Path(seen["env"][config_var]).read_text()
    config = json.loads(written)
    assert {alias: entry["headers"]["Authorization"] for alias, entry in config["mcp"].items()} == {
        "session": "Bearer {env:AGENT_MCP_TOKEN}",
        "sandbox": "Bearer {env:AGENT_MCP_SANDBOX_TOKEN}",
    }
    assert config["mcp"]["sandbox"]["url"] == SANDBOX_MCP_URL
    assert "ajt.mcp.attempt.token" not in written and "asm.gateway.token" not in written


@pytest.mark.parametrize("name,wrapper,prefix,model_var,config_var", _MCP_WRAPPERS)
def test_the_wrapper_refuses_a_sandbox_entry_without_the_gateways_token(
    tmp_path, name, wrapper, prefix, model_var, config_var
):
    """The relay's token is never the fallback for the gateway's: a named refusal."""
    result, _seen = _run_mcp_wrapper(
        tmp_path,
        wrapper,
        prefix,
        model_var,
        config_var,
        AGENT_MCP_SERVERS=_BOTH_SERVERS,
        AGENT_MCP_TOKEN="ajt.mcp.attempt.token",
        AGENT_MCP_SANDBOX_TOKEN="",
    )
    assert result.returncode == 64
    assert "AGENT_MCP_SANDBOX_TOKEN" in result.stderr


# -- a program's keys, and package extras --------------------------------------------


@pytest.mark.parametrize(
    ("args", "package"),
    [
        (("mcp-server-git[cli]==1.2.3",), "mcp-server-git[cli]"),
        (("--from", "mcp-server-git[cli,http]==1.2.3", "mcp-git"), "mcp-server-git[cli,http]"),
    ],
)
def test_a_pinned_package_may_name_its_extras(args, package):
    """``pkg[extra]==1.2.3`` is exactly pinned; it was refused as unpinned."""
    plan = _plan("uvx", *args)
    assert (plan.install.package, plan.install.version) == (package, "1.2.3")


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
