"""The sandbox's MCP gateway: admissions, slot runners, and serving stdio servers over HTTP."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import time
from importlib.machinery import SourceFileLoader
from pathlib import Path

import pytest

from cloud_agent.mcp.protocol import presented_name
from cloud_agent_host.container.chat_sandbox_models import MCP_RUNNER_UID_BASE, MCP_SERVICE_UID
from cloud_agent_shared.sandbox_mcp import (
    ALIAS_PATTERN,
    SANDBOX_MCP_COMMANDS,
    SANDBOX_MCP_TOKEN_PREFIX,
    SANDBOX_MCP_URL,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
GATEWAY = REPO_ROOT / "deploy" / "sandbox" / "cloud-agent-mcp"
DOCKERFILE = REPO_ROOT / "deploy" / "sandbox" / "Dockerfile.agent-sandbox"
#: Members' gateway tokens (cloud_agent_host.sandbox_mcp.gateway_token).
TOKEN = "asm.member-gateway-token-" + "7" * 24
OTHER = "asm.other-member-token-" + "9" * 24
#: A member's relay credential: what its CLI sends the relay, and never this gateway.
RELAY_CREDENTIAL = "amr.member-relay-credential-" + "5" * 24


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
    assert gateway.GATEWAY_UID == MCP_SERVICE_UID
    assert gateway.RUNNER_UID_BASE == MCP_RUNNER_UID_BASE
    assert gateway.ADMISSION_OWNER_UID == 0
    assert gateway.TOKEN_PREFIX == SANDBOX_MCP_TOKEN_PREFIX


@pytest.mark.parametrize(
    ("alias", "tool"),
    [
        ("playwright", "browser_navigate"),
        ("mcp12", "browser_click"),
        ("mcp", "tool"),
        ("a-b", "do.it"),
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
        _admission(_server(command="/usr/local/bin/npx")),
        _admission(_server(alias="a__b")),
        _admission(_server(alias="-x")),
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


def test_a_relay_credential_opens_nothing_here_even_where_an_admission_names_it(paths):
    """SBX-1: the gateway took a member's relay credential, which opens the relay too.

    A CLI sends it to the relay alone, and a gateway token never looks like
    one, so it is refused before any admission is compared.
    """
    _admit(paths, 0, _server("one"), token=RELAY_CREDENTIAL)
    admissions = gateway.Admissions(paths)
    assert admissions.get(0) is not None
    assert admissions.for_token(RELAY_CREDENTIAL) is None

    async def scenario():
        response, _ = await _rpc(gateway.Gateway(paths), "ping", token=RELAY_CREDENTIAL)
        assert response.status == "401 Unauthorized"

    asyncio.run(scenario())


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


# -- who listens on the gateway's address ------------------------------------------


def _table(tmp_path, name, *sockets):
    """A socket table as the kernel writes one: a header, then a line per socket."""
    path = tmp_path / name
    lines = [
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt"
        "   uid  timeout inode"
    ]
    for number, (local, remote, state, uid) in enumerate(sockets):
        lines.append(
            f"   {number}: {local} {remote} {state} 00000000:00000000 00:00000000 00000000"
            f" {uid:>5}        0 {9000 + number} 1 0000000000000000 100 0 0 10 0"
        )
    path.write_text("\n".join(lines) + "\n")
    return str(path)


def test_the_kernels_tables_say_who_listens_on_a_port(tmp_path):
    v4 = _table(
        tmp_path,
        "tcp",
        ("0100007F:BAB9", "00000000:0000", "0A", 10003),
        ("0100007F:BAB9", "0100007F:9C40", "01", 11001),  # a connection, not a listener
        ("00000000:1F90", "00000000:0000", "0A", 11001),  # another port
    )
    v6 = _table(tmp_path, "tcp6", ("0" * 32 + ":BAB9", "0" * 32 + ":0000", "0A", 11002))
    absent = str(tmp_path / "no-ipv6")

    assert gateway.listeners(47801, (v4, v6, absent)) == [("0100007F", 10003), ("0" * 32, 11002)]


def test_the_kernel_names_this_user_as_its_own_listeners_owner():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        assert ("0100007F", os.getuid()) in gateway.listeners(port)


_MAPPED_LOOPBACK = "0000000000000000FFFF0000" + "0100007F"


@pytest.mark.parametrize(
    ("held", "refusal"),
    [
        ([("0100007F", "gateway")], None),
        # Addresses a connection to 127.0.0.1 never reaches: 127.0.0.2 and ::1.
        (
            [
                ("0100007F", "gateway"),
                ("0200007F", "member"),
                ("00000000000000000000000001000000", "member"),
            ],
            None,
        ),
        ([], "not listening"),
        # A member got there first: the gateway could not listen at all.
        ([("0100007F", "member")], "also listens"),
        # A member listening where a connection to the address can land.
        ([("0100007F", "gateway"), ("00000000", "member")], "also listens"),
        ([("0100007F", "gateway"), ("0" * 32, "member")], "also listens"),
        ([("0100007F", "gateway"), (_MAPPED_LOOPBACK, "member")], "also listens"),
    ],
)
def test_the_gateway_counts_as_started_only_alone_on_its_address(monkeypatch, held, refusal):
    uids = {"gateway": os.getuid(), "member": os.getuid() + 1001}
    sockets = [(address, uids[who]) for address, who in held]
    monkeypatch.setattr(gateway, "listeners", lambda port: sockets if port == 47801 else [])
    if refusal is None:
        gateway.confirm_listener()
    else:
        with pytest.raises(gateway.GatewayError, match=refusal):
            gateway.confirm_listener()


def test_a_gateway_start_fails_while_another_user_listens_on_its_address(paths, monkeypatch):
    """Its own record says it runs; the kernel says who would take a CLI's connection."""
    monkeypatch.setattr(gateway, "_running", lambda *_: {"pid": 1})
    monkeypatch.setattr(gateway, "listeners", lambda _port: [("00000000", os.getuid() + 1)])
    with pytest.raises(gateway.GatewayError, match="also listens"):
        gateway.service_start(paths)


