"""The commands and file calls of a conversation, read from its spans and its log."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.attempt_ledger import seed_attempt
from tests.support.tool_calls import NOON, OTHER, OWNER, Calls, conversation, log, records_of
from tests.unit.test_acp_session import _MODEL, _AcpProcess, _answer, _opened, _session, _update

from cloud_agent.file_activity.files import MAX_FILE_CALLS, files_of
from cloud_agent.file_activity.operations import operations_of
from cloud_agent_host.drivers import TurnInput
from cloud_agent_shared.trajectory.records import End, Grow, Note, Open, Window

if TYPE_CHECKING:
    from cloud_agent.domain.tool_calls import CommandCall, ConversationCalls
    from cloud_agent.file_activity.models import FileOperation

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
_IMAGE = json.dumps([{"type": "image", "source": {"type": "base64", "data": "iVBO" * 50_000}}])


async def _commands(
    store: Any, job_id: str, *, user_id: str = OWNER, limit: int = 100, chars: int = 8000
) -> ConversationCalls[CommandCall]:
    read = await store.tool_calls.commands(job_id, user_id=user_id, limit=limit, chars=chars)
    assert read is not None
    return read


async def _operations(store: Any, job_id: str) -> list[FileOperation]:
    """What was done to files, the oldest first."""
    read = await store.tool_calls.file_calls(job_id, user_id=OWNER, limit=MAX_FILE_CALLS)
    assert read is not None
    return [operation for call in reversed(read.calls) for operation in operations_of(call)]


async def _did(db: Any, store: Any, name: str, given: Any, **more: Any) -> list[FileOperation]:
    """What one call of Claude Code did to files."""
    [turn] = await conversation(db, store)
    calls = Calls()
    calls.add(name, given, **more)
    await log(db, turn, calls.records)
    return await _operations(store, turn.job_id)


async def test_a_conversations_commands_come_newest_first_with_their_turns(ledger_db, ledger_store):
    first, second = await conversation(ledger_db, ledger_store, turns=2)
    for turn, names in ((second, ["c", "d"]), (first, ["a", "b"])):
        calls = Calls()
        for name in names:
            calls.add("Bash", {"command": name})
            calls.add("Read", {"file_path": "/w/a.py"})
        await log(ledger_db, turn, calls.records)

    read = await _commands(ledger_store, first.job_id)

    assert [(told.command, told.call.job_id, told.call.turn_no) for told in read.calls] == [
        ("d", second.job_id, 2),
        ("c", second.job_id, 2),
        ("b", first.job_id, 1),
        ("a", first.job_id, 1),
    ]
    assert (read.turns, read.attempts, read.total) == (2, 2, 4)
    newest = read.calls[0].call
    assert newest.span_id == f"{second.attempt_id}:3"
    assert (newest.span.state, newest.span.duration_ms) == ("done", 1000)


async def test_somebody_elses_and_a_deleted_conversation_are_absent(ledger_db, ledger_store):
    [turn] = await conversation(ledger_db, ledger_store)
    calls = Calls()
    calls.add("Bash", {"command": "ls"})
    await log(ledger_db, turn, calls.records)
    [told] = (await _commands(ledger_store, turn.job_id)).calls
    port = ledger_store.tool_calls

    assert await port.commands(turn.job_id, user_id=OTHER, limit=9, chars=9) is None
    assert await port.file_calls(turn.job_id, user_id=OTHER, limit=9) is None
    [output] = await port.outputs([told.call], user_id=OTHER, chars=9)
    assert (output.text, output.chars) == ("", 0)

    await ledger_db.execute("UPDATE agent_threads SET deleted_at = NOW()")
    assert await port.commands(turn.job_id, user_id=OWNER, limit=9, chars=9) is None
    assert await port.file_calls(turn.job_id, user_id=OWNER, limit=9) is None


async def test_a_retried_turn_has_the_calls_of_both_attempts(ledger_db, ledger_store):
    [turn] = await conversation(ledger_db, ledger_store)
    job = {"id": turn.job_id, "thread_id": await ledger_db.fetchval("SELECT id FROM agent_threads")}
    _, again = await seed_attempt(ledger_db, ledger_store, job=job, attempt_no=2, finished_at=NOON)
    await ledger_db.execute(
        "UPDATE agent_attempts SET status = 'superseded' WHERE id = $1", turn.attempt_id
    )
    for attempt in (turn, turn._replace(attempt_id=again)):
        calls = Calls()
        calls.add("Bash", {"command": "make"})
        await log(ledger_db, attempt, calls.records)

    read = await _commands(ledger_store, turn.job_id)

    assert [(told.call.attempt_no, told.call.superseded) for told in read.calls] == [
        (2, False),
        (1, True),
    ]


async def test_the_turns_that_a_fork_copied_are_counted_and_not_read(ledger_db, ledger_store):
    copied, own = await conversation(ledger_db, ledger_store, turns=2)
    for turn in (copied, own):
        calls = Calls()
        calls.add("Bash", {"command": "ls"})
        await log(ledger_db, turn, calls.records)
    await ledger_db.execute(
        "UPDATE agent_jobs SET fork_source_job_id = id, state = 'cancelled' WHERE id = $1",
        copied.job_id,
    )

    read = await _commands(ledger_store, own.job_id)

    assert (read.turns, read.copied_turns, read.total) == (1, 1, 1)
    assert [told.call.job_id for told in read.calls] == [own.job_id]


@pytest.mark.parametrize(
    ("runtime", "tool", "given", "command"),
    [
        ("claude-code", "Bash", {"command": "npm test"}, "npm test"),
        ("codex", "commandExecution", "/bin/bash -lc 'npm test'", "/bin/bash -lc 'npm test'"),
        ("codex", "exec_command", {"cmd": "npm test"}, "npm test"),
        ("codex", "shell", {"command": ["npm", "test"]}, '["npm", "test"]'),
        ("pi", "bash", {"command": "npm test"}, "npm test"),
        ("opencode", "bash", {"command": "npm test"}, "npm test"),
        ("kilo", "bash", {"command": "npm test"}, "npm test"),
        # Another agent's tool, a tool of a server, and calls without a command.
        ("codex", "bash", {"command": "npm test"}, None),
        ("pi", "commandExecution", "npm test", None),
        ("claude-code", "mcp__box__bash", {"command": "npm test"}, None),
        ("claude-code", "Read", {"command": "npm test"}, None),
        ("claude-code", "Bash", {"command": ""}, None),
        ("claude-code", "Bash", {"command": None}, None),
        ("claude-code", "Bash", None, None),
    ],
)
async def test_what_each_agent_calls_a_command(
    ledger_db, ledger_store, runtime, tool, given, command
):
    [turn] = await conversation(ledger_db, ledger_store, runtime=runtime)
    calls = Calls()
    calls.add(tool, given)
    await log(ledger_db, turn, calls.records)

    read = await _commands(ledger_store, turn.job_id)

    assert [told.command for told in read.calls] == ([] if command is None else [command])
    assert read.total == len(read.calls)


@pytest.mark.parametrize(
    ("kind", "given", "command"),
    [
        ("execute", {"command": "pytest -q"}, "pytest -q"),
        # An agent can say what runs in the call's title alone.
        ("execute", {}, "Run pytest"),
        ("read", {"command": "pytest -q"}, None),
        (None, {"command": "pytest -q"}, None),
    ],
)
async def test_an_agent_over_acp_says_which_of_its_calls_are_commands(
    ledger_db, ledger_store, kind, given, command
):
    [turn] = await conversation(ledger_db, ledger_store, runtime="grok")
    calls = Calls()
    calls.add("Run pytest", given, data={} if kind is None else {"kind": kind})
    await log(ledger_db, turn, calls.records)
    read = await _commands(ledger_store, turn.job_id)
    assert [told.command for told in read.calls] == ([] if command is None else [command])


async def test_a_command_says_where_it_ran_and_whether_it_went_on(ledger_db, ledger_store):
    [turn] = await conversation(ledger_db, ledger_store)
    calls = Calls()
    calls.add("Bash", {"command": "asked", "run_in_background": True, "cwd": "/w"})
    calls.add("Bash", {"command": "not", "run_in_background": False, "workdir": "/v"})
    moved = calls.add("Bash", {"command": "moved"}, state="open")
    window = Window(started_at=NOON, duration_ms=70)
    records = [*calls.records, Note(no=moved, facts={"returned_ms": 40}), Note(no=1, window=window)]
    await log(ledger_db, turn, records)

    read = await _commands(ledger_store, turn.job_id, chars=3)

    assert [
        (told.command, told.command_chars, told.background, told.cwd) for told in read.calls
    ] == [("mov", 5, True, None), ("not", 3, False, "/v"), ("ask", 5, True, "/w")]
    measured = read.calls[-1].call.span
    assert (measured.clock, measured.duration_ms) == ("exact", 70)


async def test_the_end_of_background_work_can_be_told_in_a_later_turn(ledger_db, ledger_store):
    """The later turn ran no command. A runtime may give the id of a call or of its work again."""
    first, second = await conversation(ledger_db, ledger_store, turns=2)

    def launched(call_id: str, task_id: str) -> list[tuple[str, dict[str, Any]]]:
        told = {"tool_use_id": call_id, "structured_output": {"backgroundTaskId": task_id}}
        call = {"name": "Bash", "id": call_id, "input": {"command": call_id}}
        return [("tool_use", call), ("tool_result", told)]

    def ended(call_id: str, task_id: str, status: str) -> tuple[str, dict[str, Any]]:
        names = {"tool_use_id": call_id, "task_id": task_id, "status": status}
        return "lifecycle", {"phase": "background_task_ended", **names}

    said = [*launched("a", "b1"), *launched("b", "b2"), *launched("c", "b3"), *launched("d", "b4")]
    await log(ledger_db, first, records_of("claude-code", [*said, ended("a", "b1", "completed")]))
    later = [ended("b", "b2", "failed"), ended("c", "b9", "completed"), ended("x", "b4", "killed")]
    await log(ledger_db, second, records_of("claude-code", later))

    read = await _commands(ledger_store, second.job_id)

    assert {told.command: (told.call.span.state, told.ended_later) for told in read.calls} == {
        "a": ("done", None),
        "b": ("open", "failed"),
        "c": ("open", None),
        "d": ("open", None),
    }
    assert all(told.background for told in read.calls)


async def test_an_output_is_that_of_the_end_or_what_was_printed_so_far(ledger_db, ledger_store):
    [turn] = await conversation(ledger_db, ledger_store)
    long = "line of é\n" * 30_000
    calls = Calls()
    calls.add("Bash", {"command": "said at the end"}, gave=long)
    calls.add("Bash", {"command": "structured"}, gave=[{"type": "text"}])
    calls.add("Bash", {"command": "silent"}, gave=None)
    printing = [
        Grow(no=4, text="gone"),
        Grow(no=4, text="one ", reset=True),
        Grow(no=4, text="two "),
        Grow(no=4, text="three"),
    ]
    ended = [Grow(no=5, text="as it ran"), End(no=5, at=NOON), Grow(no=5, text="too late")]
    told = [Grow(no=6, text="as it ran"), End(no=6, at=NOON, output="in the end")]
    for more in (printing, ended, told):
        calls.add("Bash", {"command": "prints"}, state="open")
        calls.records.extend(more)
    await log(ledger_db, turn, calls.records)
    commands = [each.call for each in reversed((await _commands(ledger_store, turn.job_id)).calls)]

    outputs = await ledger_store.tool_calls.outputs(commands, user_id=OWNER, chars=20)

    assert [(output.text, output.chars) for output in outputs] == [
        (long[:20], len(long)),
        ('[{"type": "text"}]', 18),
        ("", 0),
        ("one two three", 13),
        ("as it ran", 9),
        ("in the end", 10),
    ]


async def test_only_the_newest_calls_are_read_and_the_rest_are_counted(ledger_db, ledger_store):
    turns = await conversation(ledger_db, ledger_store, turns=2)
    for turn in turns:
        calls = Calls()
        for no in range(3):
            calls.add("Bash", {"command": f"{turn.attempt_id}.{no}"})
            calls.add("Read", {"file_path": f"/w/{turn.attempt_id}.{no}"})
        await log(ledger_db, turn, calls.records)
    newest, older = turns[1].attempt_id, turns[0].attempt_id
    expected = [f"{newest}.2", f"{newest}.1", f"{newest}.0", f"{older}.2"]

    commands = await _commands(ledger_store, turns[0].job_id, limit=4)
    files = await ledger_store.tool_calls.file_calls(turns[0].job_id, user_id=OWNER, limit=4)

    assert ([told.command for told in commands.calls], commands.total) == (expected, 6)
    assert ([told.path for told in files.calls], files.total) == ([f"/w/{n}" for n in expected], 6)


class _Counting:
    """The pool, and what its statements answered."""

    def __init__(self, pool: Any) -> None:
        self.pool = pool
        self.rows: list[int] = []
        self.characters = 0

    def acquire(self) -> Any:
        return self

    def transaction(self, **_: object) -> Any:
        return self

    async def execute(self, _: str) -> None:
        """What a read sets for its statements."""

    async def __aenter__(self) -> Any:
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def fetchrow(self, statement: str, *arguments: Any) -> Any:
        return (await self.fetch(statement, *arguments) or [None])[0]

    async def fetch(self, statement: str, *arguments: Any) -> Any:
        rows = await self.pool.fetch(statement, *arguments)
        self.rows.append(len(rows))
        self.characters += sum(len(value) for row in rows for value in row if type(value) is str)
        return rows


async def test_a_conversation_of_20000_calls_moves_a_bounded_amount(ledger_db, ledger_store):
    """The number of statements and rows, and no text that a call read or wrote."""
    [turn] = await conversation(ledger_db, ledger_store)
    calls = Calls()
    text = "a line of a file\n" * 20
    for no in range(10_000):
        calls.add("Bash", {"command": f"echo {no}"}, gave=text)
        calls.add("Write", {"file_path": f"/w/{no % 100}.py", "content": text})
    await log(ledger_db, turn, calls.records)
    pool = _Counting(ledger_db)
    port = type(ledger_store.tool_calls)(pool)

    commands = await port.commands(turn.job_id, user_id=OWNER, limit=2000, chars=8000)
    await port.outputs([told.call for told in commands.calls[:50]], user_id=OWNER, chars=100)
    assert (len(commands.calls), commands.total) == (2000, 10_000)
    assert pool.rows == [1, 2000, 50]
    assert pool.characters < 2050 * 300

    pool.rows, pool.characters = [], 0
    files = await port.file_calls(turn.job_id, user_id=OWNER, limit=5000)
    assert (len(files.calls), files.total) == (5000, 10_000)
    assert pool.rows == [1, 5000]
    assert pool.characters < 5000 * 300
    assert {told.lines for told in files.calls} == {20}


#: Reads, writes, lines added and removed. None for a side whose lines are not known.
Counts = tuple[int, int, int | None, int | None]

_AGENTS: dict[str, dict[str, Any]] = json.loads(
    (_FIXTURES / "file_tool_calls.json").read_text("utf-8")
)["agents"]
_WITH_AN_EDIT_TOOL: dict[str, Counts] = {
    "/workspace/old.py": (1, 1, 2, 1),
    # Every match was replaced, and how many there were is not recorded.
    "/workspace/many.py": (1, 1, None, None),
    "/workspace/new.py": (0, 1, 2, None),
}
_WITH_A_PATCH_TOOL: dict[str, Counts] = {
    "new.py": (0, 1, 2, 0),
    "old.py": (0, 1, 2, 1),
    "gone.py": (0, 1, 0, None),
    "moved.py": (0, 1, 1, 1),
}
_FILES: dict[str, dict[str, Counts]] = {
    "claude-code": _WITH_AN_EDIT_TOOL,
    "codex": {
        # Lines of a new or deleted file count whatever character they begin with.
        "/workspace/list.md": (0, 1, 3, 0),
        "/workspace/moved.py": (0, 1, 1, 1),
        "/workspace/new.py": (0, 1, 3, 0),
        "/workspace/old.py": (0, 1, 0, 2),
    },
    "pi": {"old.py": (1, 1, 3, 2), "new.py": (0, 1, 2, None)},
    "opencode": _WITH_AN_EDIT_TOOL,
    "opencode, GPT model": _WITH_A_PATCH_TOOL,
    "kilo": _WITH_AN_EDIT_TOOL,
    "kilo, GPT model": _WITH_A_PATCH_TOOL,
    "acp": {
        "/workspace/app.py": (1, 1, None, None),
        "/workspace/gone.py": (0, 1, None, None),
        "/workspace/moved.py": (0, 1, None, None),
    },
}


def _told(tmp_path: Path, *lines: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """The events of an ACP agent's calls, from the updates it sent in a turn."""
    process = _AcpProcess(*_opened(), *lines, _answer("prompt-3", {"stopReason": "end_turn"}))
    session, _ = _session(process, tmp_path)
    turn = session.start_turn(TurnInput(prompt="go", model=_MODEL))
    told = [(event.event_type, event.payload) for event in turn.iter_events()]
    return [row for row in told if row[0] in {"tool_use", "tool_result"}]


