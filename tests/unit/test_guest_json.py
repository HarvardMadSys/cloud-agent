"""JSON a sandbox wrote, nested past what ``json.loads`` follows, is malformed JSON."""

from __future__ import annotations

import json
import os
import random
import resource
import shutil
import subprocess
import sys
import time
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_host import native_memories, sandbox_incidents, ssh_access
from cloud_agent_host.cli_events.request_meter import MeterRecords
from cloud_agent_host.container import member_preparation
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import RetainedChatFailStopped
from cloud_agent_host.driver_errors import DriverError
from cloud_agent_host.guest_json import load_guest_json
from cloud_agent_host.manager_api.sandbox_incident_routes import DRAIN_TIMEOUT_S
from cloud_agent_host.member_setup import other_plugins
from cloud_agent_host.member_setup.plugins import member_installer
from cloud_agent_host.network.guest_network_check import GuestNetworkCheckMixin
from cloud_agent_host.observe import guest_observer
from cloud_agent_host.observe.member_resources import ExitTracker, parse_window_samples
from cloud_agent_host.resident.resident_transport import ResidentTransportFactory
from cloud_agent_host.runtimes.claude import member as claude_member
from cloud_agent_host.runtimes.codex import member as codex_member
from cloud_agent_host.sandbox_incidents import (
    BROWSER_JOURNAL,
    DRAIN_REPLY_MAX_BYTES,
    DRAIN_SCRIPT,
    MAX_DRAIN_BYTES,
    MemberCredentials,
    SandboxIncidents,
    slot_journal,
)
from cloud_agent_host.workspace import retained_workspace
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.protocol_compat.messages_chat import _normalize_tool_input
from cloud_agent_shared.request_prefix import RECORD_MARKER, read_record
from cloud_agent_shared.sandbox_incidents import parse_incidents

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.launch.facets import ResidentLaunch

REPO_ROOT = Path(__file__).resolve().parents[2]
#: Deeper than any supported Python's ``json`` follows.
DEPTH = 100_000
NESTED = "[" * DEPTH + "]" * DEPTH
#: The journals the fuzz test writes: the browser's and four slots'.
_FUZZED = [BROWSER_JOURNAL, *(slot_journal(slot) for slot in range(4))]
#: As deep, inside an object, as a record of a journal would be.
NESTED_RECORD = '{"journal":"j","seq":2,"x":' + NESTED + "}"
SPEC = ChatSandboxSpec(
    thread_id="athr_01", sandbox_id="asbx_01", generation=3, runtime_id="claude-code"
)


def _pythons() -> list[str]:
    """This interpreter, and Python 3.11, the sandbox image's, where there is one."""
    older = shutil.which("python3.11")
    return [sys.executable, *([older] if older else [])]


@pytest.fixture(params=_pythons(), ids=lambda path: Path(path).name)
def python(request: pytest.FixtureRequest) -> str:
    return request.param


class _Answers:
    """A manager whose every exec prints ``stdout``."""

    backend = SimpleNamespace(uid=1000, gid=1000, runtime="runc")

    def __init__(self, stdout: str, returncode: int = 0, stderr: bytes = b"") -> None:
        self._result = subprocess.CompletedProcess([], returncode, stdout.encode(), stderr)

    def exec_capture(self, *_args: Any, **_options: Any) -> subprocess.CompletedProcess[bytes]:
        return self._result


def _launch(runtime_id: str) -> ResidentLaunch:
    return SimpleNamespace(  # type: ignore[return-value]
        slot_id=0, thread_id="athr_01", runtime_id=runtime_id
    )


def test_the_input_is_past_what_json_follows() -> None:
    with pytest.raises(RecursionError):
        json.loads(NESTED)


@pytest.mark.parametrize("raw", [NESTED, "{", b"\xff", "9" * 5000])
def test_everything_unreadable_is_a_value_error(raw: str | bytes) -> None:
    with pytest.raises(ValueError):
        load_guest_json(raw)


def test_readable_json_is_what_json_loads_answers() -> None:
    assert load_guest_json('{"a": [1, null]}') == load_guest_json(b'{"a": [1, null]}')
    assert load_guest_json('{"a": [1, null]}') == {"a": [1, None]}


