"""Focused regression coverage for Codex private-home fork materialization."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import sqlite3
import stat
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_shared_session_supervisor import (
    _assert_private,
    _launch,
    _LocalMemberShell,
    _Manager,
    _private_state_root,
    _spec,
)

from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.member_setup import member_homes
from cloud_agent_host.member_setup.member_homes import member_state_dir
from cloud_agent_host.resident import resident_transport
from cloud_agent_host.resident.resident_transport import (
    FORK_JOURNAL_MAX_BYTES,
    ResidentTransportFactory,
)
from cloud_agent_host.runtimes.codex import member as codex_member


def test_codex_fork_rebases_indexed_rollouts_into_the_child_home(tmp_path: Path):
    _private_state_root(tmp_path)
    manager = _LocalMemberShell(tmp_path)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0), runtime_id="codex"
    )
    target_launch = replace(
        _launch("athr_child", native_session_id=None, slot=2), runtime_id="codex"
    )
    source_home = member_state_dir(source_launch)
    factory._prepare_member_state(_spec(), source_launch, source_home)
    source = manager.local(source_home)
    (source / "sessions").mkdir()
    (source / "sessions/rollout.jsonl").write_text('{"id":"native-source"}\n')
    index = sqlite3.connect(source / "state_5.sqlite")
    index.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL)")
    index.executemany(
        "INSERT INTO threads (id, rollout_path) VALUES (?, ?)",
        [
            ("native-source", str(source / "sessions/rollout.jsonl")),
            ("codex fork child", str(source / "sessions/child-rollout.jsonl")),
            ("unrelated", "/outside/source/home/rollout.jsonl"),
            ("prefix collision", str(source) + "-sibling/rollout.jsonl"),
            (
                "already target-rooted",
                str(manager.local(member_state_dir(target_launch)) / "sessions/target.jsonl"),
            ),
        ],
    )
    index.commit()
    index.close()
    (source / "sessions/child-rollout.jsonl").write_text("child\n")
    (source / "state_5.sqlite").chmod(0o600)
    source_index_before = (source / "state_5.sqlite").read_bytes()
    (source / ".hidden").write_text("dotfile")
    (source / "tmp").mkdir(exist_ok=True)
    (source / "tmp/scratch").write_text("never copied")
    (source / "codex/state/codex/locks").mkdir(parents=True)
    (source / "codex/state/codex/locks/server.lock").write_text("pid")
    manager.calls.clear()

    factory._clone_private_member_state(_spec(), source_launch, target_launch)

    child = manager.local(member_state_dir(target_launch))
    _assert_private(child)
    # The CLI's own files keep its umask; the closed home is what protects them.
    assert stat.S_IMODE(source.stat().st_mode) == 0o700
    assert manager.calls == [("exec", None), ("pipe", MEMBER_UID_BASE + 0, MEMBER_UID_BASE + 2)]
    assert manager.pipe_identity == (
        MEMBER_UID_BASE + 0,
        MEMBER_UID_BASE + 2,
        manager.backend.gid,
    )
    assert (child / "sessions/rollout.jsonl").read_text() == '{"id":"native-source"}\n'
    assert (source / "state_5.sqlite").read_bytes() == source_index_before
    child_index = sqlite3.connect(f"file:{child / 'state_5.sqlite'}?mode=ro", uri=True)
    paths = dict(child_index.execute("SELECT id, rollout_path FROM threads"))
    assert child_index.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    child_index.close()
    assert paths["native-source"] == str(child / "sessions/rollout.jsonl")
    assert paths["codex fork child"] == str(child / "sessions/child-rollout.jsonl")
    assert paths["unrelated"] == "/outside/source/home/rollout.jsonl"
    assert paths["prefix collision"] == str(source) + "-sibling/rollout.jsonl"
    assert paths["already target-rooted"] == str(
        manager.local(member_state_dir(target_launch)) / "sessions/target.jsonl"
    )
    assert Path(paths["native-source"]).read_text() == '{"id":"native-source"}\n'
    assert Path(paths["codex fork child"]).read_text() == "child\n"
    Path(paths["codex fork child"]).write_text("child changed\n")
    assert (source / "sessions/child-rollout.jsonl").read_text() == "child\n"
    assert (child / ".hidden").read_text() == "dotfile"
    assert list((child / "tmp").iterdir()) == []
    assert (child / ".freeinference-member-state-v1").exists()
    locks = child / "codex/state/codex/locks"
    assert locks.exists()
    assert (source / "tmp/scratch").exists(), "the source home is read, never changed"


def test_codex_rollout_rebase_failure_rolls_back_target_index(tmp_path: Path):
    _private_state_root(tmp_path)
    manager = _LocalMemberShell(tmp_path)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0), runtime_id="codex"
    )
    target_launch = replace(
        _launch("athr_child", native_session_id=None, slot=2), runtime_id="codex"
    )
    source_dir = manager.local(member_state_dir(source_launch))
    factory._prepare_member_state(_spec(), source_launch, member_state_dir(source_launch))
    (source_dir / "sessions").mkdir()
    rollout = source_dir / "sessions/rollout.jsonl"
    rollout.write_text("source rollout\n")
    index_path = source_dir / "state_5.sqlite"
    index = sqlite3.connect(index_path)
    index.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL)")
    index.executemany(
        "INSERT INTO threads (id, rollout_path) VALUES (?, ?)",
        [("first", str(rollout)), ("second", str(rollout))],
    )
    index.execute(
        "CREATE TRIGGER reject_second_path BEFORE UPDATE OF rollout_path ON threads "
        "WHEN OLD.id = 'second' BEGIN SELECT RAISE(ABORT, 'injected rebase failure'); END"
    )
    index.commit()
    index.close()
    index_before = index_path.read_bytes()

    with pytest.raises(DriverError, match="state could not be materialized"):
        factory._clone_private_member_state(_spec(), source_launch, target_launch)

    assert index_path.read_bytes() == index_before
    child_db = manager.local(member_state_dir(target_launch)) / "state_5.sqlite"
    child_index = sqlite3.connect(child_db)
    paths = dict(child_index.execute("SELECT id, rollout_path FROM threads"))
    child_index.close()
    assert paths == {"first": str(rollout), "second": str(rollout)}
    assert rollout.read_text() == "source rollout\n"


def test_codex_rollout_rebase_rejects_parent_traversal(tmp_path: Path):
    _private_state_root(tmp_path)
    manager = _LocalMemberShell(tmp_path)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0), runtime_id="codex"
    )
    target_launch = replace(
        _launch("athr_child", native_session_id=None, slot=2), runtime_id="codex"
    )
    factory._prepare_member_state(_spec(), source_launch, member_state_dir(source_launch))
    source = manager.local(member_state_dir(source_launch))
    (source / "sessions").mkdir()
    (source / "sessions/rollout.jsonl").write_text("source rollout\n")
    escaped = str(source / "../outside/rollout.jsonl")
    index_path = source / "state_5.sqlite"
    index = sqlite3.connect(index_path)
    index.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL)")
    index.execute("INSERT INTO threads (id, rollout_path) VALUES (?, ?)", ("escape", escaped))
    index.commit()
    index.close()
    source_index_before = index_path.read_bytes()

    with pytest.raises(DriverError, match="state could not be materialized"):
        factory._clone_private_member_state(_spec(), source_launch, target_launch)

    assert index_path.read_bytes() == source_index_before
    child_index = sqlite3.connect(manager.local(member_state_dir(target_launch)) / "state_5.sqlite")
    assert child_index.execute(
        "SELECT rollout_path FROM threads WHERE id = 'escape'"
    ).fetchone() == (escaped,)
    child_index.close()


def _link_once_unpacked(
    monkeypatch: pytest.MonkeyPatch, stubs: Path, link: Path, target: Path
) -> None:
    """Make ``link`` lead to ``target`` once the child's home is unpacked, before the rebase."""
    interpreter = shutil.which("python3")
    assert interpreter is not None
    stubs.mkdir()
    stub = stubs / "python3"
    stub.write_text(
        "#!/bin/sh\n"
        "set -eu\n"
        # A step before the unpack uses Python too.
        f"if test -d {shlex.quote(str(link.parent))}; then\n"
        f"rm -f -- {shlex.quote(str(link))}\n"
        f"ln -s -- {shlex.quote(str(target))} {shlex.quote(str(link))}\n"
        "fi\n"
        f'exec {shlex.quote(interpreter)} "$@"\n'
    )
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stubs}:{os.environ['PATH']}")


