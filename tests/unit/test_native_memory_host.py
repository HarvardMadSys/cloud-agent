"""The host's half of importing the memory an agent keeps in its sandbox.

The read runs its real script here, against a notes directory under the
test's own temporary directory, as a sandbox runs it as the chat's member: it
never follows a link, never blocks on what it opens, and holds what it sends
to the protocol's bounds.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import subprocess
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from tests.support.claims import CLAIM_DEFAULTS

import cloud_agent_host.native_memories as host_native
import cloud_agent_host.supervisor.member_sessions as member_sessions
from cloud_agent_host.claimed_job import ClaimedJob, LeaseLost
from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_STATE_DIR,
    CLAUDE_SHARED_PROJECTS_DIR,
    MEMBER_UID_BASE,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.control_plane_client import ControlPlane
from cloud_agent_host.native_memories import (
    NATIVE_MEMORY_DIRS,
    claude_project_name,
    give_native_memories,
    leased_member_notes,
    read_native_memories,
)
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_shared.native_memories import (
    NATIVE_MEMORY_MAX_NOTE_BYTES,
    NATIVE_MEMORY_MAX_NOTES,
    NATIVE_MEMORY_MAX_TOTAL_BYTES,
    NativeMemoryNote,
    keeps_native_memory,
)

_THREAD = "athr_1"
_WHO = {"user_uid": MEMBER_UID_BASE + 2, "user_gid": 10001}


class _Sandbox:
    """Runs the step's script here, as this user, the way a sandbox runs it as the member."""

    def __init__(self, returncode: int | None = None, stdout: bytes = b"") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.calls: list[dict[str, Any]] = []

    def exec_capture(self, spec, argv, **options: Any) -> subprocess.CompletedProcess[bytes]:
        self.calls.append({"argv": list(argv), **options})
        if self.returncode is not None:
            return subprocess.CompletedProcess(argv, self.returncode, self.stdout, b"")
        return subprocess.run(argv, capture_output=True, check=False, timeout=options["timeout_s"])


@pytest.fixture
def notes(tmp_path, monkeypatch):
    """The chat's auto memory directory, where the sandbox's shared projects root holds it."""
    path = tmp_path / "agent-state" / "claude" / "projects" / "-workspace" / "memory"
    path.mkdir(parents=True)
    monkeypatch.setitem(NATIVE_MEMORY_DIRS, "claude-code", str(path))
    return path


def _write(directory, name: str, data: bytes | str, *, mtime: int) -> None:
    path = directory / name
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    os.utime(path, (mtime, mtime))


def _read(sandbox: _Sandbox, runtime: str = "claude-code") -> list[NativeMemoryNote]:
    return read_native_memories(sandbox, SimpleNamespace(), runtime_id=runtime, **_WHO)  # type: ignore[arg-type]


def test_only_claude_code_keeps_notes_in_the_sandbox_s_shared_projects_root() -> None:
    assert keeps_native_memory("claude-code")
    assert not keeps_native_memory("codex") and not keeps_native_memory("pi")
    assert claude_project_name("/workspace") == "-workspace"
    assert claude_project_name("/home/a.b/my_repo") == "-home-a-b-my-repo"
    assert NATIVE_MEMORY_DIRS["claude-code"] == f"{CLAUDE_SHARED_PROJECTS_DIR}/-workspace/memory"
    assert NATIVE_MEMORY_DIRS["claude-code"].startswith(f"{CHAT_STATE_DIR}/")
    # A runtime that keeps none runs nothing in the sandbox.
    sandbox = _Sandbox()
    assert _read(sandbox, "codex") == [] and sandbox.calls == []