# -- the incident journals -------------------------------------------------------


def _line(seq: int, **fields: Any) -> str:
    return json.dumps({"journal": "j", "seq": seq, **fields})


def _drain(python: str, request: dict[str, Any]) -> dict[str, list[str]]:
    done = subprocess.run(
        [python, "-I", "-c", DRAIN_SCRIPT],
        input=json.dumps({"known": {}, "budget": MAX_DRAIN_BYTES, **request}).encode(),
        capture_output=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-500:]
    return json.loads(done.stdout)


@pytest.mark.parametrize(
    "bad",
    [
        NESTED_RECORD.encode(),
        # ``int`` of an infinity is an OverflowError.
        b'{"journal":"j","seq":1e999}',
        b"\xff\xfe not UTF-8",
        b"not JSON",
    ],
    ids=["nested", "infinite", "not-utf8", "not-json"],
)
def test_a_line_the_drain_cannot_read_costs_only_itself(
    tmp_path: Path, python: str, bad: bytes
) -> None:
    slot, browser = tmp_path / "slot.jsonl", tmp_path / "browser.jsonl"
    slot.write_bytes(b"\n".join([_line(1).encode(), bad, _line(3).encode()]) + b"\n")
    browser.write_text(_line(7) + "\n")

    out = _drain(python, {"journals": {str(slot): ["j", 0], str(browser): ["", 0]}})

    assert [json.loads(line)["seq"] for line in out[str(slot)]] == [1, 3]
    assert [json.loads(line)["seq"] for line in out[str(browser)]] == [7]


def _seqs(lines: list[str]) -> list[int]:
    return [json.loads(line)["seq"] for line in lines]


def test_a_line_too_large_to_print_is_passed_over(tmp_path: Path, python: str) -> None:
    """Kept for the next drain, it would stop its journal and every one after it."""
    browser, slot = tmp_path / "browser.jsonl", tmp_path / "slot.jsonl"
    browser.write_text("\n".join([_line(1, x="x" * 600_000), _line(2)]) + "\n")
    slot.write_text(_line(5) + "\n")

    out = _drain(python, {"journals": {str(browser): ["", 0], str(slot): ["", 0]}})

    assert (_seqs(out[str(browser)]), _seqs(out[str(slot)])) == ([2], [5])


def test_a_busy_journal_leaves_the_others_their_share(tmp_path: Path, python: str) -> None:
    """What did not fit is read by the next drains, in order, none of it twice."""
    busy, quiet = tmp_path / "busy.jsonl", tmp_path / "quiet.jsonl"
    busy.write_text("".join(_line(seq, x="x" * 1000) + "\n" for seq in range(1, 1001)))
    quiet.write_text(_line(1) + "\n")

    cursor, seen = 0, []
    for _ in range(10):
        out = _drain(
            python,
            {"journals": {str(busy): ["j", cursor], str(quiet): ["", 0]}, "budget": 512 * 1024},
        )
        assert _seqs(out[str(quiet)]) == [1]
        assert sum(len(json.dumps(line)) for lines in out.values() for line in lines) <= 512 * 1024
        seen += _seqs(out[str(busy)])
        cursor = seen[-1]
    assert seen == list(range(1, 1001))


def test_lines_the_host_takes_no_place_from_use_no_share(tmp_path: Path, python: str) -> None:
    """Printed, they would never move the cursor, and would be printed for good."""
    path = tmp_path / "slot.jsonl"
    padding = "x" * 1000
    bad = [
        json.dumps({"journal": "j", "seq": "1", "x": padding}),
        json.dumps({"journal": 7, "seq": 1, "x": padding}),
        json.dumps({"seq": 1, "x": padding}),
        json.dumps({"journal": "j", "seq": True, "x": padding}),
        json.dumps({"journal": "j", "seq": 10**300, "x": padding}),
        json.dumps({"journal": "j" * 65, "seq": 1, "x": padding}),
    ]
    path.write_text("\n".join([*(bad * 300), _line(3)]) + "\n")

    assert _seqs(_drain(python, {"journals": {str(path): ["", 0]}})[str(path)]) == [3]


