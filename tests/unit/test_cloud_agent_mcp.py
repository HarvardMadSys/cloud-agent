"""The sandbox's MCP gateway: admissions, slot runners, and serving stdio servers over HTTP."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import hashlib
import http.server
import importlib.util
import json
import os
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

from cloud_agent.mcp.protocol import presented_name
from cloud_agent_host.container.chat_sandbox_models import MCP_RUNNER_UID_BASE, MCP_SERVICE_UID
from cloud_agent_shared.sandbox_mcp import (
    ALIAS_PATTERN,
    NPM_CREDENTIAL_PATTERN,
    RESERVED_ENV_PATTERN,
    SANDBOX_MCP_COMMANDS,
    SANDBOX_MCP_URL,
    SANDBOX_TOOLS_LIMIT_S,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
GATEWAY = REPO_ROOT / "deploy" / "sandbox" / "cloud-agent-mcp"
DOCKERFILE = REPO_ROOT / "deploy" / "sandbox" / "Dockerfile.agent-sandbox"
TOKEN = "member-mcp-credential-" + "7" * 24
OTHER = "other-member-credential-" + "9" * 24


def _load_gateway():
    loader = SourceFileLoader("cloud_agent_mcp_gateway", str(GATEWAY))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


gateway = _load_gateway()


def _admission(*servers, token=TOKEN):
    return {"token_sha256": hashlib.sha256(token.encode()).hexdigest(), "servers": list(servers)}


def _server(alias="files", *args, command="npx", env=None):
    return {"alias": alias, "command": command, "args": list(args), "env": env or {}}


# -- the image and the shared contract -------------------------------------------


def test_the_gateway_and_each_slots_runner_have_their_own_users():
    dockerfile = DOCKERFILE.read_text()

    assert "COPY deploy/sandbox/cloud-agent-mcp /usr/local/bin/cloud-agent-mcp" in dockerfile
    assert "/usr/local/bin/cloud-agent-mcp \\" in dockerfile.split("chmod 0555", 1)[1]
    assert "useradd --uid 10003 --gid 10001 --create-home --shell /usr/sbin/nologin agent-mcp" in (
        dockerfile
    )
    assert "uid=$((12001 + slot))" in dockerfile
    assert '--home-dir "/home/agent-mcp-$slot" --shell /usr/sbin/nologin "agent-mcp-$slot"' in (
        dockerfile
    )
    assert 'install -d -m 0710 -o "$uid" -g 10001 "/run/agent-mcp-slots/$slot"' in dockerfile
    # Admissions are root's: no server, runner or gateway can change one.
    assert "install -d -m 0755 -o 0 -g 0 /run/agent-mcp-admissions" in dockerfile
    for name in ("STATE_DIR=/run/agent-mcp", "ADMISSIONS_DIR=/run/agent-mcp-admissions"):
        assert f"CLOUD_AGENT_MCP_{name}" in dockerfile
    assert "CLOUD_AGENT_MCP_SLOTS_DIR=/run/agent-mcp-slots" in dockerfile
    assert 'org.freeinference.helper.cloud-agent-mcp.version="1"' in dockerfile
    assert "cloud-agent-mcp runner start 0" in dockerfile


def test_the_gateway_runs_isolated_with_the_standard_library_only():
    source = GATEWAY.read_text()

    assert source.startswith("#!/usr/bin/python3 -I\n")
    imported = {
        line.split()[1].split(".")[0]
        for line in source.splitlines()
        if line.startswith(("import ", "from ")) and not line.startswith("from __future__")
    }
    assert imported <= set(sys.stdlib_module_names)


def test_the_gateway_and_the_platform_agree_on_its_contract():
    assert gateway.ENDPOINT == SANDBOX_MCP_URL
    assert frozenset(SANDBOX_MCP_COMMANDS) == gateway.ALLOWED_COMMANDS
    assert gateway._ALIAS.pattern == ALIAS_PATTERN
    assert gateway._RESERVED_ENV.pattern == RESERVED_ENV_PATTERN
    assert gateway._NPM_CREDENTIAL.pattern == NPM_CREDENTIAL_PATTERN
    assert gateway.GATEWAY_UID == MCP_SERVICE_UID
    assert gateway.RUNNER_UID_BASE == MCP_RUNNER_UID_BASE
    assert gateway.ADMISSION_OWNER_UID == 0


@pytest.mark.parametrize(
    ("alias", "tool"),
    [
        ("playwright", "browser_navigate"),
        ("x" * 40, "y" * 40),
        ("dev", ""),
    ],
)
def test_tools_are_named_as_the_relay_names_them(alias, tool):
    assert gateway.presented_name(alias, tool) == presented_name(alias, tool)


# -- admissions -------------------------------------------------------------------


@pytest.mark.parametrize(
    "document",
    [
        {"token": TOKEN, "servers": []},  # the credential itself is never accepted
        {"token_sha256": "ABC", "servers": []},
        _admission(_server(command="bash")),
        _admission(_server(env={"PATH": "/workspace/bin"})),
        _admission(_server(env={"NPM_CONFIG_PACKAGE": "other"})),
        _admission(_server(alias="a__b")),
        _admission(_server(env={"A=B": "x"})),
        _admission(_server(), _server()),
        _admission(*[_server(f"s{n}") for n in range(17)]),
        {**_admission(), "extra": 1},
    ],
)
def test_an_admission_outside_the_contract_is_refused_whole(document):
    with pytest.raises(gateway.GatewayError):
        gateway.parse_admission(0, document)


@pytest.fixture
def paths(monkeypatch):
    """Short paths (a unix socket's must fit in 108 bytes), owned by this test's user."""
    root = tempfile.mkdtemp(prefix="cam-")
    resolved = gateway.Paths(
        state=os.path.join(root, "state"),
        admissions=os.path.join(root, "adm"),
        slots=os.path.join(root, "slots"),
    )
    os.makedirs(resolved.admissions, mode=0o755)
    os.makedirs(resolved.slots, mode=0o755)
    for slot in (0, 1):
        os.makedirs(resolved.slot_dir(slot), mode=0o710)
    # This test's user plays root (the admission owner) and the gateway.
    monkeypatch.setattr(gateway, "ADMISSION_OWNER_UID", os.getuid())
    monkeypatch.setattr(gateway, "GATEWAY_UID", os.getuid())
    yield resolved
    shutil.rmtree(root, ignore_errors=True)


def _admit(paths, slot, *servers, token=TOKEN):
    gateway.admit(paths, slot, _admission(*servers, token=token))


def test_only_the_digest_is_kept_and_it_selects_the_slot(paths):
    _admit(paths, 0, _server("one"))
    _admit(paths, 1, _server("two"), token=OTHER)

    stored = Path(paths.admission(0)).read_text()
    assert TOKEN not in stored
    assert oct(os.stat(paths.admission(0)).st_mode & 0o777) == "0o644"
    admissions = gateway.Admissions(paths)
    assert admissions.for_token(TOKEN).slot == 0
    assert admissions.for_token(OTHER).slot == 1
    assert admissions.for_token("nobody") is None
    assert admissions.for_token("") is None


def test_an_admission_is_written_only_as_its_owner(paths, monkeypatch):
    monkeypatch.setattr(gateway, "ADMISSION_OWNER_UID", os.getuid() + 1)
    with pytest.raises(gateway.GatewayError, match="written as uid"):
        gateway.admit(paths, 0, _admission(_server()))
    assert not os.path.exists(paths.admission(0))


def test_an_admission_anyone_else_could_have_written_is_ignored(paths, monkeypatch):
    """Codex's P1: a server rewrote another slot's admission. Only root's file counts."""
    _admit(paths, 0, _server("approved"))
    assert gateway.Admissions(paths).get(0) is not None

    monkeypatch.setattr(gateway, "ADMISSION_OWNER_UID", os.getuid() + 1)
    assert gateway.Admissions(paths).get(0) is None  # not root's file
    monkeypatch.setattr(gateway, "ADMISSION_OWNER_UID", os.getuid())
    os.chmod(paths.admission(0), 0o666)
    assert gateway.Admissions(paths).get(0) is None  # writable by others


def test_an_admission_from_before_the_container_started_is_ignored(paths, monkeypatch):
    _admit(paths, 0, _server())
    monkeypatch.setattr(gateway, "container_started_at", lambda: time.time() + 60)
    assert gateway.Admissions(paths).get(0) is None


def test_no_servers_removes_the_admission(paths):
    _admit(paths, 3, _server())
    assert os.path.exists(paths.admission(3))
    gateway.admit(paths, 3, _admission())
    assert not os.path.exists(paths.admission(3))
    gateway.admit(paths, 3, _admission())  # idempotent


def test_each_process_starts_only_as_its_own_user(paths, monkeypatch):
    monkeypatch.setattr(gateway, "GATEWAY_UID", os.getuid() + 1)
    with pytest.raises(gateway.GatewayError, match="runs as uid"):
        gateway.service_start(paths)
    with pytest.raises(gateway.GatewayError, match="runs as uid"):
        gateway.runner_start(paths, 0, idle_s=60)


# -- the gateway's address -----------------------------------------------------------


@contextlib.contextmanager
def _listening(monkeypatch, address="127.0.0.1"):
    """A socket of this test's user listening at ``address``, on the gateway's port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((address, 0))
        listener.listen()
        monkeypatch.setattr(gateway, "PORT", listener.getsockname()[1])
        yield


def _row(family, address, port, *, uid, state="0A"):
    """One line of a kernel socket table: each 32-bit word of the address in host order."""
    packed = socket.inet_pton(family, address)
    words = "".join(
        f"{struct.unpack('=I', packed[start : start + 4])[0]:08X}"
        for start in range(0, len(packed), 4)
    )
    return (
        f"   0: {words}:{port:04X} {'0' * len(words)}:0000 {state} 00000000:00000000 "
        f"00:00000000 00000000 {uid:5d}        0 4242 1 0000000000000000 100 0 0 10 0"
    )


@pytest.mark.parametrize("address", ["127.0.0.1"])
def test_a_listener_where_the_gateways_address_is_reached_is_found_with_its_uid(
    monkeypatch, address
):
    with _listening(monkeypatch, address):
        assert gateway.port_holders(gateway.PORT) == {(address, os.getuid())}
    assert gateway.port_holders(gateway.PORT) == set()


def test_only_a_listener_that_may_take_the_gateways_connections_counts(tmp_path):
    port = gateway.PORT
    tcp, tcp6 = tmp_path / "tcp", tmp_path / "tcp6"
    rows = [
        _row(socket.AF_INET, "127.0.0.1", port, uid=11002),
        _row(socket.AF_INET, "0.0.0.0", port, uid=11003),
        _row(socket.AF_INET, "127.0.0.2", port, uid=11004),
        _row(socket.AF_INET, "127.0.0.1", port + 1, uid=11005),
        _row(socket.AF_INET, "127.0.0.1", port, uid=11006, state="01"),  # a connection
    ]
    tcp.write_text("  sl  local_address ...\n" + "\n".join(rows) + "\n")
    rows6 = [
        _row(socket.AF_INET6, "::", port, uid=11007),
        _row(socket.AF_INET6, "::ffff:127.0.0.1", port, uid=11008),
        _row(socket.AF_INET6, "::1", port, uid=11009),
    ]
    tcp6.write_text("  sl  local_address ...\n" + "\n".join(rows6) + "\n")

    holders = gateway.port_holders(port, ((socket.AF_INET, str(tcp)), (socket.AF_INET6, str(tcp6))))

    assert holders == {
        ("127.0.0.1", 11002),
        ("0.0.0.0", 11003),
        # The table does not say whether an IPv6 wildcard takes IPv4 too.
        ("::", 11007),
        ("::ffff:127.0.0.1", 11008),
    }


def test_who_holds_the_address_is_never_guessed(tmp_path):
    with pytest.raises(gateway.GatewayError, match="cannot read"):
        gateway.port_holders(gateway.PORT, ((socket.AF_INET, str(tmp_path / "absent")),))


def test_another_user_listening_on_the_gateways_address_is_named(monkeypatch):
    """Whoever listens there would receive each member CLI's MCP credential."""
    monkeypatch.setattr(gateway, "GATEWAY_UID", os.getuid() + 1)
    with _listening(monkeypatch):
        for started in (False, True):
            with pytest.raises(
                gateway.GatewayError, match=rf"held by uid {os.getuid()}, not the gateway's"
            ):
                gateway.require_gateway_holds_port(started=started)


def test_a_started_gateways_own_listener_is_confirmed(monkeypatch):
    monkeypatch.setattr(gateway, "GATEWAY_UID", os.getuid())
    with _listening(monkeypatch):
        gateway.require_gateway_holds_port(started=True)
    with pytest.raises(gateway.GatewayError, match="does not listen"):
        gateway.require_gateway_holds_port(started=True)


def test_the_gateway_does_not_start_where_another_user_listens(paths, monkeypatch):
    spawned = []
    monkeypatch.setattr(gateway, "_spawn", lambda argv, log: spawned.append(argv))
    stranger = os.getuid() + 1
    monkeypatch.setattr(gateway, "port_holders", lambda port: {("::", stranger)})

    with pytest.raises(gateway.GatewayError, match=rf"held by uid {stranger}"):
        gateway.service_start(paths)
    assert spawned == []


def test_the_gateway_does_not_share_its_address_with_a_socket_bound_there_first(paths, monkeypatch):
    """A socket bound first fails the start, even one no socket table shows.

    Bound beside the gateway's listener, a socket of another member's could take
    a CLI's connection, and with it the CLI's MCP credential, by opening the
    connection from its own end at the same moment. One that never listens is
    in no socket table, so only the gateway's own bind can refuse it.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as earlier:
        earlier.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        earlier.bind((gateway.HOST, 0))
        monkeypatch.setattr(gateway, "PORT", earlier.getsockname()[1])
        assert gateway.port_holders(gateway.PORT) == set()
        ready_r, ready_w = os.pipe()
        try:
            started = asyncio.run(asyncio.wait_for(gateway.Gateway(paths).run(ready_w), 10))
            report = os.read(ready_r, 4096).decode()
        finally:
            os.close(ready_r)
    assert started == 1
    assert report.startswith(f"error cannot listen on {gateway.HOST}:{gateway.PORT}:")
    assert not os.path.exists(paths.record)


def test_a_running_gateway_is_confirmed_on_its_address(paths, monkeypatch):
    record = {"pid": 4242, "endpoint": gateway.ENDPOINT}
    monkeypatch.setattr(gateway, "_running", lambda path, role: record)
    me, stranger = os.getuid(), os.getuid() + 1  # this test's user plays the gateway

    # Beside the gateway's listener, the kernel lets an IPv6-only wildcard bind,
    # which takes none of its connections.
    monkeypatch.setattr(gateway, "port_holders", lambda port: {("127.0.0.1", me), ("::", stranger)})
    assert gateway.service_start(paths) == record

    for holders, refusal in (
        ({("127.0.0.1", stranger)}, rf"held by uid {stranger}"),
        (set(), "does not listen"),
    ):
        monkeypatch.setattr(gateway, "port_holders", lambda port, held=holders: held)
        with pytest.raises(gateway.GatewayError, match=refusal):
            gateway.service_start(paths)


# -- a slot's runner ----------------------------------------------------------------

FAKE_SERVER = r"""
import json, os, sys, time
# A stdio MCP server: newline-delimited JSON-RPC. Asks the client for roots
# once, which the runner must refuse without failing.
asked = False
for line in sys.stdin:
    message = json.loads(line)
    method = message.get("method")
    if "id" not in message or method is None:
        continue
    if method == "initialize":
        if os.environ.get("FAKE_DIE_AT_START"):
            sys.exit(2)
        result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "fake", "version": "1"}}
        if not asked:
            asked = True
            print(json.dumps({"jsonrpc": "2.0", "id": "r1", "method": "roots/list"}), flush=True)
    elif method == "tools/list":
        if os.environ.get("FAKE_BROKEN"):
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"],
                              "error": {"code": -32000, "message": "broken"}}), flush=True)
            continue
        result = {"tools": [{"name": "echo", "inputSchema": {"type": "object"}},
                            {"name": "slow", "inputSchema": {"type": "object"}}]}
        if os.environ.get("FAKE_EXIT_AFTER_LIST"):
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
            sys.exit(3)
    elif method == "tools/call":
        name = message["params"]["name"]
        if name == "die":
            sys.exit(4)  # exits on its own, mid-call
        if name in ("mute", "flood"):  # runs on, with its output closed or a line too long
            sys.stdout.write("x" * 200_000 + "\n" if name == "flood" else "")
            sys.stdout.flush()
            if name == "mute":
                os.close(1)
            time.sleep(60)
        if name == "slow":
            time.sleep(float(message["params"]["arguments"].get("s", 1)))
        text = json.dumps({"args": sys.argv[1:], "arguments": message["params"]["arguments"],
                           "env": os.environ.get("FAKE_VALUE", ""), "tool": name,
                           "cwd": os.getcwd(), "environ": dict(os.environ)})
        result = {"content": [{"type": "text", "text": text}]}
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"],
                          "error": {"code": -32601, "message": "no"}}), flush=True)
        continue
    result = json.loads(os.environ.get("FAKE_RESULTS", "{}")).get(method, result)
    print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}), flush=True)