@pytest.mark.parametrize("agent", list(_AGENTS))
async def test_the_files_that_an_agents_own_calls_name(ledger_db, ledger_store, agent, tmp_path):
    events: list[tuple[str, dict[str, Any]]] = []
    for kind, payload in _AGENTS[agent].get("events", ()):
        events.append((kind, payload))
        if kind == "tool_use":
            done = {"tool_use_id": payload["id"], "content": "ok", "is_error": False}
            events.append(("tool_result", done))
    updates = _AGENTS[agent].get("updates", ())
    events += _told(tmp_path, *(_update("tool_call", **update) for update in updates))
    runtime = "grok" if agent == "acp" else agent.split(",")[0]
    [turn] = await conversation(ledger_db, ledger_store, runtime=runtime)
    await log(ledger_db, turn, records_of(runtime, events))

    operations = await _operations(ledger_store, turn.job_id)

    assert {
        row.path: (
            row.reads,
            row.writes,
            None if row.added_unknown_ops else row.added,
            None if row.removed_unknown_ops else row.removed,
        )
        for row in files_of(operations)
    } == _FILES[agent]
    assert all(operation.path for operation in operations if operation.kind != "search")


async def test_an_agent_over_acp_can_name_the_file_only_in_the_end(
    ledger_db, ledger_store, tmp_path
):
    announced = {"toolCallId": "t1", "title": "Edit", "kind": "edit", "status": "pending"}
    finished = {
        "toolCallId": "t1",
        "status": "completed",
        "content": [{"type": "diff", "path": "/workspace/app.py", "newText": "b\n"}],
    }
    lines = [_update("tool_call", **announced), _update("tool_call_update", **finished)]
    [turn] = await conversation(ledger_db, ledger_store, runtime="grok")
    await log(ledger_db, turn, records_of("grok", _told(tmp_path, *lines)))
    [operation] = await _operations(ledger_store, turn.job_id)
    assert (operation.path, operation.kind) == ("/workspace/app.py", "edit")