def test_a_journal_read_to_its_end_is_not_read_again(tmp_path: Path, python: str) -> None:
    """Lines under another journal's name are behind the cursor by their place in the file."""
    path = tmp_path / "slot.jsonl"
    other = json.dumps({"journal": "other", "seq": 9})
    path.write_text("\n".join([_line(1), other, _line(2)]) + "\n")

    assert _drain(python, {"journals": {str(path): ["j", 2]}})[str(path)] == []


@pytest.mark.parametrize("planted", ["fifo", "device", "directory", "endless-line", "large"])
def test_whatever_is_planted_at_one_path_the_others_are_read(
    tmp_path: Path, python: str, planted: str
) -> None:
    bad, slot = tmp_path / "bad.jsonl", tmp_path / "slot.jsonl"
    slot.write_text(_line(1) + "\n")
    if planted == "fifo":
        os.mkfifo(bad)
    elif planted == "device":
        bad.symlink_to("/dev/zero")
    elif planted == "directory":
        bad.mkdir()
    else:
        # Sparse: no newline for four gigabytes, or a large file of tiny lines.
        with bad.open("wb") as handle:
            if planted == "large":
                handle.write(b"0\n" * (32 * 1024 * 1024))
            else:
                handle.truncate(4 * 1024**3)

    def limited() -> None:
        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))

    done = subprocess.run(
        [python, "-I", "-c", DRAIN_SCRIPT],
        input=json.dumps(
            {
                "journals": {str(bad): ["", 0], str(slot): ["", 0]},
                "known": {},
                "budget": MAX_DRAIN_BYTES,
            }
        ).encode(),
        capture_output=True,
        check=False,
        preexec_fn=limited,
        timeout=DRAIN_TIMEOUT_S,
    )

    assert done.returncode == 0, done.stderr[-500:]
    assert _seqs(json.loads(done.stdout)[str(slot)]) == [1]


def _incidents(read: Callable[[str, bytes], bytes], slots: int = 1) -> SandboxIncidents:
    members = MemberCredentials()
    for slot in reversed(range(slots)):
        members.admitted("sb", "digest" if slot == 0 else f"other{slot}", thread_id="t", slot=slot)
    incidents = SandboxIncidents(read_journals=read, members=members)
    incidents.sync([{"sandbox_id": "sb", "container_id": "c" * 64, "running": True}], {})
    return incidents


def test_the_host_drains_past_a_nested_line() -> None:
    lines = [NESTED_RECORD, _line(3, kind="browser_crashed", exit_code=1)]
    incidents = _incidents(lambda *_: json.dumps({BROWSER_JOURNAL: lines}).encode())

    assert incidents.drain("sb") == 1
    assert [row["kind"] for row in incidents.outbox.pending("sb")] == ["browser_crashed"]
    # The cursor is past both lines.
    assert incidents.drain("sb") == 0


def test_a_nested_drain_reply_is_no_reply() -> None:
    assert _incidents(lambda *_: NESTED_RECORD.encode()).drain("sb") == 0


#: A credential digest as the slot's admission names it, and a failure served to it.
_FAILURE = {"kind": "mcp_server_failed", "member": "digest", "alias": "docs", "phase": "start"}


@pytest.mark.parametrize(
    "bad",
    [
        {"ts": 10**400},
        {"journal": "\u00e9"},
        {"journal": "\ud800"},
        {"alias": "\ud800"},
        {"phase": ["start"]},
        {"member": {"a": 1}},
        {"exit_code": 10**400},
    ],
    ids=lambda bad: "-".join(bad) + "-" + ascii(next(iter(bad.values())))[:6],
)
def test_a_bad_row_costs_the_rows_read_with_it_nothing(bad: dict[str, Any]) -> None:
    hostile = json.dumps({"journal": "j", "seq": 1, **_FAILURE, **bad})
    reply = {
        BROWSER_JOURNAL: [json.dumps({"journal": "b", "seq": 1, **bad, "kind": "browser_crashed"})],
        slot_journal(0): [hostile, json.dumps({"journal": "k", "seq": 2, **_FAILURE})],
    }
    incidents = _incidents(lambda *_: json.dumps(reply).encode())

    assert incidents.drain("sb") == 3

    rows = incidents.outbox.pending("sb")
    failures = [row for row in rows if row["kind"].startswith("mcp_server_failed")]
    assert failures and failures[-1]["details"]["alias"] == "docs"
    # Every row can be stored: a beat is not held back by one of them.
    assert len(parse_incidents(json.loads(json.dumps(rows)))) == len(rows)