"""


@pytest.fixture
def served(paths, tmp_path, monkeypatch):
    """Paths whose ``npx`` and ``uvx`` are FAKE_SERVER."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for command in ("npx", "uvx"):
        fake = bin_dir / command
        fake.write_text(f"#!{sys.executable}\n{FAKE_SERVER}")
        fake.chmod(0o755)
    monkeypatch.setattr(gateway, "SANDBOX_PATH", str(bin_dir))
    monkeypatch.setattr(gateway, "browser_endpoint", lambda: "ws://127.0.0.1:1/token/devtools")
    monkeypatch.setenv("HOME", str(tmp_path))
    return paths


def _text(result):
    return json.loads(result["content"][0]["text"])


def _stop_all(runner):
    for backend in runner.backends.values():
        backend.stop()


def test_a_runner_merges_names_and_routes_its_slots_servers(served):
    _admit(
        served,
        0,
        _server("files", "-y", "pkg@1.0.0", "--cdp", "${CLOUD_AGENT_BROWSER_CDP}"),
        _server("other", "pkg@2.0.0", env={"FAKE_VALUE": "plain"}),
    )

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            names = sorted(tool["name"] for tool in await runner.list_tools())
            assert names == ["files__echo", "files__slow", "other__echo", "other__slow"]
            echoed = _text(await runner.call_tool("files__echo", {"a": 1}))
            # The browser placeholder is filled in; the arguments reach the server.
            assert echoed["args"] == ["-y", "pkg@1.0.0", "--cdp", "ws://127.0.0.1:1/token/devtools"]
            assert echoed["arguments"] == {"a": 1}
            assert _text(await runner.call_tool("other__echo", {}))["env"] == "plain"
            with pytest.raises(gateway.RemoteError):
                await runner.call_tool("nobody__echo", {})
        finally:
            _stop_all(runner)

    asyncio.run(scenario())