def test_the_notes_are_read_as_the_member_newest_chosen_and_sent_oldest_first(
    notes, tmp_path
) -> None:
    _write(notes, "user_role.md", "The owner reviews in Chinese.\n", mtime=1_000)
    _write(notes, "feedback_pnpm.md", "---\nname: pnpm\n---\nUse pnpm.\n", mtime=2_000)
    _write(notes, "MEMORY.md", "- [pnpm](feedback_pnpm.md)\n", mtime=3_000)
    _write(notes, "bad name.md", "Not a note name.\n", mtime=3_000)
    _write(notes, "notes.txt", "Not Markdown.\n", mtime=3_000)
    _write(notes, "empty.md", b"", mtime=3_000)
    _write(notes, "big.md", "x" * (NATIVE_MEMORY_MAX_NOTE_BYTES + 1), mtime=3_000)
    _write(notes, "latin.md", "caf\xe9".encode("latin-1"), mtime=3_000)
    (notes / "dir.md").mkdir()
    os.mkfifo(notes / "fifo.md")
    (tmp_path / "outside.md").write_text("The member's other file.\n")
    (notes / "leak.md").symlink_to(tmp_path / "outside.md")
    sandbox = _Sandbox()
    read = _read(sandbox)
    assert read == [
        NativeMemoryNote(name="user_role.md", content="The owner reviews in Chinese.\n"),
        NativeMemoryNote(name="feedback_pnpm.md", content="---\nname: pnpm\n---\nUse pnpm.\n"),
    ]
    (call,) = sandbox.calls
    assert call["argv"][:3] == ["python3", "-I", "-c"]
    assert call["argv"][4] == str(notes)
    assert (call["user_uid"], call["user_gid"], call["workdir"]) == (11003, 10001, "/")


def test_at_most_the_newest_notes_within_their_bounds_are_read(notes) -> None:
    for n in range(NATIVE_MEMORY_MAX_NOTES + 6):
        _write(notes, f"n{n:03}.md", f"Rule {n}.\n", mtime=1_000 + n)
    names = [note.name for note in _read(_Sandbox())]
    assert names == [f"n{n:03}.md" for n in range(6, NATIVE_MEMORY_MAX_NOTES + 6)]
    for path in notes.iterdir():
        path.unlink()
    fit = NATIVE_MEMORY_MAX_TOTAL_BYTES // NATIVE_MEMORY_MAX_NOTE_BYTES
    for n in range(fit + 2):
        _write(notes, f"f{n:02}.md", "y" * (NATIVE_MEMORY_MAX_NOTE_BYTES - 1), mtime=1_000 + n)
    _write(notes, "small.md", "Use tabs.\n", mtime=900)
    read = _read(_Sandbox())
    # The newest that fit together, and an older one still small enough.
    assert [note.name for note in read] == ["small.md"] + [f"f{n:02}.md" for n in range(2, fit + 2)]
    assert sum(len(note.content) for note in read) <= NATIVE_MEMORY_MAX_TOTAL_BYTES


def test_a_link_on_the_path_or_a_missing_directory_is_no_notes(notes, tmp_path) -> None:
    _write(notes, "a.md", "Use pnpm.\n", mtime=1_000)
    linked = tmp_path / "linked"
    linked.symlink_to(notes.parent)
    assert _read(_Sandbox()) != []
    host_native.NATIVE_MEMORY_DIRS["claude-code"] = str(linked / "memory")
    assert _read(_Sandbox()) == []
    host_native.NATIVE_MEMORY_DIRS["claude-code"] = str(tmp_path / "missing" / "memory")
    assert _read(_Sandbox()) == []


def _printed(notes: list[Any]) -> bytes:
    return json.dumps({"notes": notes}).encode()


def _item(name: str, data: bytes) -> dict[str, str]:
    return {"name": name, "data": base64.b64encode(data).decode()}


def test_what_the_step_prints_is_held_to_the_protocol_again() -> None:
    printed = _printed(
        [
            _item("a.md", b"Use pnpm.\n"),
            _item("../b.md", b"Escaped.\n"),
            _item("MEMORY.md", b"The index.\n"),
            {"name": "c.md", "data": "not base64!"},
            _item("d.md", b"\xff\xfe"),
            _item("e.md", b"z" * (NATIVE_MEMORY_MAX_NOTE_BYTES + 1)),
            "not a note",
            _item("f.md", b"Use tabs.\n"),
        ]
    )
    read = _read(_Sandbox(returncode=0, stdout=printed))
    assert [(note.name, note.content) for note in read] == [
        ("a.md", "Use pnpm.\n"),
        ("f.md", "Use tabs.\n"),
    ]
    for stdout in (b"", b"not json", b'{"notes": "no"}', b"[]"):
        with pytest.raises(SandboxError):
            _read(_Sandbox(returncode=0, stdout=stdout))
    with pytest.raises(SandboxError):
        _read(_Sandbox(returncode=1))