def test_one_journal_cannot_use_up_an_event_of_another() -> None:
    """A slot's server can read the browser's journal, and so knows its next line's name."""
    reply = {
        BROWSER_JOURNAL: [json.dumps({"journal": "b", "seq": 1, "kind": "browser_crashed"})],
        slot_journal(0): [json.dumps({"journal": "b", "seq": 1, **_FAILURE})],
    }
    incidents = _incidents(lambda *_: json.dumps(reply).encode())

    incidents.drain("sb")

    assert [row["kind"] for row in incidents.outbox.pending("sb")] == [
        "browser_crashed",
        "mcp_server_failed",
    ]


def test_a_file_of_many_journal_names_is_still_read_to_its_end(tmp_path: Path, python: str) -> None:
    """More names than the host remembers: reading goes on from its place in the file."""
    path = tmp_path / "browser.jsonl"
    lines = [json.dumps({"journal": f"n{n}", "seq": 1, "x": "x" * 3000}) for n in range(500)]
    path.write_text("\n".join([*lines, _line(1, kind="browser_crashed")]) + "\n")

    def read(_sandbox: str, request: bytes) -> bytes:
        asked = json.loads(request)
        for part in ("journals", "known"):
            asked[part] = {
                str(path): value for name, value in asked[part].items() if name == BROWSER_JOURNAL
            }
        return json.dumps({BROWSER_JOURNAL: _drain(python, asked)[str(path)]}).encode()

    incidents = _incidents(read)
    drained = [incidents.drain("sb") for _ in range(6)]

    assert (sum(drained), drained[-1]) == (501, 0)
    assert [row["kind"] for row in incidents.outbox.pending("sb")] == ["browser_crashed"]


def _former_id(container_id: str, path: str, journal: str, seq: int) -> str:
    """The id each journal's lines had before an id named the slot."""
    del path
    return f"journal:{container_id[:12]}:{journal[:16]}:{seq}"


_ID = sandbox_incidents._journal_incident_id


@pytest.mark.parametrize(
    ("before", "after", "age"),
    [
        (_former_id, _ID, 60.0),
        (_former_id, _ID, 3 * 86400.0),
        (_ID, _ID, 60.0),
        (_ID, _former_id, 60.0),
    ],
    ids=["upgrade", "upgrade-days-old", "restart", "rollback"],
)
def test_a_line_read_by_a_new_sandbox_manager_is_not_a_second_event(
    monkeypatch: pytest.MonkeyPatch, before: Any, after: Any, age: float
) -> None:
    """Cursors are in memory, so each manager reads a journal from its start."""
    then = time.time() - age
    crash = {"journal": "0123456789abcdef", "ts": then, "kind": "browser_crashed"}
    failure = {**_FAILURE, "journal": "fedcba9876543210", "ts": then}
    reply = {
        BROWSER_JOURNAL: [json.dumps({**crash, "seq": 1})],
        slot_journal(0): [json.dumps({**failure, "seq": 1, "member": "first residency"})],
    }
    stored: list[str] = []

    def manager(incident_id: Any, digest: str) -> list[str]:
        """What one sandbox manager's beats add to the control plane's rows."""
        monkeypatch.setattr(sandbox_incidents, "_journal_incident_id", incident_id)
        members = MemberCredentials()
        members.admitted("sb", digest, thread_id="t", slot=0)
        incidents = SandboxIncidents(
            read_journals=lambda *_: json.dumps(reply).encode(), members=members
        )
        incidents.sync([{"sandbox_id": "sb", "container_id": "c" * 64, "running": True}], {})
        incidents.drain("sb")
        new = [row for row in incidents.outbox.pending("sb") if row["incident_id"] not in stored]
        stored.extend(row["incident_id"] for row in new)
        return [row["kind"] for row in new]

    assert manager(before, "first residency") == ["browser_crashed", "mcp_server_failed"]
    assert manager(after, "second residency") == []

    reply[slot_journal(0)].append(json.dumps({**failure, "seq": 2, "member": "second residency"}))
    assert manager(after, "second residency") == ["mcp_server_failed"]