def test_codex_rollout_rebase_rejects_symlink_escape_after_partial_update(
    tmp_path: Path, monkeypatch
):
    _private_state_root(tmp_path)
    manager = _LocalMemberShell(tmp_path)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0), runtime_id="codex"
    )
    control_launch = replace(
        _launch("athr_control", native_session_id=None, slot=1), runtime_id="codex"
    )
    target_launch = replace(
        _launch("athr_child", native_session_id=None, slot=2), runtime_id="codex"
    )
    factory._prepare_member_state(_spec(), source_launch, member_state_dir(source_launch))
    source = manager.local(member_state_dir(source_launch))
    (source / "sessions").mkdir()
    rollout = source / "sessions/rollout.jsonl"
    rollout.write_text("valid internal rollout\n")

    index_path = source / "state_5.sqlite"
    index = sqlite3.connect(index_path)
    index.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL)")
    index.execute(
        "INSERT INTO threads (id, rollout_path) VALUES (?, ?)", ("internal", str(rollout))
    )
    index.commit()
    index.close()

    # A normal in-home path remains forkable; the escape below must not make
    # the containment check reject legitimate rollouts in general.
    factory._clone_private_member_state(_spec(), source_launch, control_launch)
    control = manager.local(member_state_dir(control_launch))
    control_index = sqlite3.connect(f"file:{control / 'state_5.sqlite'}?mode=ro", uri=True)
    control_path = control_index.execute(
        "SELECT rollout_path FROM threads WHERE id = 'internal'"
    ).fetchone()[0]
    control_index.close()
    assert control_path == str(control / "sessions/rollout.jsonl")
    assert Path(control_path).read_text() == "valid internal rollout\n"

    external_dir = tmp_path / "outside-child-home"
    external_dir.mkdir()
    external_rollout = external_dir / "rollout.jsonl"
    external_rollout.write_text("must remain untouched\n")
    (source / "sessions/escape").symlink_to(external_dir, target_is_directory=True)
    escaped_path = str(source / "sessions/escape/rollout.jsonl")
    index = sqlite3.connect(index_path)
    index.execute(
        "INSERT INTO threads (id, rollout_path) VALUES (?, ?)", ("symlink-escape", escaped_path)
    )
    index.commit()
    assert [row[0] for row in index.execute("SELECT id, rollout_path FROM threads")] == [
        "internal",
        "symlink-escape",
    ]
    index.close()
    source_index_before = index_path.read_bytes()
    external_before = external_rollout.read_bytes()

    journal_writes: list[dict[str, object]] = []
    monkeypatch.setattr(factory, "_read_fork_journal", lambda *_args: None)
    monkeypatch.setattr(
        factory,
        "_write_fork_journal",
        lambda _spec, _operation_id, entry: journal_writes.append(dict(entry)),
    )
    monkeypatch.setattr(codex_member, "fork_children", lambda *_args, **_kwargs: set())
    manager.files.normalize_member_files = lambda *_args, **_kwargs: None
    lifecycle: list[str] = []
    fork_source = SimpleNamespace(
        native_session_id="native-source",
        launch=source_launch,
        session=SimpleNamespace(
            fork_native=lambda **_kwargs: lifecycle.append("fork") or "native-child"
        ),
        close=lambda: lifecycle.append("close"),
    )
    child = manager.local(member_state_dir(target_launch))
    _link_once_unpacked(monkeypatch, tmp_path / "stubs", child / "sessions/escape", external_dir)

    # Refused by the containment check, not by any other failure of the unpack.
    with pytest.raises(
        DriverError, match=r"(?s)state could not be materialized.*escaped its private home"
    ):
        factory.fork_native(
            _spec(), fork_source, "fork-symlink-escape", target_launch, source_native_turn_no=1
        )

    # The child fork fails closed after the native child exists: the journal
    # stays PREPARING, and the method returns no partial-success child id.
    assert [entry["state"] for entry in journal_writes] == ["preparing"]
    assert lifecycle == ["fork", "close"]
    assert index_path.read_bytes() == source_index_before
    assert rollout.read_text() == "valid internal rollout\n"
    assert (source / "sessions/escape").is_symlink()
    assert (source / "sessions/escape").resolve() == external_dir
    assert external_rollout.read_bytes() == external_before

    child_symlink_rollout = child / "sessions/escape/rollout.jsonl"
    assert child_symlink_rollout.is_relative_to(child)
    assert child_symlink_rollout.resolve() == external_rollout
    child_index = sqlite3.connect(f"file:{child / 'state_5.sqlite'}?mode=ro", uri=True)
    paths = dict(child_index.execute("SELECT id, rollout_path FROM threads"))
    assert child_index.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    child_index.close()
    # The valid first row was updated before the symlink failure, but closing
    # the uncommitted SQLite transaction restores both source-rooted paths.
    assert paths == {"internal": str(rollout), "symlink-escape": escaped_path}