# -- the relay credential the gateway reports with --------------------------------------


def _bound(token=TOKEN, credential=RELAY_CREDENTIAL):
    return {"token_sha256": hashlib.sha256(token.encode()).hexdigest(), "credential": credential}


def test_the_gateway_keeps_each_relay_credential_to_itself_and_drops_stale_ones(paths, monkeypatch):
    monkeypatch.setattr(gateway, "_running", lambda *_: {"pid": 1})
    confirmed = []
    monkeypatch.setattr(gateway, "confirm_listener", lambda: confirmed.append(True))
    _admit(paths, 0, _server("one"))
    _admit(paths, 1, _server("two"), token=OTHER)

    gateway.service_start(paths, 1, _bound(OTHER, "amr.other-relay-credential"))
    gateway.service_start(paths, 0, _bound())

    assert os.stat(paths.state).st_mode & 0o777 == 0o700
    assert os.stat(paths.report_credential(0)).st_mode & 0o777 == 0o600
    assert gateway.read_report_credential(paths.report_credential(0)) == (
        _bound()["token_sha256"],
        RELAY_CREDENTIAL,
    )
    assert os.path.exists(paths.report_credential(1))
    assert len(confirmed) == 2  # every start asks the kernel who listens
    # Slot 1 passes to another member: its earlier member's goes at the next start.
    _admit(paths, 1, _server("two"), token="asm.next-member-token-" + "3" * 24)
    gateway.service_start(paths, 0, _bound())
    assert not os.path.exists(paths.report_credential(1))
    # A start for a slot needs its credential, one printable token.
    for document in (None, {"token_sha256": "0" * 64}, _bound(credential="two words")):
        with pytest.raises(gateway.GatewayError):
            gateway.service_start(paths, 0, document)


def test_service_start_reads_a_slots_relay_credential_on_stdin_never_as_an_argument(
    monkeypatch,
):
    started = []
    monkeypatch.setattr(
        gateway,
        "service_start",
        lambda _paths, slot=None, report=None: started.append((slot, report)) or {},
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(_bound())))
    assert gateway.main(["cloud-agent-mcp", "service", "start", "3"]) == 0
    monkeypatch.setattr(sys, "stdin", io.StringIO("not read"))
    assert gateway.main(["cloud-agent-mcp", "service", "start"]) == 0
    assert started == [(3, _bound()), (None, None)]
    assert gateway.main(["cloud-agent-mcp", "service", "start", "3", RELAY_CREDENTIAL]) == 64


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
        if name == "slow":
            time.sleep(float(message["params"]["arguments"].get("s", 1)))
        text = json.dumps({"args": sys.argv[1:], "arguments": message["params"]["arguments"],
                           "env": os.environ.get("FAKE_VALUE", ""), "tool": name})
        result = {"content": [{"type": "text", "text": text}]}
    else:
        print(json.dumps({"jsonrpc": "2.0", "id": message["id"],
                          "error": {"code": -32601, "message": "no"}}), flush=True)
        continue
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