def test_no_slot_line_has_the_id_of_a_browser_line() -> None:
    """A browser's id has one part fewer: no journal's name brings a colon into it."""
    names = ["0123456789abcdef", "slot0", "slot0:x", "a:b", "x" * 16, "x" * 17, "\u00e9", "\ud800"]
    browser = {_ID("c" * 64, BROWSER_JOURNAL, name, seq) for name in names for seq in (0, 1)}
    slots = {
        _ID("c" * 64, slot_journal(slot), name, seq)
        for slot in (0, 1)
        for name in names
        for seq in (0, 1)
    }

    assert (len(browser), len(slots)) == (len(names) * 2, len(names) * 4)
    assert not browser & slots
    assert {len(incident_id.split(":")) for incident_id in browser} == {4}
    assert {len(incident_id.split(":")) for incident_id in slots} == {5}


def _hostile_line(rng: random.Random) -> bytes:
    """A line no honest writer makes; none names a healthy line's journal."""
    evil = {"journal": f"evil{rng.randrange(3)}", "seq": rng.randrange(10**6), **_FAILURE}
    return rng.choice(
        [
            lambda: b'{"journal":"evil","seq":2,"x":' + b"[" * 3000 + b"]" * 3000 + b"}",
            lambda: b'{"journal":"evil","seq":1e999}',
            lambda: rng.randbytes(rng.randrange(1, 3000)).replace(b"\n", b""),
            lambda: json.dumps({**evil, "x": "x" * rng.choice([5000, 20_000])}).encode(),
            lambda: json.dumps({**evil, "x": "\U0001f600" * 300}, ensure_ascii=False).encode(),
            lambda: json.dumps({**evil, "ts": 10**400}).encode(),
            lambda: json.dumps({**evil, "journal": rng.choice(["\u00e9", "\ud800"])}).encode(),
            lambda: json.dumps({**evil, "seq": rng.choice(["5", None, True, 10**300])}).encode(),
            lambda: json.dumps({**evil, "phase": []}).encode(),
            lambda: json.dumps({**evil, "x": "x" * 1500}).encode(),
        ]
    )()