def test_a_printed_note_past_the_total_bound_is_skipped_as_the_step_skips_it() -> None:
    # The step leaves out a note that would pass the total and goes on to the
    # next; so does the check of what it printed.
    size = 16_000
    fit = NATIVE_MEMORY_MAX_TOTAL_BYTES // size
    filled = [_item(f"f{n:02}.md", b"x" * size) for n in range(fit)]
    printed = _printed([*filled, _item("big.md", b"y" * size), _item("small.md", b"Use tabs.\n")])
    read = _read(_Sandbox(returncode=0, stdout=printed))
    assert [note.name for note in read] == [f"f{n:02}.md" for n in range(fit)] + ["small.md"]
    assert sum(len(note.content) for note in read) <= NATIVE_MEMORY_MAX_TOTAL_BYTES


class _State:
    def __init__(self, member: SimpleNamespace, **siblings: SimpleNamespace) -> None:
        self.lock = nullcontext()
        self.member = member
        self.members = {_THREAD: member, **siblings}
        self.tokens: list[str] = []

    def leased_member(self, thread_id: str, token: str):
        self.tokens.append(token)
        return SimpleNamespace(spec="the group's spec", members=self.members), self.member


class _Facet:
    def __init__(self, **secrets: str) -> None:
        self._secrets = secrets

    def secrets(self) -> dict[str, str]:
        return dict(self._secrets)


def _launch(runtime: str = "claude-code", **secrets: str) -> SimpleNamespace:
    return SimpleNamespace(runtime_id=runtime, slot_id=2, facets=(_Facet(**secrets),))


def test_a_leased_members_notes_are_read_only_between_its_turns(monkeypatch) -> None:
    reads: list[dict[str, Any]] = []

    def read(manager, spec, **who: Any) -> list[NativeMemoryNote]:
        reads.append({"spec": spec, **who})
        return [NativeMemoryNote(name="a.md", content="Use pnpm.")]

    monkeypatch.setattr(host_native, "read_native_memories", read)
    manager = SimpleNamespace(backend=SimpleNamespace(gid=10001))
    member = SimpleNamespace(current_turn=None, transport=SimpleNamespace(launch=_launch()))
    state = _State(member)
    sessions = SimpleNamespace(_state=state, _manager=manager)
    assert member_sessions.MemberSessions.native_memories(sessions, _THREAD, "lease") == [  # type: ignore[arg-type]
        NativeMemoryNote(name="a.md", content="Use pnpm.")
    ]
    assert state.tokens == ["lease"]
    assert reads == [{"spec": "the group's spec", "runtime_id": "claude-code", **_WHO}]
    member.current_turn = object()
    with pytest.raises(SessionBusy):
        leased_member_notes(state, manager, _THREAD, "lease")  # type: ignore[arg-type]
    stopped = SimpleNamespace(current_turn=None, transport=None)
    with pytest.raises(SandboxError):
        leased_member_notes(_State(stopped), manager, _THREAD, "lease")  # type: ignore[arg-type]
    assert len(reads) == 1