async def test_an_edit_counts_the_lines_that_the_chats_card_does(ledger_db, ledger_store):
    cases = json.loads((_FIXTURES / "edit_line_counts.json").read_text("utf-8"))["cases"]
    [turn] = await conversation(ledger_db, ledger_store)
    calls = Calls()
    for no, case in enumerate(cases):
        edit = {"old_string": case["old"], "new_string": case["new"], "replace_all": False}
        calls.add("Edit", {"file_path": f"/w/{no}", **edit})
    await log(ledger_db, turn, calls.records)
    counted = [(one.added, one.removed) for one in await _operations(ledger_store, turn.job_id)]
    assert dict(zip((case["name"] for case in cases), counted, strict=True)) == {
        case["name"]: (case["added"], case["removed"]) for case in cases
    }


@pytest.mark.parametrize(
    ("given", "lines"),
    [
        (
            {"edits": [{"oldText": "a", "newText": "a\nb"}, {"oldText": "c\n", "newText": ""}]},
            (1, 1),
        ),
        ({"edits": [{"oldText": "a", "newText": "b", "replaceAll": True}]}, (None, None)),
        # Either spelling counts.
        (
            {"old_string": "a", "new_string": "b", "replace_all": False, "replaceAll": True},
            (None, None),
        ),
        ({"old_string": "a", "new_string": "b", "replace_all": "false"}, (None, None)),
        ({"new_string": "a\nb"}, (2, None)),
        ({"old_string": 1, "new_string": 2}, (None, None)),
        ({"edits": []}, (None, None)),
        ({"edits": None}, (None, None)),
        ({"edits": [None, "x"]}, (None, None)),
        ({}, (None, None)),
    ],
)
async def test_the_texts_of_an_edit(ledger_db, ledger_store, given, lines):
    given = {"file_path": "/w/a.py", **given}
    [operation] = await _did(ledger_db, ledger_store, "MultiEdit", given)
    assert (operation.path, operation.added, operation.removed) == ("/w/a.py", *lines)