def test_codex_rebase_failure_leaves_preparing_journal_for_idempotent_recovery(monkeypatch):
    manager = _Manager()
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    spec = replace(_spec(), runtime_id="codex", runtime_version="0.145.0")
    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0),
        runtime_id="codex",
        runtime_version="0.145.0",
    )
    target_launch = replace(
        _launch("athr_child", native_session_id=None, slot=2),
        runtime_id="codex",
        runtime_version="0.145.0",
    )
    lifecycle: list[str] = []
    source = SimpleNamespace(
        native_session_id="native-source",
        launch=source_launch,
        session=SimpleNamespace(
            fork_native=lambda **_kwargs: lifecycle.append("fork") or "native-child"
        ),
        close=lambda: lifecycle.append("close"),
    )
    journal: dict[str, object] = {}
    writes: list[dict[str, object]] = []
    scans = 0
    clone_attempts = 0

    def read_journal(_spec, _operation_id):
        return dict(journal) if journal else None

    def write_journal(_spec, _operation_id, value):
        journal.clear()
        journal.update(value)
        writes.append(dict(value))

    def child_inventory(*_args, **_kwargs):
        nonlocal scans
        scans += 1
        return set() if scans == 1 else {"native-child"}

    def clone(_spec, _source, _target):
        nonlocal clone_attempts
        clone_attempts += 1
        if clone_attempts == 1:
            raise DriverError("Codex fork state could not be materialized for the child")

    monkeypatch.setattr(factory, "_read_fork_journal", read_journal)
    monkeypatch.setattr(factory, "_write_fork_journal", write_journal)
    monkeypatch.setattr(codex_member, "fork_children", child_inventory)
    monkeypatch.setattr(factory, "_clone_private_member_state", clone)

    with pytest.raises(DriverError, match="could not be materialized"):
        factory.fork_native(spec, source, "fork-rebase-failure", target_launch, 2)

    assert [entry["state"] for entry in writes] == ["preparing"]
    assert lifecycle == ["fork", "close"]

    child_id = factory.fork_native(spec, source, "fork-rebase-failure", target_launch, 2)

    assert child_id == "native-child"
    assert lifecycle == ["fork", "close", "close"]
    assert clone_attempts == 2
    assert [entry["state"] for entry in writes] == ["preparing", "ready"]