def test_every_healthy_event_arrives_once_beside_hostile_journals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, python: str
) -> None:
    rng = random.Random(0)
    files = {path: tmp_path / f"{n}.jsonl" for n, path in enumerate(_FUZZED)}
    healthy: dict[str, list[int]] = {path: [] for path in _FUZZED}

    def read(_sandbox: str, request: bytes) -> bytes:
        asked = json.loads(request)
        for part in ("journals", "known"):
            asked[part] = {str(files[path]): value for path, value in asked[part].items()}
        out = _drain(python, asked)
        assert len(json.dumps(out)) <= DRAIN_REPLY_MAX_BYTES
        return json.dumps(
            {path: out[str(name)] for path, name in files.items() if str(name) in out}
        ).encode()

    incidents = _incidents(read, slots=len(_FUZZED) - 1)
    arrived: list[tuple[str, int]] = []
    observe = incidents.outbox.observe

    def watched(sandbox_id: str, kind: str, **fields: Any) -> None:
        observe(sandbox_id, kind, **fields)
        exit_code = (fields["details"] or {}).get("exit_code")
        if exit_code is not None:
            arrived.append((_FUZZED[exit_code // 100_000], exit_code % 100_000))

    monkeypatch.setattr(incidents.outbox, "observe", watched)
    for _round in range(6):
        for n, path in enumerate(_FUZZED):
            with files[path].open("ab") as handle:
                # The first two journals are hostile and healthy at once; one
                # writes more in a round than a drain gives it.
                if n == 0:
                    handle.write(NESTED_RECORD[:60_000].encode() + b"\n")
                    handle.write(_line(2, x="x" * 300_000).encode() + b"\n")
                for _ in range(rng.randrange(100, 160) if n == 0 else rng.randrange(20)):
                    if n < 2:
                        handle.write(_hostile_line(rng) + b"\n")
                    if n >= 2 or rng.random() < 0.1:
                        seq = len(healthy[path]) + 1
                        healthy[path].append(seq)
                        event = {
                            "journal": f"healthy{n}",
                            "seq": seq,
                            **_FAILURE,
                            "kind": "browser_crashed" if n == 0 else "mcp_server_failed",
                            "exit_code": n * 100_000 + seq,
                        }
                        handle.write(json.dumps(event).encode() + b"\n")
        incidents.drain("sb")
    for path in _FUZZED:
        with files[path].open("ab") as handle:
            handle.write(json.dumps({"journal": "end", "seq": 1}).encode() + b"\n")
    for _ in range(60):
        if incidents.drain("sb") == 0:
            break

    for path in _FUZZED:
        assert [seq for where, seq in arrived if where == path] == healthy[path]
        assert incidents._cursors[("sb", path)] == ("end", 1)


@pytest.mark.parametrize("helper", ["cloud-agent-mcp", "cloud-agent-browser"])
@pytest.mark.parametrize(
    "bad",
    [
        NESTED_RECORD.encode(),
        b'{"journal":"j","seq":1e999}',
        b"\xff",
        b'{"journal":"j","seq":9999999999999999999999}',
        b'{"journal":7,"seq":9}',
    ],
    ids=["nested", "infinite", "not-utf8", "huge", "unnamed"],
)
def test_an_incident_is_recorded_after_a_line_that_cannot_be_read(
    tmp_path: Path, helper: str, bad: bytes
) -> None:
    """The writer continues the journal's numbers from its last readable line."""
    loader = SourceFileLoader(
        helper.replace("-", "_") + "_journal", str(REPO_ROOT / "deploy/sandbox" / helper)
    )
    spec = spec_from_loader(loader.name, loader)
    assert spec is not None
    module = module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    path = tmp_path / "events.jsonl"
    path.write_bytes(_line(4).encode() + b"\n" + bad + b"\n")

    module.append_incident(str(path), "crashed")

    last = json.loads(path.read_text(encoding="utf-8").splitlines()[-1])
    assert (last["journal"], last["seq"], last["kind"]) == ("j", 5, "crashed")


# -- the guest observer ------------------------------------------------------------


def test_a_nested_census_line_is_skipped() -> None:
    census = {
        "measurement_id": "m",
        "kind": "window_sample",
        "mono_ns": 5,
        "window": {"sample_seq": 1, "counters": 0, "task_detail": []},
    }
    healthy = json.dumps(census).encode()
    alone = parse_window_samples(healthy, measurement_id="m", boot_id="b", opened_guest_mono_ns=0)
    assert len(alone) == 1

    payload = NESTED.encode() + b"\n" + healthy + b"\n"

    assert (
        parse_window_samples(payload, measurement_id="m", boot_id="b", opened_guest_mono_ns=0)
        == alone
    )


def test_a_nested_line_does_not_lose_the_exits_beside_it() -> None:
    def record(kind: str) -> bytes:
        return json.dumps(
            {"kind": kind, "pid": 9, "tgid": 9, "uid": 7, "mono_ns": 10**9, "cpu_ns": 5}
        ).encode()

    tracker = ExitTracker(boot_id="b", measurement_id="m", uid=7)

    exits = tracker.consume(b"\n".join([record("exit"), NESTED.encode(), record("done")]) + b"\n")

    assert len(exits) == 1


def test_a_nested_observer_reply_is_a_protocol_error() -> None:
    raw = ("[" * 30_000).encode()
    with pytest.raises(guest_observer.GuestObserverProtocolError, match="is not JSON"):
        guest_observer._small_json(raw, "guest observer snapshot")


# -- replies of the execs the host runs ------------------------------------------


def test_nested_notes_could_not_be_read() -> None:
    with pytest.raises(SandboxError, match="notes could not be read"):
        native_memories._notes(NESTED.encode())


def test_a_nested_claude_fork_receipt_is_invalid_json() -> None:
    with pytest.raises(DriverError, match="invalid JSON"):
        claude_member.fork_session(
            _Answers(NESTED),  # type: ignore[arg-type]
            SPEC,
            "source",
            _launch("claude-code"),
            1,
        )


def test_a_nested_codex_inventory_is_invalid_json() -> None:
    with pytest.raises(DriverError, match="invalid JSON"):
        codex_member.fork_children(
            _Answers(NESTED),  # type: ignore[arg-type]
            SPEC,
            _launch("codex"),
            source_id="source",
        )


def test_a_nested_rollout_does_not_hide_the_children_beside_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, python: str
) -> None:
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    (sessions / "a.jsonl").write_text(NESTED + "\n")
    (sessions / "b.jsonl").write_text(
        json.dumps({"payload": {"forked_from_id": "source", "id": "child"}}) + "\n"
    )
    monkeypatch.setattr(codex_member, "member_state_dir", lambda _launch: str(tmp_path))
    manager = SimpleNamespace(
        backend=_Answers.backend,
        exec_capture=lambda _spec, argv, **_options: subprocess.run(
            [python, *argv[1:]], capture_output=True, check=False
        ),
    )

    assert codex_member.fork_children(
        manager,  # type: ignore[arg-type]
        SPEC,
        _launch("codex"),
        source_id="source",
    ) == {"child"}


def test_a_nested_fork_journal_is_corrupt() -> None:
    factory = ResidentTransportFactory(_Answers(NESTED))  # type: ignore[arg-type]
    with pytest.raises(DriverError, match="corrupt"):
        factory._read_fork_journal(SPEC, "fork-one")


def test_a_nested_step_report_ends_the_reports() -> None:
    good = json.dumps({"status": 0, "stderr": ""})

    outcomes = member_preparation._outcomes(f"{good}\n{NESTED}\n{good}\n".encode(), 3)

    assert [outcome.status for outcome in outcomes] == [0]


def test_a_nested_ssh_gate_answer_is_unreadable() -> None:
    with pytest.raises(SandboxError, match="unreadable output"):
        ssh_access._newest(NESTED.encode(), 4)


@pytest.mark.parametrize(
    "read",
    [
        lambda backend: retained_workspace.read_retained_file(
            backend, "a", max_preview_bytes=10, max_directory_entries=10
        ),
        lambda backend: retained_workspace.read_retained_image(backend, "a"),
        lambda backend: retained_workspace.read_retained_bytes(backend, "a"),
        lambda backend: retained_workspace.list_retained_images(backend, since=0),
    ],
    ids=["file", "image", "bytes", "images"],
)
def test_a_nested_workspace_reply_is_invalid_data(read: Callable[[Any], Any]) -> None:
    backend = SimpleNamespace(manager=_Answers(NESTED), spec=SPEC)
    with pytest.raises(retained_workspace.RetainedWorkspaceError, match="invalid data") as caught:
        read(backend)
    assert caught.value.status_code == 502


def test_a_failed_workspace_read_with_a_nested_reply_logs_its_stderr(caplog: Any) -> None:
    error = retained_workspace._error_from_result(1, NESTED.encode(), b"the reason")
    assert (error.status_code, error.message) == (502, "retained workspace operation failed")
    assert "workspace request failed: exit 1: 'the reason'" in caplog.messages


@pytest.mark.parametrize(
    ("answers", "detail"),
    [
        ([NESTED], "the reason"),
        # Around the deepest that ``json`` reads and ``str`` does not write.
        (
            ["[" + '{"a":' * n + "1" + "}" * n + "]" for n in range(9985, 10000)],
            "the reason",
        ),
        (['["resolver is wrong", 7]'], "resolver is wrong"),
    ],
    ids=["nested", "deepest", "readable"],
)
def test_a_failed_network_check_stops_the_sandbox_whatever_it_answered(
    answers: list[str], detail: str
) -> None:
    stops: list[Any] = []

    class _Check(GuestNetworkCheckMixin):
        backend = SimpleNamespace(runtime="runc")

        def _network(self) -> Any:
            return SimpleNamespace(relays=[], dns_server="")

        def __init__(self, answer: str) -> None:
            self._containers = SimpleNamespace(
                exec_capture=_Answers(answer, 1, b"the reason").exec_capture,
                stop=lambda *_args, **_options: stops.append(True),
            )

    for number, answer in enumerate(answers, start=1):
        with pytest.raises(RetainedChatFailStopped, match=f"{detail}$"):
            _Check(answer)._verify_guest_network(  # type: ignore[call-arg]
                SPEC, expected_container_id="c", defer_network_release=False
            )
        assert len(stops) == number


# -- the CLI's own output and requests ----------------------------------------------


def test_a_nested_prefix_record_is_dropped() -> None:
    line = RECORD_MARKER + "[" * 30_000
    assert read_record(line) is None

    records = MeterRecords()
    assert records.feed(line + "\nleft\n") == "left\n"
    assert records.take() == []


def test_a_nested_tool_input_string_is_an_empty_input() -> None:
    assert _normalize_tool_input(NESTED) == {}


# -- files a member can write, read by the scripts that prepare its CLI --------------


def test_tool_hooks_replace_settings_nested_too_deeply(tmp_path: Path, python: str) -> None:
    config = tmp_path / "config"
    config.mkdir(mode=0o700)
    (config / "settings.json").write_text(NESTED_RECORD)

    done = subprocess.run(
        [
            python,
            "-I",
            "-c",
            member_preparation.TOOL_HOOKS_SCRIPT,
            str(config),
            str(tmp_path / "marks"),
        ],
        input=b'{"hooks": {}}',
        capture_output=True,
        check=False,
    )

    assert done.returncode == 0, done.stderr[-500:]
    assert json.loads((config / "settings.json").read_text()) == {"hooks": {}}


def test_tool_hooks_keep_settings_too_deep_to_indent(tmp_path: Path, python: str) -> None:
    """json reads and writes them; only its indenting writer stops at 1,000 levels."""
    config = tmp_path / "config"
    config.mkdir(mode=0o700)
    depth = 980 if "3.11" in python else 5000
    settings = '{"deep":' + "[" * depth + "]" * depth + ',"mine":1}'
    (config / "settings.json").write_text(settings)
    script, marks = member_preparation.TOOL_HOOKS_SCRIPT, tmp_path / "marks"

    done = subprocess.run(
        [python, "-I", "-c", script, str(config), str(marks)],
        input=b'{"hooks": {}}',
        capture_output=True,
        check=False,
    )

    assert done.returncode == 0, done.stderr[-500:]
    kept = json.loads((config / "settings.json").read_text())
    assert (kept["mine"], kept["hooks"]) == (1, {})


#: A receipt within the installers' 64 KiB bound that no supported Python follows.
_NESTED_RECEIPT = "[" * 30_000 + "]" * 30_000


def test_a_nested_plugin_receipt_is_no_receipt(tmp_path: Path, python: str) -> None:
    config = tmp_path / "config"
    config.mkdir()
    (config / "receipt.json").write_text(_NESTED_RECEIPT)
    script = member_installer(
        directory="config", receipt="receipt", locked="print(read_json(config / 'receipt.json'))\n"
    )

    done = subprocess.run(
        [python, "-I", "-c", script, str(config), "[]"], capture_output=True, check=False
    )

    assert (done.returncode, done.stdout) == (0, b"None\n"), done.stderr[-500:]


def test_a_nested_package_receipt_is_installed_again(tmp_path: Path, python: str) -> None:
    root = tmp_path / ".agent-plugins" / "pi" / "key"
    package = root / "lib/node_modules/example"
    package.mkdir(parents=True)
    (package / "package.json").write_text("{}")
    (root / ".complete.json").write_text(_NESTED_RECEIPT)
    tools = tmp_path / "bin"
    tools.mkdir()
    (tools / "pi").write_text("#!/bin/sh\nexit 0\n")
    (tools / "pi").chmod(0o700)
    plugins = json.dumps([{"key": "key", "spec": "example@1", "name": "example"}])

    done = subprocess.run(
        [python, "-I", "-c", other_plugins._INSTALL_SCRIPT, "pi", plugins, str(tmp_path)],
        env={"PATH": f"{tools}{os.pathsep}/usr/bin{os.pathsep}/bin"},
        capture_output=True,
        check=False,
    )

    assert done.returncode == 0, done.stderr[-500:]
    assert json.loads((root / ".complete.json").read_text()) == {"version": 1, "spec": "example@1"}