@pytest.mark.parametrize(
    ("content", "lines"), [("", 0), ("\n", 1), ("a", 1), ("a\nb\n", 2), (None, None), (5, None)]
)
async def test_the_lines_of_a_whole_text(ledger_db, ledger_store, content, lines):
    given = {"file_path": "/w/a.py", "content": content}
    [operation] = await _did(ledger_db, ledger_store, "Write", given)
    assert (operation.added, operation.removed) == (lines, None)


@pytest.mark.parametrize(
    ("tool", "given", "path"),
    [
        ("Read", {"file_path": "/w/a.py"}, "/w/a.py"),
        ("read", {"filePath": "/w/a.py"}, "/w/a.py"),
        ("NotebookEdit", {"notebook_path": "/w/a.ipynb"}, "/w/a.ipynb"),
        ("mcp__files__read_file", {"path": "/w/a.py"}, "/w/a.py"),
        ("Read", {"file_path": 5}, None),
        ("Read", {"file_path": ["/w/a.py"]}, None),
        ("Read", ["/w/a.py"], None),
        ("Read", "/w/a.py", None),
        ("Read", None, None),
        # What a search looks through is most often a directory.
        ("Grep", {"pattern": "x", "path": "/w/src"}, None),
        ("Grep", {"pattern": "x", "file_path": "/w/a.py"}, "/w/a.py"),
        ("ls", {"path": "/w/src"}, "/w/src"),
    ],
)
async def test_the_file_that_a_call_names(ledger_db, ledger_store, tool, given, path):
    [operation] = await _did(ledger_db, ledger_store, tool, given)
    assert operation.path == path