def _codex_fork_homes(root: Path):
    """A source Codex home with one indexed rollout, and the child launch to fork into."""
    root.mkdir(exist_ok=True)
    _private_state_root(root)
    manager = _LocalMemberShell(root)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0), runtime_id="codex"
    )
    target_launch = replace(
        _launch("athr_child", native_session_id=None, slot=2), runtime_id="codex"
    )
    factory._prepare_member_state(_spec(), source_launch, member_state_dir(source_launch))
    source = manager.local(member_state_dir(source_launch))
    (source / "sessions").mkdir()
    (source / "sessions/rollout.jsonl").write_text("source rollout\n")
    index = sqlite3.connect(source / "state_5.sqlite")
    index.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT NOT NULL)")
    index.execute(
        "INSERT INTO threads (id, rollout_path) VALUES (?, ?)",
        ("native-source", str(source / "sessions/rollout.jsonl")),
    )
    index.commit()
    index.close()
    child = manager.local(member_state_dir(target_launch))
    return factory, source_launch, target_launch, child


def _child_rollout_path(child: Path) -> str:
    index = sqlite3.connect(f"file:{child / 'state_5.sqlite'}?mode=ro", uri=True)
    try:
        return index.execute(
            "SELECT rollout_path FROM threads WHERE id = 'native-source'"
        ).fetchone()[0]
    finally:
        index.close()


def test_codex_rollout_rebase_matches_the_home_path_codex_was_given(tmp_path: Path):
    # Codex records rollouts under the CODEX_HOME string it was started with.
    # When that string runs through a symlink, its rows must still be rebased:
    # a prefix taken from the resolved home would match none of them.
    real_root = tmp_path / "real"
    real_root.mkdir()
    linked_root = tmp_path / "linked"
    linked_root.symlink_to(real_root, target_is_directory=True)
    factory, source_launch, target_launch, child = _codex_fork_homes(linked_root)

    factory._clone_private_member_state(_spec(), source_launch, target_launch)

    rebased = _child_rollout_path(child)
    assert rebased == str(child / "sessions/rollout.jsonl")
    assert Path(rebased).read_text() == "source rollout\n"