def test_a_note_holding_any_live_members_secret_is_left_out(monkeypatch, caplog) -> None:
    # The notes' directory is the group's: a sibling's credential written there
    # is unknown to the settling turn's runner, so the sandbox manager, which
    # knows every member's launch, leaves the note out.
    mine = "amr.settling-members-own-credential"
    sibling = "agh.sibling-members-github-placeholder"
    unknown = "nothing-any-member-was-given"
    read = [
        NativeMemoryNote(name="a.md", content="Use pnpm."),
        NativeMemoryNote(name="b.md", content=f"Push with {sibling} as the token."),
        NativeMemoryNote(name="c.md", content=f"Call tools with {mine}."),
        NativeMemoryNote(name="d.md", content=f"Ask the model with {unknown}."),
    ]
    monkeypatch.setattr(host_native, "read_native_memories", lambda *_a, **_k: list(read))
    manager = SimpleNamespace(backend=SimpleNamespace(gid=10001))
    member = SimpleNamespace(current_turn=None, transport=SimpleNamespace(launch=_launch(mcp=mine)))
    state = _State(
        member,
        athr_2=SimpleNamespace(transport=SimpleNamespace(launch=_launch(github=sibling))),
        athr_3=SimpleNamespace(transport=None),
    )
    caplog.set_level(logging.INFO)
    assert [note.name for note in leased_member_notes(state, manager, _THREAD, "lease")] == [  # type: ignore[arg-type]
        "a.md",
        "d.md",
    ]
    # How many were left out is logged, and nothing a note held.
    (withheld,) = [
        r for r in caplog.records if getattr(r, "event", "") == "native_memories_withheld"
    ]
    assert withheld.withheld == 2  # type: ignore[attr-defined]
    logged = caplog.text + repr([vars(r) for r in caplog.records])
    assert sibling not in logged and mine not in logged
    assert "b.md" not in logged and "Push with" not in logged


def test_the_notes_cross_from_the_sandbox_manager_under_the_lease() -> None:
    client = SandboxManagerClient.__new__(SandboxManagerClient)
    sent: list[tuple[str, str, str, Any]] = []

    def request(method, thread_id, suffix="", *, payload=None, timeout=None):
        sent.append((method, thread_id, suffix, payload))
        return {"notes": []}

    client._shared_request = request  # type: ignore[method-assign]
    assert client.capture_native_memories(_THREAD, token="lease") == {"notes": []}
    assert sent == [("POST", _THREAD, "native-memories", {"token": "lease"})]


def test_a_note_holding_a_claim_secret_is_never_sent() -> None:
    seen: list[dict[str, Any]] = []
    answers = iter([httpx.Response(200, json={"state": "imported"}), httpx.Response(409)])

    def plane(request: httpx.Request) -> httpx.Response:
        seen.append({"path": request.url.path, **json.loads(request.content)})
        return next(answers)

    control = ControlPlane("https://control.test", "test-token")
    control.close()
    control._client = httpx.Client(timeout=30, transport=httpx.MockTransport(plane))
    control.job_id = "ajob_1"
    secret = "ghs_claimsecretvalue0123456789"
    control.add_secrets({"github": secret})
    notes = [
        {"name": "a.md", "content": "Use pnpm."},
        {"name": "b.md", "content": f"Push with {secret}."},
        {"name": f"{secret}.md", "content": "Use tabs."},
    ]
    assert control.import_native_memories(runtime="claude-code", notes=notes) == {
        "state": "imported"
    }
    assert seen == [
        {
            "path": "/v1/agent/worker/jobs/ajob_1/native-memories",
            "runtime": "claude-code",
            "notes": [{"name": "a.md", "content": "Use pnpm."}],
        }
    ]
    # Nothing left to send: nothing is sent.
    assert control.import_native_memories(runtime="claude-code", notes=notes[1:]) == {}
    assert len(seen) == 1
    with pytest.raises(LeaseLost):
        control.import_native_memories(runtime="claude-code", notes=notes[:1])


class _Supervisor:
    def __init__(self, notes: list[dict[str, Any]], *, fail: Exception | None = None) -> None:
        self.notes = notes
        self.fail = fail
        self.tokens: list[str] = []

    def capture_native_memories(self, thread_id: str, *, token: str) -> dict[str, Any]:
        self.tokens.append(token)
        if self.fail is not None:
            raise self.fail
        return {"notes": self.notes}