async def test_a_command_is_not_searched_for_files(ledger_db, ledger_store):
    given = {"command": "cat /w/a.py > /w/b.py", "file_path": "/w/a.py"}
    assert await _did(ledger_db, ledger_store, "Bash", given) == []


@pytest.mark.parametrize(
    ("gave", "kind"),
    [
        (_IMAGE, "image"),
        ('[{"type": "text", "text": "a \\"quoted\\" name"}, ' + _IMAGE[1:], "image"),
        # The adapter cuts a long output, which leaves no JSON.
        (_IMAGE[:4000], "image"),
        ('1\t[{"type": "image", "source": {}}]', "read"),
        (json.dumps([{"type": "text", "text": _IMAGE[:200]}]), "read"),
        ('{"type": "image"}', "read"),
    ],
)
async def test_a_read_is_an_image_only_if_it_gave_one_back(ledger_db, ledger_store, gave, kind):
    [operation] = await _did(
        ledger_db, ledger_store, "Read", {"file_path": "/w/logo.png"}, gave=gave
    )
    assert operation.kind == kind


async def test_a_long_patch_is_read_whole(ledger_db, ledger_store):
    patch = "*** Begin Patch\n*** Add File: a.py\n" + "+a line é\n" * 30_000
    patch += "*** Update File: b.py\n*** Move to: c.py\n@@\n-old\n+new\n*** End Patch"
    for given in (patch, {"patchText": patch}):
        added, moved = await _did(ledger_db, ledger_store, "apply_patch", given)
        assert (added.path, added.added, added.removed) == ("a.py", 30_000, 0)
        assert (moved.path, moved.renamed_to, moved.added, moved.removed) == ("b.py", "c.py", 1, 1)