def test_codex_rollout_rebase_ignores_the_member_python_environment(tmp_path: Path, monkeypatch):
    # The containment check is Python the child UID runs. Code on PYTHONPATH,
    # which would shadow the standard library, must not replace it.
    planted = tmp_path / "planted"
    planted.mkdir()
    marker = tmp_path / "planted-ran"
    (planted / "sqlite3.py").write_text(f"open({str(marker)!r}, 'w').close()\n")
    monkeypatch.setenv("PYTHONPATH", str(planted))
    factory, source_launch, target_launch, child = _codex_fork_homes(tmp_path / "root")

    factory._clone_private_member_state(_spec(), source_launch, target_launch)

    assert not marker.exists()
    assert _child_rollout_path(child) == str(child / "sessions/rollout.jsonl")


def test_the_rollout_inventory_and_its_journal_hold_every_child_it_may_name():
    """An inventory names up to 4,096 children; Codex's ids are ASCII."""
    children = sorted(f"{index:04d}" + "x" * 252 for index in range(4096))
    inventory = json.dumps(children, separators=(",", ":")).encode()
    calls: list[dict[str, object]] = []

    class _Inventory:
        backend = SimpleNamespace(gid=MEMBER_UID_BASE)

        def exec_capture(self, _spec, _argv, **options):
            calls.append(options)
            return SimpleNamespace(returncode=0, stdout=inventory, stderr=b"")

    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0), runtime_id="codex"
    )
    found = codex_member.fork_children(
        _Inventory(),  # type: ignore[arg-type]
        _spec(),
        source_launch,
        source_id="native-source",
    )
    journal = {
        "operation_id": "o" * 256,
        "sandbox_id": "s" * 256,
        "sandbox_generation": 2**31,
        "runtime_id": "codex",
        "runtime_version": "v" * 256,
        "source_session_id": "n" * 256,
        "source_native_turn_no": 2**31,
        "target_thread_id": "t" * 256,
        "target_slot_id": 63,
        "state": "preparing",
        "source_child_session_ids": children,
    }

    assert found == set(children)
    assert len(inventory) <= calls[0]["max_stdout_bytes"] == codex_member.INVENTORY_MAX_BYTES
    encoded = json.dumps(journal, sort_keys=True, separators=(",", ":")).encode()
    assert len(encoded) <= FORK_JOURNAL_MAX_BYTES


def test_forgetting_a_fork_removes_its_home_and_its_journal_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _private_state_root(tmp_path)
    manager = _LocalMemberShell(tmp_path)
    monkeypatch.setattr(member_homes, "MEMBER_UID_BASE", os.getuid())
    monkeypatch.setattr(resident_transport, "PLATFORM_STATE_DIR", "/agent-state/.platform")
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    spec = replace(_spec(), runtime_id="codex")
    homes = {}
    for thread_id in ("athr_source", "athr_child", "athr_side"):
        launch = replace(_launch(thread_id, native_session_id="native", slot=0), runtime_id="codex")
        homes[thread_id] = manager.local(member_state_dir(launch))
        homes[thread_id].mkdir(parents=True)
        (homes[thread_id] / "state_5.sqlite").write_text(thread_id)
    journals = state / ".platform/session-forks"
    journals.mkdir(parents=True)
    ended, other = (
        journals / f"{factory._journal_key(operation)}.json" for operation in ("ended", "other")
    )
    ended.write_text("{}")
    other.write_text("{}")

    for _again in range(2):
        factory.forget_fork(spec, "ended", "athr_child")

        assert not homes["athr_child"].exists() and not ended.exists()
        assert homes["athr_source"].exists() and homes["athr_side"].exists() and other.exists()

    # A sandbox copied from this one keeps the home of its own chat.
    factory.remove_other_homes(spec, "athr_side")
    assert [path.name for path in homes["athr_side"].parent.iterdir()] == [homes["athr_side"].name]


def test_a_chat_without_a_private_home_has_nothing_to_forget(tmp_path: Path) -> None:
    manager = _LocalMemberShell(tmp_path)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]

    factory.forget_fork(replace(_spec(), runtime_id="claude_code"), "ended", "athr_child")

    assert manager.calls == []