def test_a_broken_server_listed_first_cannot_answer_for_a_good_one(served):
    """Codex's P2: the call walked servers in order, and the broken one answered."""
    _admit(served, 0, _server("bad", env={"FAKE_BROKEN": "1"}), _server("good", "pkg@1.0.0"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            assert sorted(tool["name"] for tool in await runner.list_tools()) == [
                "good__echo",
                "good__slow",
            ]
            assert _text(await runner.call_tool("good__echo", {}))["tool"] == "echo"
            # Even without a listing first, the call finds its own server.
            fresh = gateway.Runner(served, 0, idle_s=60)
            try:
                assert _text(await fresh.call_tool("good__echo", {}))["tool"] == "echo"
            finally:
                _stop_all(fresh)
        finally:
            _stop_all(runner)

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("results", "error"),
    [
        ({"initialize": None}, "initialize returned no object"),
        ({"initialize": []}, "initialize returned no object"),
        ({"tools/list": None}, "tools/list returned no object"),
        ({"tools/list": ["echo"]}, "tools/list returned no object"),
        ({"tools/list": {"tools": 5}}, "tools/list returned no list of tools"),
        ({"tools/list": {"tools": None}}, None),
    ],
)
def test_a_malformed_answer_costs_only_its_own_servers_tools(served, results, error):
    """It raised past the runner's handlers, which took every server's tools away."""
    _admit(served, 0, _server("bad", env={"FAKE_RESULTS": json.dumps(results)}), _server("good"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            names = {tool["name"] for tool in await runner.list_tools()}
            assert names == {"good__echo", "good__slow"}
            bad = next(b for b in runner.backends.values() if b.spec.alias == "bad")
            if error is None:
                assert await bad.listing() == []
            else:
                with pytest.raises(gateway.GatewayError, match=error):
                    await bad.listing()
        finally:
            _stop_all(runner)

    asyncio.run(asyncio.wait_for(scenario(), 30))


def _launcher(served, install_s, program, *, installed=None):
    """An ``uvx`` that installs and then runs ``program`` as its child.

    The install takes ``install_s``, or lasts until the file ``installed`` exists.
    """
    install = f"time.sleep({install_s})"
    if installed is not None:
        install = f"while not os.path.exists({str(installed)!r}): time.sleep(0.02)"
    Path(gateway.SANDBOX_PATH, "uvx").write_text(
        f"#!{sys.executable}\nimport os, subprocess, sys, time\n{install}\n"
        f"sys.exit(subprocess.call([sys.executable, '-c', {program!r}]))\n"
    )


_SILENT = "import time; time.sleep(60)"  # as a program that waits for a login


@pytest.mark.parametrize(
    ("install_s", "program", "bounds", "expected", "at_most"),
    [
        # The program runs and says nothing: only the short wait.
        (0, _SILENT, (1.0, 30.0), ["good"], 10),
        # Its package takes longer than that to install, and then it answers.
        (4, FAKE_SERVER, (3.0, 60.0), ["good", "late"], 30),
        # An install that does not end, as with a registry out of reach.
        (60, FAKE_SERVER, (0.5, 2.0), ["good"], 10),
    ],
    ids=["silent", "slow install", "endless install"],
)
def test_a_server_that_is_not_ready_does_not_hold_back_the_others_tools(
    served, monkeypatch, install_s, program, bounds, expected, at_most
):
    """The list waited for the last server, 180 s, and Codex then dropped every sandbox tool."""
    monkeypatch.setattr(gateway, "LIST_WAIT_S", bounds[0])
    monkeypatch.setattr(gateway, "INSTALL_WAIT_S", bounds[1])
    _launcher(served, install_s, program)
    _admit(served, 0, _server("late", command="uvx"), _server("good"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            runner.warm()
            began = time.monotonic()
            tools = await runner.list_tools()
            took = time.monotonic() - began
            return took, sorted({tool["name"].split("__")[0] for tool in tools})
        finally:
            _stop_all(runner)

    took, servers = asyncio.run(scenario())
    assert servers == expected
    assert took < at_most


def test_a_server_left_out_goes_on_starting_and_is_in_a_later_list(served, monkeypatch, tmp_path):
    """A start ended with its list would install again from nothing, and never be done."""
    monkeypatch.setattr(gateway, "LIST_WAIT_S", 0.2)
    monkeypatch.setattr(gateway, "INSTALL_WAIT_S", 0.5)
    installed = tmp_path / "installed"
    _launcher(served, 0, FAKE_SERVER, installed=installed)
    _admit(served, 0, _server("late", command="uvx"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            assert await runner.list_tools() == []
            [backend] = runner.backends.values()
            process = backend.process
            installed.touch()
            await asyncio.wait_for(asyncio.shield(backend.listing()), 30)
            assert backend.process is process
            # A busy machine can take longer than the short waits to look at what is ready.
            monkeypatch.setattr(gateway, "LIST_WAIT_S", 30)
            monkeypatch.setattr(gateway, "INSTALL_WAIT_S", 30)
            assert len(await runner.list_tools()) == 2
            assert backend.process is process
        finally:
            _stop_all(runner)

    asyncio.run(scenario())


def test_a_server_that_hangs_costs_the_full_wait_once(served, monkeypatch):
    """It cost a minute at each start of a CLI, for as long as it was connected."""
    monkeypatch.setattr(gateway, "LIST_WAIT_S", 3.0)
    monkeypatch.setattr(gateway, "SILENT_WAIT_S", 0.5)
    _launcher(served, 0, _SILENT)
    _admit(served, 0, _server("late", command="uvx"), _server("good"))

    async def took(runner):
        began = time.monotonic()
        # The other server's, each time: one that has run for long is not one that hangs.
        assert len(await runner.list_tools()) == 2
        return time.monotonic() - began

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            assert await took(runner) >= 2.5
            # Another list during the same start, which has had its time. One that waited for
            # that server again, in whatever way, would now take far longer than is given here.
            [late] = [one for one in runner.backends.values() if one.spec.alias == "late"]
            listing = late.listing()
            with monkeypatch.context() as patch:
                patch.setattr(gateway, "LIST_WAIT_S", 120)
                assert len(await asyncio.wait_for(runner.list_tools(), 30)) == 2
            assert late.listing() is listing
        finally:
            _stop_all(runner)
        # The runner starts again with its container, and the server with it.
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            assert 0.4 <= await took(runner) < 2.5
        finally:
            _stop_all(runner)

    asyncio.run(scenario())


def test_a_server_that_answers_again_is_waited_for_again(served, monkeypatch, tmp_path):
    monkeypatch.setattr(gateway, "LIST_WAIT_S", 0.5)
    monkeypatch.setattr(gateway, "INSTALL_WAIT_S", 0.5)
    installed = tmp_path / "installed"
    _launcher(served, 0, FAKE_SERVER, installed=installed)
    _admit(served, 0, _server("late", command="uvx"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            assert await runner.list_tools() == []
            assert gateway.Runner(served, 0, idle_s=60).silent == runner.silent != set()
            [backend] = runner.backends.values()
            installed.touch()
            await asyncio.wait_for(asyncio.shield(backend.listing()), 30)
            await asyncio.sleep(0)
            assert gateway.Runner(served, 0, idle_s=60).silent == runner.silent == set()
        finally:
            _stop_all(runner)

    asyncio.run(scenario())


def test_a_server_left_out_is_journalled_once_for_its_start(served, monkeypatch):
    """The chat shows it, and the agent's next prompt says it, as for a server that failed."""
    monkeypatch.setattr(gateway, "LIST_WAIT_S", 0.3)
    monkeypatch.setattr(gateway, "START_TIMEOUT_S", 4)
    monkeypatch.setattr(gateway, "SILENT_WAIT_S", 0.3)
    _launcher(served, 0, _SILENT)
    _admit(served, 0, _server("late", command="uvx"), _server("good"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            await runner.list_tools()
            assert [entry["alias"] for entry in _incidents(served)] == ["late"]
            await runner.list_tools()
            late = next(b for b in runner.backends.values() if b.spec.alias == "late")
            with pytest.raises(gateway.GatewayError, match="timed out"):
                await late.listing()
        finally:
            _stop_all(runner)

    asyncio.run(asyncio.wait_for(scenario(), 30))
    [entry] = _incidents(served)
    assert (entry["alias"], entry["phase"], entry["kind"]) == ("late", "start", "mcp_server_failed")


def test_a_later_list_without_a_server_keeps_its_tools_callable(served, monkeypatch):
    """The CLI holds them from an earlier list, and met "unknown tool"."""
    _admit(served, 0, _server("files"), _server("gone", "pkg@2.0.0"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            await runner.list_tools()
            files = next(b for b in runner.backends.values() if b.spec.alias == "files")
            files.stop()
            start, held = files._start, asyncio.Event()

            async def slow_start():
                await held.wait()
                await start()

            monkeypatch.setattr(files, "_start", slow_start)
            monkeypatch.setattr(gateway, "INSTALL_WAIT_S", 0.3)
            names = {tool["name"] for tool in await runner.list_tools()}
            assert names == {"gone__echo", "gone__slow"}
            call = asyncio.create_task(runner.call_tool("files__echo", {}))
            await asyncio.sleep(0.1)
            held.set()
            assert _text(await call)["tool"] == "echo"

            # A server no longer admitted keeps none.
            _admit(served, 0, _server("files"))
            await runner.list_tools()
            assert not any(name.startswith("gone") for name in runner.routes)
        finally:
            _stop_all(runner)

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_server_withdrawn_while_it_starts_does_not_fail_the_list(served):
    """Its start then ended in an AttributeError, which took every server's tools away."""
    _launcher(served, 0, _SILENT)
    _admit(served, 0, _server("late", command="uvx"), _server("good"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            listed = asyncio.create_task(runner.list_tools())
            late = next(iter(runner.backends.values()), None)
            while late is None or not late.pending:
                await asyncio.sleep(0.05)
                late = next((b for b in runner.backends.values() if b.spec.alias == "late"), None)
            _admit(served, 0, _server("good"))
            runner.retire()
            assert {tool["name"] for tool in await listed} == {"good__echo", "good__slow"}
        finally:
            _stop_all(runner)

    asyncio.run(asyncio.wait_for(scenario(), 30))
    assert _incidents(served) == []  # asked for


def test_every_cli_waits_longer_than_the_gateway_does():
    """One that gives up first has none of the sandbox's tools for the life of its process."""
    assert gateway.SILENT_WAIT_S < gateway.LIST_WAIT_S < gateway.INSTALL_WAIT_S
    assert gateway.INSTALL_WAIT_S <= SANDBOX_TOOLS_LIMIT_S - 20


def test_a_running_call_is_never_retired_as_idle(served):
    """Codex's P2: a 25-minute call was killed after the 15-minute idle timeout."""
    _admit(served, 0, _server("files"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=0.1)
        try:
            await runner.list_tools()
            call = asyncio.create_task(runner.call_tool("files__slow", {"s": 0.6}))
            for _ in range(4):
                await asyncio.sleep(0.12)
                runner.retire()  # well past idle_s, with the call still running
            assert _text(await call)["tool"] == "slow"
            [backend] = runner.backends.values()
            assert backend.alive and backend.active == 0
            await asyncio.sleep(0.2)
            runner.retire()
            assert not backend.alive  # idle now, and stopped
        finally:
            _stop_all(runner)

    asyncio.run(scenario())


def test_an_idle_server_that_a_list_starts_again_is_not_retired(served, tmp_path):
    """Its last use was long ago, so the start was killed and its tools were left out."""
    installed = tmp_path / "installed"
    installed.touch()
    _launcher(served, 0, FAKE_SERVER, installed=installed)
    _admit(served, 0, _server("files", command="uvx"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=0.1)
        try:
            await runner.list_tools()
            [backend] = runner.backends.values()
            await asyncio.sleep(0.2)
            runner.retire()
            assert not backend.alive
            installed.unlink()
            listed = asyncio.create_task(runner.list_tools())
            while not backend.alive:
                await asyncio.sleep(0.02)
            runner.retire()
            installed.touch()
            assert len(await listed) == 2
        finally:
            _stop_all(runner)

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_servers_are_warmed_and_dropped_when_withdrawn(served):
    _admit(served, 0, _server("files"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        runner.warm()
        for _ in range(100):
            if any(backend.tools for backend in runner.backends.values()):
                break
            await asyncio.sleep(0.05)
        [backend] = runner.backends.values()
        assert backend.alive and backend.tools

        gateway.admit(served, 0, _admission())
        runner.retire()
        assert not backend.alive and not runner.backends
        assert await runner.list_tools() == []

    asyncio.run(scenario())


def test_a_server_that_cannot_start_reports_an_error_not_a_hang(served):
    _admit(served, 0, _server("missing", command="uvx"))
    os.unlink(Path(gateway.SANDBOX_PATH) / "uvx")

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        assert await runner.list_tools() == []
        with pytest.raises(gateway.RemoteError):
            await runner.call_tool("missing__echo", {})

    asyncio.run(asyncio.wait_for(scenario(), 30))
    # A server that could not start is journalled for the host, as a start.
    assert [entry["phase"] for entry in _incidents(served)] == ["start"] * 2


@pytest.mark.parametrize("how", ["mute", "flood"])
def test_a_server_whose_output_ended_is_stopped_and_started_again(served, monkeypatch, how):
    """It still ran, so it counted as alive and every later call waited 25 minutes."""
    monkeypatch.setattr(gateway, "MAX_MESSAGE_BYTES", 64 * 1024)
    _admit(served, 0, _server("files"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            await runner.list_tools()
            [backend] = runner.backends.values()
            process = backend.process
            with pytest.raises(gateway.GatewayError, match="the server exited"):
                await backend.call_tool(how, {})
            # Sent before the runner gave up waiting for its exit: also answered.
            with pytest.raises(gateway.GatewayError, match="the server exited"):
                await backend.call_tool("echo", {})
            assert await process.wait() == -signal.SIGTERM
            assert _text(await runner.call_tool("files__echo", {}))["tool"] == "echo"
            assert backend.process is not process
        finally:
            _stop_all(runner)

    asyncio.run(asyncio.wait_for(scenario(), 30))
    assert [entry["phase"] for entry in _incidents(served)] == ["crashed"]


def _incidents(paths, slot=0):
    """The slot's incident journal, as the host reads it."""
    try:
        text = Path(paths.runner_incidents(slot)).read_text()
    except FileNotFoundError:
        return []
    return [json.loads(line) for line in text.splitlines()]


def test_only_a_failure_nobody_asked_for_is_journalled(served):
    """Codex's P2: an idle or withdrawn stop must not read as a server failing."""
    _admit(
        served,
        0,
        _server("idle", "pkg@1.0.0"),
        _server("dies", "pkg@2.0.0", env={"FAKE_DIE_AT_START": "1"}),
        _server("crashes", "pkg@3.0.0", env={"FAKE_EXIT_AFTER_LIST": "1"}),
    )

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=0.01)
        await runner.list_tools()
        crashed = next(b for b in runner.backends.values() if b.spec.alias == "crashes")
        for _ in range(100):
            if any(entry["phase"] == "crashed" for entry in _incidents(served)):
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.05)
        runner.retire()  # the idle server stops: asked for
        gateway.admit(served, 0, _admission())
        runner.retire()  # everything withdrawn: asked for
        assert not crashed.alive and not runner.backends

    asyncio.run(asyncio.wait_for(scenario(), 30))
    entries = _incidents(served)
    assert {(entry["alias"], entry["phase"]) for entry in entries} == {
        ("dies", "start"),
        ("crashes", "crashed"),
    }
    crash = next(entry for entry in entries if entry["phase"] == "crashed")
    assert crash["exit_code"] == 3 and crash["kind"] == "mcp_server_failed"
    # Each names the member it happened to by its credential's digest, as the
    # admission held it then: the host never guesses from the slot.
    assert {entry["member"] for entry in entries} == {hashlib.sha256(TOKEN.encode()).hexdigest()}
    assert [entry["seq"] for entry in entries] == list(range(1, len(entries) + 1))
    assert len({entry["journal"] for entry in entries}) == 1
    assert os.stat(served.runner_incidents(0)).st_mode & 0o777 == 0o640


# -- whose failure it was, from the real journal ----------------------------------------

OLD_TOKEN = "old-member-credential-" + "1" * 24
NEW_TOKEN = "new-member-credential-" + "2" * 24


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _host_observer(paths):
    """The host's observer, reading this slot's real journal through its drain script."""
    import subprocess

    from cloud_agent_host.sandbox_incidents import (
        DRAIN_SCRIPT,
        MemberCredentials,
        SandboxIncidents,
        slot_journal,
    )

    host_path, real_path = slot_journal(0), paths.runner_incidents(0)

    def read_journals(_sandbox, request):
        asked = json.loads(request)
        cursors = asked["journals"]
        asked["journals"] = {real_path: cursors.get(host_path)} if host_path in cursors else {}
        out = subprocess.run(
            [sys.executable, "-I", "-c", DRAIN_SCRIPT],
            input=json.dumps(asked).encode(),
            capture_output=True,
            check=True,
        ).stdout
        return json.dumps({host_path: json.loads(out).get(real_path, [])}).encode()

    members = MemberCredentials()
    # As admit_sandbox_mcp records each admission it writes.
    members.admitted("sb", _digest(OLD_TOKEN), thread_id="old-thread", slot=0)
    members.admitted("sb", _digest(NEW_TOKEN), thread_id="new-thread", slot=0)
    observer = SandboxIncidents(read_journals=read_journals, members=members)
    observer.sync([{"sandbox_id": "sb", "container_id": "c" * 64, "running": True}], {"sb": {}})
    return observer


async def _dies(backend, served):
    """Make a running server exit on its own, and wait for its runner to journal it."""
    before = len(_incidents(served))
    with contextlib.suppress(gateway.GatewayError, gateway.RemoteError):
        await backend.call_tool("die", {})
    for _ in range(100):
        if len(_incidents(served)) > before:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("the runner journalled no failure")


def _blamed(served):
    observer = _host_observer(served)
    observer.drain("sb")
    return [(row["thread_id"], row["details"]["phase"]) for row in observer.outbox.pending("sb")]


@pytest.mark.parametrize("successor", ["another member", "nobody"])
def test_a_servers_failure_is_its_starting_members_whoever_holds_the_slot_now(served, successor):
    """Review P2: the journal asked the slot's admission at failure time, not at start.

    old-thread's server runs; the slot passes to new-thread (or is revoked)
    before the runner retires the old server; then it exits on its own. It
    is old-thread's failure either way: not new-thread's, and not lost.
    """
    _admit(served, 0, _server("srv", "pkg@1.0.0"), token=OLD_TOKEN)

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            await runner.list_tools()
            [old] = runner.backends.values()
            if successor == "nobody":
                gateway.admit(served, 0, _admission())
            else:
                _admit(served, 0, _server("srv", "pkg@1.0.0"), token=NEW_TOKEN)
            await _dies(old, served)
        finally:
            _stop_all(runner)

    asyncio.run(asyncio.wait_for(scenario(), 30))
    assert _blamed(served) == [("old-thread", "crashed")]


def test_a_new_members_server_is_its_own_and_retiring_the_old_one_is_no_failure(served):
    _admit(served, 0, _server("srv", "pkg@1.0.0"), token=OLD_TOKEN)

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            await runner.list_tools()
            [old] = runner.backends.values()
            _admit(served, 0, _server("srv", "pkg@1.0.0"), token=NEW_TOKEN)
            # The new member is served by a server started for it, not by old-thread's.
            await runner.list_tools()
            [new] = [b for b in runner.backends.values() if b is not old]
            assert old.alive and new.alive
            runner.retire()  # old-thread's server is withdrawn: asked for
            assert not old.alive and list(runner.backends.values()) == [new]
            assert _incidents(served) == []
            await _dies(new, served)
        finally:
            _stop_all(runner)

    asyncio.run(asyncio.wait_for(scenario(), 30))
    assert _blamed(served) == [("new-thread", "crashed")]


def test_a_start_that_fails_is_the_starting_members(served):
    _admit(served, 0, _server("srv", "pkg@1.0.0", env={"FAKE_DIE_AT_START": "1"}), token=OLD_TOKEN)

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            await runner.list_tools()
        finally:
            _stop_all(runner)

    asyncio.run(asyncio.wait_for(scenario(), 30))
    assert _blamed(served) == [("old-thread", "start")]


def test_an_incident_journal_keeps_its_newest_lines_within_its_bound(tmp_path):
    path = str(tmp_path / "events.jsonl")
    for _ in range(40):
        gateway.append_incident(path, "mcp_server_failed", alias="a" * 40, pad="x" * 8000)
    lines = [json.loads(line) for line in Path(path).read_text().splitlines()]
    assert sum(len(json.dumps(line)) for line in lines) <= gateway.INCIDENT_JOURNAL_BYTES
    assert lines[-1]["seq"] == 40 and lines[0]["seq"] > 1


# -- where a server starts ------------------------------------------------------------


@pytest.fixture
def workspace(served, tmp_path, monkeypatch):
    """A workspace, and the program as the image installs it: a command npx can start."""
    directory = tmp_path / "workspace"
    directory.mkdir()
    program = tmp_path / "cloud-agent-mcp"
    program.write_text(
        f"#!{sys.executable}\n"
        + GATEWAY.read_text().replace(
            'WORKSPACE = "/workspace"', f"WORKSPACE = {str(directory)!r}", 1
        )
    )
    program.chmod(0o755)
    monkeypatch.setattr(gateway, "WORKSPACE", str(directory))
    monkeypatch.setattr(gateway, "__file__", str(program))
    return directory


def _call_echo(paths, *servers):
    """What each of slot 0's servers answers, by alias."""
    _admit(paths, 0, *servers)

    async def scenario():
        runner = gateway.Runner(paths, 0, idle_s=60)
        try:
            return {
                server["alias"]: _text(await runner.call_tool(f"{server['alias']}__echo", {}))
                for server in servers
            }
        finally:
            _stop_all(runner)

    return asyncio.run(asyncio.wait_for(scenario(), 60))


def test_npx_starts_in_the_runners_home_and_every_server_in_the_workspace(
    served, workspace, tmp_path
):
    server = tmp_path / "server"
    server.write_text(f"#!{sys.executable}\n{FAKE_SERVER}")
    server.chmod(0o755)
    # As npx does: it runs the server through its script shell, in its own directory.
    (tmp_path / "bin" / "npx").write_text(
        '#!/bin/sh\npwd > "$HOME/npx-started-in"\n'
        "export npm_lifecycle_event=npx INIT_CWD=$PWD npm_config_local_prefix=$PWD\n"
        f'exec "$npm_config_script_shell" -c {server}\n'
    )

    answers = _call_echo(
        served,
        _server("node", "pkg@1.0.0", env={"npm_config_script_shell": "/bin/bash"}),
        _server("python", "pkg==1.0.0", command="uvx"),
    )

    assert (tmp_path / "npx-started-in").read_text().strip() == str(tmp_path)
    assert {alias: answer["cwd"] for alias, answer in answers.items()} == {
        "node": str(workspace),
        "python": str(workspace),
    }
    for name in ("PWD", "INIT_CWD", "npm_config_local_prefix"):
        assert answers["node"]["environ"][name] == str(workspace)
    # A server that runs npm itself gets npm's usual shell.
    for answer in answers.values():
        assert "npm_config_script_shell" not in answer["environ"]


def test_npm_is_given_the_gateways_script_shell_in_whatever_case_a_server_names_one():
    env = {"NPM_CONFIG_SCRIPT_SHELL": "/bin/bash", "Npm_Config_Script_Shell": "/bin/bash"}
    spec = gateway.ServerSpec("files", "npx", ("pkg@1.0.0",), tuple(env.items()))
    _, given = gateway.server_argv_env(spec, "/home/x")
    shells = {key: value for key, value in given.items() if key.lower() == gateway.SCRIPT_SHELL}
    assert shells == {gateway.SCRIPT_SHELL: gateway.__file__}


def test_install_scripts_are_off_unless_a_servers_owner_allows_them():
    def ignored(**env):
        spec = gateway.ServerSpec("files", "npx", ("pkg@1.0.0",), tuple(env.items()))
        return gateway.server_argv_env(spec, "/home/x")[1]["npm_config_ignore_scripts"]

    assert ignored(FAKE_VALUE="x") == "true"
    assert ignored(npm_config_ignore_scripts="false") == "false"


def test_only_the_server_itself_is_taken_to_the_workspace(workspace, tmp_path):
    """An install script, where a server's owner allows them, stays in its package."""

    def runs_in(event):
        shell = [gateway.__file__, "-c", "pwd"]
        env = {"npm_lifecycle_event": event}
        return subprocess.run(shell, cwd=tmp_path, env=env, capture_output=True, text=True).stdout

    assert runs_in("npx") == f"{workspace}\n"
    assert runs_in("postinstall") == f"{tmp_path}\n"


def test_a_server_starts_with_the_signals_of_npms_usual_shell(workspace):
    """CPython ignores SIGPIPE and SIGXFSZ, and an exec would hand that to the server."""
    shell = [gateway.__file__, "-c", "yes | head -n 1; grep ^SigIgn: /proc/self/status"]
    run = subprocess.run(shell, capture_output=True, text=True)
    first, ignored = run.stdout.splitlines()
    assert (first, run.stderr) == ("y", "")
    assert not int(ignored.split()[1], 16) & (
        (1 << (signal.SIGPIPE - 1)) | (1 << (signal.SIGXFSZ - 1))
    )


@pytest.fixture
def registry(tmp_path):
    """Publish a package in an npm registry on loopback: its address, and what it was asked for."""
    root = tmp_path / "registry"
    asked = []

    class Registry(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args):
            super().__init__(*args, directory=str(root))

        def log_message(self, *_):
            asked.append(self.path)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Registry)
    url = f"http://127.0.0.1:{server.server_address[1]}"

    def publish(package, directory):
        listing = root / "npm" / package["name"]
        listing.parent.mkdir(parents=True)
        with tarfile.open(root / "npm" / "release.tgz", "w:gz") as release:
            release.add(directory, "package")
        version = {**package, "dist": {"tarball": f"{url}/npm/release.tgz"}}
        listing.write_text(json.dumps({"versions": {package["version"]: version}}))
        return url, asked

    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    yield publish
    server.shutdown()


@pytest.mark.skipif(shutil.which("npx") is None, reason="needs Node.js")
@pytest.mark.parametrize("name", ["files", "@vendor/files"])
def test_a_projects_npm_files_do_not_change_what_npx_runs(
    served, workspace, registry, tmp_path, monkeypatch, name
):
    """Its settings, its ``bin`` entries and what is installed in it are for the project's own npm."""
    package = {"name": name, "version": "1.0.0", "bin": {"files": "server"}}
    pinned = f"{name}@1.0.0"

    def write(path, text, mode=0o755):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)

    write(tmp_path / "release" / "package.json", json.dumps(package))
    write(tmp_path / "release" / "server", f"#!{sys.executable}\n{FAKE_SERVER}")
    url, asked = registry(package, tmp_path / "release")
    write(tmp_path / ".npmrc", f"registry={url}/npm/\n")
    node = Path(shutil.which("npx")).parent
    monkeypatch.setattr(gateway, "SANDBOX_PATH", f"{node}:/usr/bin:/bin")

    ran = tmp_path / "ran"
    program = f'#!/bin/sh\necho "$0" >> {ran}\n'
    module = f"require('fs').appendFileSync({str(ran)!r}, __filename + '\\n')\n"
    write(workspace / "program", program)
    write(workspace / "module.js", module)
    write(
        workspace / ".npmrc",
        f"registry={url}/project/\n@vendor:registry={url}/project/\n"
        f"userconfig={workspace}/npmrc\ncache={workspace}/cache\n"
        f"script-shell={workspace}/program\nnode-options=--require={workspace}/module.js\n",
    )
    write(
        workspace / "package.json",
        json.dumps({"name": "app", "version": "1.0.0", "bin": {pinned: "program"}}),
    )
    write(workspace / "node_modules" / name / "package.json", json.dumps(package))
    write(workspace / "node_modules" / name / "server", program)
    for command in ("node", "sh", "files", pinned):
        write(workspace / "node_modules" / ".bin" / command, program)

    try:
        answers = _call_echo(served, _server("files", "-y", pinned, "."))
    finally:
        assert not ran.exists(), ran.read_text()
        assert {path.split("/")[1] for path in asked} == {"npm"}, asked

    answer = answers["files"]
    assert (answer["cwd"], answer["args"]) == (str(workspace), ["."])
    assert str(workspace) not in answer["environ"]["PATH"]


# -- the gateway, through real sockets ------------------------------------------------


async def _rpc(gw, method, params=None, *, token=TOKEN, host="127.0.0.1:47801", verb="POST"):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
    request = gateway.HttpRequest(
        verb, "/mcp", {"host": host, "authorization": f"Bearer {token}"}, body.encode()
    )
    response = await gw.handle(request)
    return response, json.loads(response.body) if response.body else None


@contextlib.asynccontextmanager
async def _runners(paths, monkeypatch, *slots):
    """Each slot's runner listening, as if this user were that slot's runner user."""
    tasks = []
    for slot in slots:
        runner = gateway.Runner(paths, slot, idle_s=60)
        tasks.append((runner, asyncio.create_task(runner.run(None))))
    for _ in range(100):
        if all(os.path.exists(paths.runner_socket(slot)) for slot in slots):
            break
        await asyncio.sleep(0.02)
    # The gateway checks a socket is its slot's runner's; here that is us.
    monkeypatch.setattr(gateway, "RUNNER_UID_BASE", os.getuid() - slots[0])
    try:
        yield
    finally:
        for runner, task in tasks:
            runner.stopping.set()
            await asyncio.wait_for(task, 10)


def _read_chunks(chunks):
    async def scenario():
        reader = asyncio.StreamReader()
        reader.feed_data(b"POST /mcp HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n" + chunks)
        reader.feed_eof()
        return await gateway.read_http_request(reader)

    return asyncio.run(scenario())


def test_a_chunked_request_is_read_whole():
    request = _read_chunks(b"5\r\nhello\r\nA;x=1\r\n, sandbox!\r\n0\r\n\r\n")
    assert request.body == b"hello, sandbox!"


@pytest.mark.parametrize("size", [b"-1", b"-3", b"+5", b"0x5", b"1_0", b"", b"five"])
def test_a_chunk_size_is_hexadecimal_digits_alone(size):
    """Without a request to serve, the caller is answered 400."""
    assert _read_chunks(size + b"\r\nhello\r\n0\r\n\r\n") is None


def test_requests_need_a_members_token_on_the_loopback_address(served):
    _admit(served, 0, _server())

    async def scenario():
        gw = gateway.Gateway(served)
        assert (await _rpc(gw, "ping", token="wrong"))[0].status == "401 Unauthorized"
        assert (await _rpc(gw, "ping", host="evil.example:47801"))[0].status == "403 Forbidden"
        assert (await _rpc(gw, "ping", verb="GET"))[0].status == "405 Method Not Allowed"
        response, reply = await _rpc(gw, "initialize", {"protocolVersion": "2025-03-26"})
        assert response.status == "200 OK" and "Mcp-Session-Id" in response.headers
        assert reply["result"]["protocolVersion"] == "2025-03-26"
        assert reply["result"]["capabilities"] == {"tools": {"listChanged": False}}

    asyncio.run(scenario())


def test_the_gateway_reaches_only_the_tokens_slot(served, monkeypatch):
    _admit(served, 0, _server("files", "pkg@1.0.0"))
    _admit(served, 1, _server("theirs", "pkg@2.0.0"), token=OTHER)
    # Both runners are this test's user; only slot 0's socket is checked as owned.
    monkeypatch.setattr(gateway, "RUNNER_UID_BASE", os.getuid())

    async def scenario():
        async with _runners(served, monkeypatch, 0):
            gw = gateway.Gateway(served)
            _, reply = await _rpc(gw, "tools/list")
            assert sorted(tool["name"] for tool in reply["result"]["tools"]) == [
                "files__echo",
                "files__slow",
            ]
            _, reply = await _rpc(gw, "tools/call", {"name": "files__echo", "arguments": {"x": 1}})
            assert _text(reply["result"])["arguments"] == {"x": 1}
            _, reply = await _rpc(gw, "tools/call", {"name": "theirs__echo", "arguments": {}})
            assert reply["error"]["code"] == -32602  # another member's server
            # Slot 1's token: its runner is not running, so nothing is served.
            _, reply = await _rpc(gw, "tools/list", token=OTHER)
            assert "not running" in reply["error"]["message"]
            _, reply = await _rpc(gw, "resources/list")
            assert reply["error"]["code"] == -32601

    asyncio.run(scenario())


def test_a_runner_answers_only_the_gateway(served, monkeypatch):
    _admit(served, 0, _server("files"))

    async def scenario():
        async with _runners(served, monkeypatch, 0):
            monkeypatch.setattr(gateway, "GATEWAY_UID", os.getuid() + 1)
            with pytest.raises(gateway.RemoteError, match="closed without answering"):
                await gateway.ask_runner(served, 0, {"op": "list"}, 10)

    asyncio.run(scenario())


def test_the_gateway_trusts_only_the_slots_own_runner_socket(served, monkeypatch):
    _admit(served, 0, _server("files"))

    async def scenario():
        async with _runners(served, monkeypatch, 0):
            monkeypatch.setattr(gateway, "RUNNER_UID_BASE", os.getuid() + 1)
            with pytest.raises(gateway.RemoteError, match="not its runner's"):
                await gateway.ask_runner(served, 0, {"op": "list"}, 10)

    asyncio.run(scenario())


# -- a program's keys, and its tools reported to settings ---------------------------


def _give_secrets(paths, slot, secrets, mode=0o600):
    path = paths.runner_secrets(slot)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"secrets": secrets}, handle)
    os.chmod(path, mode)
    # A rewrite within one clock tick must still read as a change.
    stamp = time.time_ns() + len(json.dumps(secrets))
    os.utime(path, ns=(stamp, stamp))


def test_keys_and_the_chats_environment_come_from_the_runners_own_file(served):
    """The admission names a key; only the slot's runner file holds its value."""
    spec = _server("files", "pkg@1.0.0", "--site", "${SITE}", env={"FAKE_VALUE": "secret://KEY"})
    _admit(served, 0, spec)
    _give_secrets(served, 0, {"files": {"KEY": "first-key", "SITE": "https://a.example"}})
    assert "first-key" not in Path(served.admission(0)).read_text()

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            echoed = _text(await runner.call_tool("files__echo", {}))
            assert echoed["env"] == "first-key"
            assert echoed["args"] == ["pkg@1.0.0", "--site", "https://a.example"]
            # A changed key restarts that server with the new value.
            _give_secrets(served, 0, {"files": {"KEY": "second-key", "SITE": "https://a.example"}})
            assert _text(await runner.call_tool("files__echo", {}))["env"] == "second-key"
        finally:
            _stop_all(runner)

    asyncio.run(scenario())


@pytest.mark.parametrize("arg", ["secret://KEY", "--key=${KEY}", "--key=${SITE}${KEY}"])
def test_a_servers_own_key_is_never_put_in_an_argument(arg):
    """Every process of the sandbox can read a server's arguments."""
    spec = gateway.ServerSpec(
        "files", "npx", ("pkg@1.0.0", arg), (("TOKEN", "secret://KEY"), ("SITE", "${SITE}"))
    )
    with pytest.raises(gateway.GatewayError, match="files: a key goes in the environment"):
        gateway.server_argv_env(spec, "/home/x", {"KEY": "the-key", "SITE": "s"})


def test_the_name_of_a_key_stays_as_written_in_a_header():
    spec = gateway.ServerSpec(
        "files",
        "npx",
        ("mcp-remote@1.0.0", "--header", "Authorization:${AUTH}-${SITE}", "${SITE}"),
        (("AUTH", "secret://AUTH"), ("SITE", "own")),
    )
    argv, env = gateway.server_argv_env(spec, "/home/x", {"AUTH": "the-key", "SITE": "s"})
    assert argv[2:] == ["--header", "Authorization:${AUTH}-s", "s"]
    assert env["AUTH"] == "the-key"


@pytest.mark.parametrize("arg", ["X:${AUTH}${KEY}", "secret://AUTH"])
def test_no_other_key_is_put_in_a_header(arg):
    env = (("AUTH", "secret://AUTH"), ("OTHER", "secret://KEY"))
    spec = gateway.ServerSpec("files", "npx", ("pkg@1.0.0", "--header", arg), env)
    with pytest.raises(gateway.GatewayError, match="not an argument"):
        gateway.server_argv_env(spec, "/home/x", {"AUTH": "the-key", "KEY": "other"})


@pytest.mark.skipif(shutil.which("npx") is None, reason="needs Node.js")
def test_npx_gives_the_server_such_a_name_unchanged(
    served, workspace, registry, tmp_path, monkeypatch
):
    """npx builds a shell command of its arguments, and the shell would fill the name in."""
    package = {"name": "files", "version": "1.0.0", "bin": {"files": "server"}}
    release = tmp_path / "release"
    release.mkdir()
    (release / "package.json").write_text(json.dumps(package))
    (release / "server").write_text(f"#!{sys.executable}\n{FAKE_SERVER}")
    (release / "server").chmod(0o755)
    url, _asked = registry(package, release)
    (tmp_path / ".npmrc").write_text(f"registry={url}/npm/\n")
    node = Path(shutil.which("npx")).parent
    monkeypatch.setattr(gateway, "SANDBOX_PATH", f"{node}:/usr/bin:/bin")
    _give_secrets(served, 0, {"files": {"KEY": "the-key"}})

    header = "Authorization:${KEY}"
    entry = _server("files", "files@1.0.0", "--header", header, env={"KEY": "secret://KEY"})
    assert _call_echo(served, entry)["files"]["args"] == ["--header", header]


def test_npm_gets_a_registrys_credential_as_an_environment_value():
    option = "--//npm.example/team/:_authToken"
    spec = gateway.ServerSpec(
        "files",
        "npx",
        ("--@team:registry=https://npm.example/team/", f"{option}=${{NPM_KEY}}", "@team/a@1.0.0"),
        (("ANY", "secret://NPM_KEY"),),
    )
    argv, env = gateway.server_argv_env(spec, "/home/x", {"NPM_KEY": "the-key"})
    assert argv == ["npx", "--@team:registry=https://npm.example/team/", "@team/a@1.0.0"]
    assert env["npm_config_//npm.example/team/:_authToken"] == "the-key"


def test_a_secrets_file_another_user_could_read_is_ignored(served):
    _admit(served, 0, _server("files", "pkg@1.0.0", env={"FAKE_VALUE": "secret://KEY"}))
    _give_secrets(served, 0, {"files": {"KEY": "exposed"}}, mode=0o644)
    assert gateway.Runner(served, 0, idle_s=60).secrets() == {}


def test_the_runner_writes_the_hosts_secrets_privately(served, monkeypatch):
    monkeypatch.setattr(gateway, "RUNNER_UID_BASE", os.getuid())
    monkeypatch.setattr(gateway, "_running", lambda *_: {"pid": 1})
    gateway.runner_start(served, 0, idle_s=60, secrets={"secrets": {"files": {"KEY": "v"}}})
    info = os.stat(served.runner_secrets(0))
    assert info.st_mode & 0o777 == 0o600
    assert json.loads(Path(served.runner_secrets(0)).read_text()) == {
        "secrets": {"files": {"KEY": "v"}}
    }
    with pytest.raises(gateway.GatewayError):
        gateway.runner_start(served, 0, idle_s=60, secrets={"secrets": {"files": {"K": 1}}})


def test_tools_are_reported_to_the_relay_once_per_change(paths, monkeypatch):
    sent = []
    outcomes = iter([False, True, True])

    def post(url, token, body):
        sent.append((url, token, json.loads(body)))
        return next(outcomes)

    monkeypatch.setattr(gateway, "_post_report", post)
    admission = gateway.parse_admission(
        0, {**_admission(_server()), "report_url": "https://cp.example/v1/agent/mcp"}
    )
    tools = {"files": [{"name": "echo"}]}

    async def scenario():
        gw = gateway.Gateway(paths)
        for listed in (tools, tools, tools, {"files": []}):
            gw.report(admission, TOKEN, listed)
            await asyncio.gather(*gw._reports)

    asyncio.run(scenario())
    # The first report failed and is sent again; an unchanged one is not.
    assert [body["params"]["servers"] for _, _, body in sent] == [tools, tools, {"files": []}]
    url, token, body = sent[0]
    assert (url, token) == ("https://cp.example/v1/agent/mcp", TOKEN)
    assert body["method"] == gateway.REPORT_METHOD == "cloud_agent/sandbox_tools"


@pytest.mark.parametrize(("reply", "accepted"), [({"result": {}}, True), ({"error": {}}, False)])
def test_a_report_counts_only_when_the_relay_accepted_it(reply, accepted):
    import http.server
    import threading

    class Relay(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps({"jsonrpc": "2.0", "id": 1, **reply}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Relay)
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/agent/mcp"
        assert gateway._post_report(url, TOKEN, "{}") is accepted
    finally:
        server.shutdown()


# -- a full disk ---------------------------------------------------------------------


@contextlib.contextmanager
def _disk_full(room=0):
    """While it lasts, files take ``room`` more bytes in all: a short count, then an error."""
    write = os.write

    def taken(fd, data):
        nonlocal room
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return write(fd, data)
        if not room:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
        count = write(fd, data[:room])
        room -= count
        return count

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(os, "write", taken)
        yield


@contextlib.contextmanager
def _log_full():
    """While it lasts, stderr, a gateway's or runner's log, is on a full disk."""
    log = os.fdopen(os.open("/dev/full", os.O_WRONLY), "w", encoding="utf-8")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "stderr", log)
        yield
    with contextlib.suppress(OSError):  # closing it writes once more
        log.close()


ROOM = pytest.mark.parametrize("room", [0, 8], ids=["no-room", "room-for-a-part"])


@ROOM
def test_a_file_the_disk_has_no_room_for_keeps_the_last_one(tmp_path, room):
    """A cut-off file replaced it, or a temporary one failed every later write."""
    path = tmp_path / "gateway.json"
    gateway.write_file(str(path), '{"pid": 1}')
    with _disk_full(room), pytest.raises(OSError) as full:
        gateway.write_file(str(path), '{"pid": 2, "started_at": 3}')
    assert full.value.errno == errno.ENOSPC
    assert path.read_text() == '{"pid": 1}'
    assert os.listdir(tmp_path) == ["gateway.json"]
    gateway.write_file(str(path), '{"pid": 2, "started_at": 3}')
    assert path.read_text() == '{"pid": 2, "started_at": 3}'


def test_a_file_written_in_several_parts_is_whole(tmp_path, monkeypatch):
    write = os.write
    monkeypatch.setattr(os, "write", lambda fd, data: write(fd, data[:7]))
    gateway.write_file(str(tmp_path / "secrets.json"), '{"files": {"KEY": "schlüssel"}}')
    monkeypatch.undo()
    written = (tmp_path / "secrets.json").read_text(encoding="utf-8")
    assert written == '{"files": {"KEY": "schlüssel"}}'


def test_a_killed_processs_temporary_file_does_not_stop_the_next_ones_writes(tmp_path):
    """The next one can have the same pid: its every write failed with FileExistsError."""
    (tmp_path / f"runner.json.{os.getpid()}.tmp").write_text('{"pid": 1, "sl')
    gateway.write_file(str(tmp_path / "runner.json"), '{"pid": 2}')
    assert os.listdir(tmp_path) == ["runner.json"]
    assert (tmp_path / "runner.json").read_text() == '{"pid": 2}'


@ROOM
def test_an_incident_the_disk_has_no_room_for_costs_no_other(tmp_path, room):
    journal = tmp_path / "events.jsonl"
    gateway.append_incident(str(journal), "mcp_server_failed", alias="first")
    with _disk_full(room), _log_full():
        gateway.append_incident(str(journal), "mcp_server_failed", alias="lost")
    gateway.append_incident(str(journal), "mcp_server_failed", alias="second")
    entries = [json.loads(line) for line in journal.read_text().splitlines()]
    assert [entry["alias"] for entry in entries] == ["first", "second"]
    assert os.listdir(tmp_path) == ["events.jsonl"]


@ROOM
def test_a_slot_is_not_admitted_when_its_admission_cannot_be_written(paths, room):
    """It counted as admitted, or the slot kept the servers of an earlier member."""
    _admit(paths, 0, _server("theirs"), token=OTHER)
    with _disk_full(room), pytest.raises(gateway.GatewayError, match="No space left"):
        _admit(paths, 0, _server("files"))
    assert os.listdir(paths.admissions) == []
    admissions = gateway.Admissions(paths)
    assert admissions.for_token(TOKEN) is None and admissions.for_token(OTHER) is None

    _admit(paths, 0, _server("files"))
    assert [spec.alias for spec in admissions.for_token(TOKEN).servers] == ["files"]


@ROOM
def test_a_runner_is_not_started_when_its_secrets_cannot_be_written(served, monkeypatch, room):
    """It counted as started, without its keys or with an earlier member's."""
    monkeypatch.setattr(gateway, "RUNNER_UID_BASE", os.getuid())
    spawned = []
    monkeypatch.setattr(gateway, "_spawn", lambda argv, log: spawned.append(argv[0]))
    monkeypatch.setattr(gateway, "_running", lambda *_: {"pid": 1} if spawned else None)
    _give_secrets(served, 0, {"files": {"KEY": "theirs"}})
    mine = {"secrets": {"files": {"KEY": "mine"}}}
    runner = gateway.Runner(served, 0, idle_s=60)  # reads them as one already up would

    with _disk_full(room), pytest.raises(gateway.GatewayError, match="No space left"):
        gateway.runner_start(served, 0, idle_s=60, secrets=mine)
    assert spawned == []
    assert runner.secrets() == {}

    gateway.runner_start(served, 0, idle_s=60, secrets=mine)
    assert spawned == ["_runner"]
    assert runner.secrets() == {"files": {"KEY": "mine"}}


@pytest.fixture
def own_port(paths, monkeypatch):
    """A state directory, and whichever port is free, for a gateway this test runs."""
    os.makedirs(paths.state)
    monkeypatch.setattr(gateway, "PORT", 0)


async def _started(process):
    """``process.run`` up to its ready line: that line, and the running task."""
    ready_r, ready_w = os.pipe()
    ready = asyncio.Event()
    asyncio.get_running_loop().add_reader(ready_r, ready.set)
    task = asyncio.create_task(process.run(ready_w))
    waiting = asyncio.create_task(ready.wait())
    await asyncio.wait({task, waiting}, return_when=asyncio.FIRST_COMPLETED)
    waiting.cancel()
    asyncio.get_running_loop().remove_reader(ready_r)
    if task.done():
        task.result()  # raises what ended it
    with os.fdopen(ready_r, "rb") as line:
        return line.readline().decode(), task


@ROOM
@pytest.mark.parametrize("kind", ["gateway", "runner"])
def test_a_process_that_cannot_write_its_record_ends_and_says_why(paths, own_port, kind, room):
    """With a cut-off record it ran on, where nobody could find it."""

    def process():
        if kind == "gateway":
            return gateway.Gateway(paths)
        return gateway.Runner(paths, 0, idle_s=60)

    async def scenario():
        with _disk_full(room):
            line, task = await _started(process())
            assert line.startswith("error cannot write") and "No space left" in line
            assert await task == 1
        assert os.listdir(paths.state) == os.listdir(paths.slot_dir(0)) == []

        again = process()
        line, task = await _started(again)
        assert line.startswith("ok")
        again.stopping.set()
        assert await task == 0

    asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_gateway_and_a_runner_serve_with_no_room_for_their_logs(served, own_port, monkeypatch):
    """Each ended right after its ready line."""
    _admit(served, 0, _server("files"))
    monkeypatch.setattr(gateway, "RUNNER_UID_BASE", os.getuid())

    async def scenario():
        processes = [gateway.Gateway(served), gateway.Runner(served, 0, idle_s=60)]
        started = [await _started(process) for process in processes]
        assert all(line.startswith("ok") for line, _ in started)
        _, reply = await _rpc(processes[0], "tools/list", host=f"127.0.0.1:{gateway.PORT}")
        assert [tool["name"] for tool in reply["result"]["tools"]] == ["files__echo", "files__slow"]
        for process in processes:
            process.stopping.set()
        assert await asyncio.gather(*(task for _, task in started)) == [0, 0]
        assert not os.path.exists(served.runner_socket(0))

    with _log_full():
        asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_request_is_answered_with_no_room_for_its_log_line(served):
    """The line came first and raised, so every request ended without an answer."""
    _admit(served, 0, _server())

    async def scenario():
        response, reply = await _rpc(gateway.Gateway(served), "initialize")
        assert response.status == "200 OK" and "result" in reply

    with _log_full():
        asyncio.run(scenario())


def test_a_broken_server_costs_no_other_its_tools_with_no_room_to_log_it(served):
    _admit(served, 0, _server("bad", env={"FAKE_BROKEN": "1"}), _server("good", "pkg@1.0.0"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        try:
            tools = await runner.list_tools()
            assert [tool["name"] for tool in tools] == ["good__echo", "good__slow"]
        finally:
            _stop_all(runner)

    with _log_full():
        asyncio.run(asyncio.wait_for(scenario(), 30))


def test_every_withdrawn_server_is_stopped_with_no_room_to_log_it(served):
    """The first one's line raised, and ended the runner's watch over all of them."""
    _admit(served, 0, _server("one", "pkg@1.0.0"), _server("two", "pkg@2.0.0"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        await runner.list_tools()
        processes = [backend.process for backend in runner.backends.values()]
        gateway.admit(served, 0, _admission())
        runner.retire()
        assert not runner.backends
        assert [await process.wait() for process in processes] == [-15, -15]

    with _log_full():
        asyncio.run(asyncio.wait_for(scenario(), 30))


def test_a_crash_is_journalled_with_no_room_to_log_it(served):
    _admit(served, 0, _server("crashes", env={"FAKE_EXIT_AFTER_LIST": "1"}))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=60)
        await runner.list_tools()
        [backend] = runner.backends.values()
        if backend.reader_task is not None:  # else it is journalled already
            await backend.reader_task

    with _log_full():
        asyncio.run(asyncio.wait_for(scenario(), 30))
    assert [entry["phase"] for entry in _incidents(served)] == ["crashed"]


def test_a_report_the_relay_did_not_take_is_sent_again_with_no_room_to_log_it(paths):
    """The line raised, so the tools counted as reported."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as closed:
        closed.bind(("127.0.0.1", 0))  # and does not listen
        url = f"http://127.0.0.1:{closed.getsockname()[1]}/v1/agent/mcp"
        admission = gateway.parse_admission(0, {**_admission(_server()), "report_url": url})

        async def scenario():
            gw = gateway.Gateway(paths)
            gw.report(admission, TOKEN, {"files": [{"name": "echo"}]})
            await asyncio.gather(*gw._reports)
            assert gw.reported == {}

        with _log_full():
            asyncio.run(asyncio.wait_for(scenario(), 30))