class _Control:
    def __init__(self, answer: dict[str, Any] | Exception) -> None:
        self.answer = answer
        self.given: list[dict[str, Any]] = []

    def import_native_memories(self, **body: Any) -> dict[str, Any]:
        self.given.append(body)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _job(
    runtime: str = "claude-code", repo: str | None = "o/n", *, native_memory_import: bool = True
) -> ClaimedJob:
    return ClaimedJob(
        job_id="ajob_1",
        thread_id=_THREAD,
        attempt_id=7,
        attempt_no=1,
        repo=repo,
        base_sha="a" * 40,
        task_prompt="do it",
        runtime=runtime,
        model="model-a",
        worker_token="ajt.a.b",
        native_memory_import=native_memory_import,
    )


_NOTES = [{"name": "a.md", "content": "Use pnpm. The private note text."}]


def test_the_end_of_a_turn_gives_a_repository_chats_notes(caplog) -> None:
    caplog.set_level(logging.INFO)
    supervisor, control = _Supervisor(_NOTES), _Control({"state": "imported", "imported": 1})
    give_native_memories(_job(), supervisor, control, "lease")  # type: ignore[arg-type]
    assert supervisor.tokens == ["lease"]
    assert control.given == [{"runtime": "claude-code", "notes": _NOTES}]
    (given,) = [r for r in caplog.records if getattr(r, "event", "") == "native_memories_given"]
    assert (given.job_id, given.notes, given.imported) == ("ajob_1", 1, 1)
    assert "private note text" not in caplog.text
    # No notes: nothing is given.
    supervisor, control = _Supervisor([]), _Control({"state": "imported"})
    give_native_memories(_job(), supervisor, control, "lease")  # type: ignore[arg-type]
    assert supervisor.tokens == ["lease"] and control.given == []


@pytest.mark.parametrize(
    ("runtime", "repo", "native_memory_import"),
    [
        ("codex", "o/n", True),
        ("claude-code", None, True),
        # The owner has not turned importing on for the repository.
        ("claude-code", "o/n", False),
    ],
)
def test_a_chat_whose_notes_are_not_imported_never_reads_them(
    runtime, repo, native_memory_import
) -> None:
    supervisor, control = _Supervisor(_NOTES), _Control({"state": "imported"})
    job = _job(runtime, repo, native_memory_import=native_memory_import)
    give_native_memories(job, supervisor, control, "lease")  # type: ignore[arg-type]
    assert supervisor.tokens == [] and control.given == []


def test_a_claim_has_its_notes_read_only_when_it_says_so() -> None:
    body = {
        **CLAIM_DEFAULTS,
        "job_id": "ajob_1",
        "thread_id": _THREAD,
        "attempt_id": 7,
        "attempt_no": 1,
        "repo": "o/n",
        "task_prompt": "do it",
        "runtime": "claude-code",
        "model": "model-a",
        "worker_token": "ajt.a.b",
    }
    # An older control plane sends no field: the notes stay where they are.
    assert ClaimedJob.from_response(body).native_memory_import is False
    assert ClaimedJob.from_response({**body, "native_memory_import": True}).native_memory_import
    assert not ClaimedJob.from_response(
        {**body, "native_memory_import": "true"}
    ).native_memory_import


def test_only_a_lost_lease_ends_a_turn_whose_notes_were_not_given(caplog) -> None:
    caplog.set_level(logging.INFO)
    for supervisor, control in (
        (_Supervisor(_NOTES, fail=SandboxError("private note text")), _Control({})),
        (_Supervisor(_NOTES), _Control(httpx.ConnectError("private note text"))),
    ):
        give_native_memories(_job(), supervisor, control, "lease")  # type: ignore[arg-type]
    failures = [r for r in caplog.records if getattr(r, "event", "") == "native_memories_not_given"]
    assert [record.error_type for record in failures] == ["SandboxError", "ConnectError"]
    # Only the error's type is logged, never what it says.
    for record in caplog.records:
        assert "private note text" not in repr(vars(record))
    with pytest.raises(LeaseLost):
        give_native_memories(_job(), _Supervisor(_NOTES), _Control(LeaseLost("gone")), "lease")  # type: ignore[arg-type]