async def test_a_codex_change_has_the_files_of_its_end(ledger_db, ledger_store):
    """A call names its first files as it opens, and all of them once it is over."""
    [turn] = await conversation(ledger_db, ledger_store, runtime="codex")
    first = {"path": "/w/a", "kind": {"type": "add"}, "diff": "one\n"}
    more = [first, None, 5, {"path": "/w/b", "kind": {"type": "update"}, "diff": "-x\n+y"}]
    records = [
        Open(no=1, kind="tool", name="fileChange", at=NOON, input={"changes": [first]}),
        End(no=1, at=NOON, output={"changes": more}),
        Open(no=2, kind="tool", name="fileChange", at=NOON, input={"changes": [first]}),
        Open(no=3, kind="tool", name="fileChange", at=NOON, input={"changes": None}),
        Open(no=4, kind="tool", name="imageView", at=NOON, input={"path": "/w/logo.png"}),
    ]
    await log(ledger_db, turn, records)
    assert [
        (one.path, one.kind, one.status, one.added, one.removed, one.patch_files)
        for one in await _operations(ledger_store, turn.job_id)
    ] == [
        ("/w/a", "write", "succeeded", 1, 0, 2),
        ("/w/b", "edit", "succeeded", 1, 1, 2),
        ("/w/a", "write", "not_recorded", None, None, 1),
        ("/w/logo.png", "image", "not_recorded", None, None, None),
    ]