def test_a_running_call_is_never_retired_as_idle(served):
    """Codex's P2: a 25-minute call was killed after the 15-minute idle timeout."""
    _admit(served, 0, _server("files"))

    async def scenario():
        runner = gateway.Runner(served, 0, idle_s=0.2)
        try:
            await runner.list_tools()
            call = asyncio.create_task(runner.call_tool("files__slow", {"s": 1.5}))
            for _ in range(6):
                await asyncio.sleep(0.25)
                runner.retire()  # well past idle_s, with the call still running
            assert _text(await call)["tool"] == "slow"
            [backend] = runner.backends.values()
            assert backend.alive and backend.active == 0
            await asyncio.sleep(0.3)
            runner.retire()
            assert not backend.alive  # idle now, and stopped
        finally:
            _stop_all(runner)

    asyncio.run(scenario())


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
    # Each names the member it happened to by its gateway token's digest, as
    # the admission held it then: the host never guesses from the slot.
    assert {entry["member"] for entry in entries} == {hashlib.sha256(TOKEN.encode()).hexdigest()}
    assert [entry["seq"] for entry in entries] == list(range(1, len(entries) + 1))
    assert len({entry["journal"] for entry in entries}) == 1
    assert os.stat(served.runner_incidents(0)).st_mode & 0o777 == 0o640


# -- whose failure it was, from the real journal ----------------------------------------

OLD_TOKEN = "asm.old-member-token-" + "1" * 24
NEW_TOKEN = "asm.new-member-token-" + "2" * 24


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
    return [(row["thread_id"], row["details"]["phase"]) for row in observer.pending("sb")]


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


def _give_relay_credential(paths, slot, document, mode=0o600):
    """As ``service start <slot>`` stores it: in the gateway's own directory."""
    gateway.ensure_private_dir(paths.state)
    gateway.write_file(paths.report_credential(slot), json.dumps(document), mode)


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
    _give_relay_credential(paths, 0, _bound())
    tools = {"files": [{"name": "echo"}]}

    async def scenario():
        gw = gateway.Gateway(paths)
        for listed in (tools, tools, tools, {"files": []}):
            gw.report(admission, listed)
            await asyncio.gather(*gw._reports)

    asyncio.run(scenario())
    # The first report failed and is sent again; an unchanged one is not.
    assert [body["params"]["servers"] for _, _, body in sent] == [tools, tools, {"files": []}]
    url, token, body = sent[0]
    # With the relay credential the host gave, never the token the CLI sent here.
    assert (url, token) == ("https://cp.example/v1/agent/mcp", RELAY_CREDENTIAL)
    assert body["method"] == gateway.REPORT_METHOD == "cloud_agent/sandbox_tools"


def test_a_slots_tools_are_reported_only_with_the_credential_given_for_its_admission(
    paths, monkeypatch
):
    sent = []
    monkeypatch.setattr(gateway, "_post_report", lambda _url, token, _body: not sent.append(token))
    admission = gateway.parse_admission(
        0, {**_admission(_server()), "report_url": "https://cp.example/v1/agent/mcp"}
    )

    def report():
        async def scenario():
            gw = gateway.Gateway(paths)
            gw.report(admission, {"files": []})
            await asyncio.gather(*gw._reports)

        asyncio.run(scenario())

    report()  # none given yet
    _give_relay_credential(paths, 0, _bound(token=OTHER))  # the slot's earlier member's
    report()
    _give_relay_credential(paths, 0, _bound(), mode=0o640)  # one others could read
    report()
    assert sent == []
    _give_relay_credential(paths, 0, _bound())
    report()
    assert sent == [RELAY_CREDENTIAL]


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
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/v1/agent/mcp"
        assert gateway._post_report(url, TOKEN, "{}") is accepted
    finally:
        server.shutdown()
