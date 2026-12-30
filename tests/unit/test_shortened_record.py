"""A record of Claude Code or Codex past the line limit is read without its large values.

The CLI had done the work the record tells of, so the turn, its calls and the chat go on.
"""

from __future__ import annotations

import json
import random
import sys
import tracemalloc

import pytest
from tests.support.model_urls import connection_url
from tests.support.process_backend import ProcessBackend
from tests.unit.test_live_sessions import _codex_turn

from cloud_agent_host import bounded_output
from cloud_agent_host.bounded_output import MAX_PROTOCOL_LINE_BYTES, protocol_lines
from cloud_agent_host.container.sandbox import SandboxSpec
from cloud_agent_host.drivers import LaunchContext, TurnInput
from cloud_agent_host.runtimes import ClaudeCodeRuntime, CodexRuntime
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.shortened_record import LISTS_CUT, OMITTED, SHORTENED, ShortenedRecord
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.secret_redaction import SecretRedactor

_FILE = "A" * 5000


def _shortened(record: str, piece: int | None = None, first_to_go: str | None = None) -> str:
    shortened = ShortenedRecord(first_to_go=first_to_go)
    step = piece or len(record)
    for at in range(0, len(record), step):
        shortened.feed(record[at : at + step])
    return shortened.finish()


def _compact(value: object) -> str:
    """As both CLIs write JSON: with no blanks, and text beyond ASCII as it is."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def _claude_result(content: object, structured: object, **fields: object) -> dict:
    """A tool's result in Claude Code 2.1.337's order of keys."""
    block = {"tool_use_id": "t1", "type": "tool_result", "content": content}
    return {
        "type": "user",
        "message": {"role": "user", "content": [block]},
        "parent_tool_use_id": None,
        "session_id": "s",
        "tool_use_result": structured,
        **fields,
    }


@pytest.mark.parametrize("piece", [1, 2, 3, 7, 1000, None])
def test_a_record_is_the_same_however_it_arrives(piece):
    record = {
        "type": "user",
        "quoted": 'say "hi" \\ and a slash at the end\\',
        "numbers": [1, -2.5e10, True, None, False],
        "empty": [{}, [], ""],
        "file": 'line "1" \\ é 😀\n' * 1000,
        "after": {"id": "t1"},
    }
    kept = json.loads(_shortened(_compact(record), piece))
    assert kept == {**record, "file": OMITTED, SHORTENED: True}


#: Seeds of :func:`test_whatever_is_kept_is_whole` whose records, the smallest, also arrive five
#: characters at a time, which takes seconds for a larger one. They cover both of ``first_to_go``.
_IN_SMALL_PIECES = {12, 14, 16}


@pytest.mark.parametrize("seed", range(20))
def test_whatever_is_kept_is_whole(seed):
    """Each text is the record's own or the notice, so none ends inside a secret."""
    rng = random.Random(seed)

    def value(depth: int) -> object:
        kind = rng.randrange(6 if depth < 6 else 3)
        if kind < 2:
            return rng.choice(['"', "\\", "é", "x", "\n"]) * rng.choice([1, 50, 350, 5000])
        if kind == 2:
            return rng.choice([None, True, 12345, -0.5])
        if kind == 3:
            return [value(depth + 1) for _ in range(rng.randrange(12))]
        return {f"k{n}": value(depth + 1) for n in range(rng.randrange(12))}

    def check(kept: object, whole: object) -> None:
        if isinstance(kept, dict):
            assert isinstance(whole, dict)
            for key, item in kept.items():
                check(item, whole[key])
        elif isinstance(kept, list):
            assert isinstance(whole, list)
            for item, original in zip(kept, whole, strict=False):
                check(item, original)
        else:
            assert kept in (whole, OMITTED)

    record = {"id": "t1", "a": [value(0) for _ in range(20)], "b": value(0), "last": "kept"}
    first_to_go = rng.choice([None, "k1"])
    pieces = (100, 9999, None, *([5] if seed in _IN_SMALL_PIECES else []))
    [shortened] = {_shortened(_compact(record), piece, first_to_go) for piece in pieces}
    kept = json.loads(shortened)
    assert kept.pop(SHORTENED) is True
    kept.pop(LISTS_CUT, None)
    assert (kept["id"], kept["last"]) == ("t1", "kept")
    check(kept, record)


@pytest.mark.parametrize(
    "record",
    [
        '{"id":"t1","list":[' + "1," * 1_000_000 + '1],"last":"kept"}',
        '{"id":"t1","list":[' + '{"line":"abc"},' * 200_000 + '1],"last":"kept"}',
        '{"id":"t1","deep":' + "[" * 200_000 + "]" * 200_000 + ',"last":"kept"}',
        '{"id":"t1","deep":' + '{"a":' * 200_000 + "1" + "}" * 200_000 + ',"last":"kept"}',
        '{"id":"t1","map":{"a":{'
        + ",".join(f'"{n}":{n}' for n in range(200_000))
        + '}},"last":"kept"}',
    ],
    ids=["numbers", "objects", "nested lists", "nested objects", "keys"],
)
def test_what_is_kept_is_small_and_ends_with_the_outer_fields(record):
    shortened = _shortened(record, 65_536)
    assert len(shortened) < 60_000
    kept = json.loads(shortened)
    assert (kept["id"], kept["last"], kept[SHORTENED]) == ("t1", "kept", True)


@pytest.mark.parametrize(
    "text",
    ["x" * 9000, '"' + "x" * 9000 + '"', "[" + "1," * 9000 + "1]", '{"a":' + "9" * 9000 + "}"]
    + ['{"a"' + mark * 200_000 for mark in (":", ":1", "]", " ", ' "b"', "{")]
    + ['{"a":[1,2', "{}}" * 9000],
)
def test_a_long_line_that_is_no_whole_object_is_the_notice(text):
    kept = _shortened(text, 1000)
    assert kept == OMITTED or json.loads(kept) == {SHORTENED: True}


def test_a_long_record_is_not_held_in_memory():
    limit = 1024 * 1024

    def chunks():
        yield '{"type":"user","tool_use_id":"t1","file":"'
        for _ in range(64):
            yield "x" * (limit // 2)
        yield '","last":"kept"}\n{"type":"result"}\n'

    tracemalloc.start()
    try:
        lines = list(protocol_lines(chunks(), max_bytes=limit, shorten=lambda _: ShortenedRecord()))
        _now, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert json.loads(lines[0])["last"] == "kept"
    assert lines[1] == '{"type":"result"}\n'
    assert peak < 3 * limit


def test_a_line_that_does_not_end_is_refused(monkeypatch):
    monkeypatch.setattr(bounded_output, "MAX_SHORTENED_LINE_BYTES", 50_000)
    read = []

    def chunks():
        yield '{"file":"'
        while True:
            read.append(1)
            yield "é" * 500

    lines = protocol_lines(chunks(), max_bytes=5000, shorten=lambda _: ShortenedRecord())
    with pytest.raises(SandboxError, match="byte limit"):
        next(lines)
    assert len(read) == 50

    # A line that only a notice stands in for is not held, however long it is.
    lines = protocol_lines(
        iter(["x" * 5000] * 100 + ["\n"]), max_bytes=5000, shorten=lambda _: "short"
    )
    assert list(lines) == ["short\n"]


@pytest.mark.parametrize(
    ("content", "structured", "shown", "recorded"),
    [
        (
            [{"type": "document", "source": {"type": "base64", "data": _FILE}}],
            {"type": "pdf", "file": {"filePath": "/w/a.pdf", "base64": _FILE}},
            OMITTED,
            {"type": "pdf", "file": {"filePath": "/w/a.pdf"}},
        ),
        (
            "The file /w/d.csv has been updated.",
            {"filePath": "/w/d.csv", "originalFile": _FILE, "structuredPatch": []},
            "The file /w/d.csv has been updated.",
            {"filePath": "/w/d.csv", "structuredPatch": []},
        ),
        (
            "Updated cell c0",
            {"cell_id": "c0", "original_file": _FILE, "updated_file": _FILE},
            "Updated cell c0",
            {"cell_id": "c0"},
        ),
        (_FILE, "Error: too much", OMITTED, None),
    ],
    ids=["read a PDF", "edited a text", "edited a notebook", "long output"],
)
def test_a_claude_result_closes_its_call_and_says_what_is_missing(
    content, structured, shown, recorded
):
    line = _shortened(_compact(_claude_result(content, structured, parent_tool_use_id="agent-1")))
    event = ClaudeCodeRuntime().parse_event(line)
    assert event is not None
    assert event.event_type == "tool_result"
    payload = dict(event.payload)
    assert payload.pop("structured_output", None) == recorded
    assert payload == {
        "tool_use_id": "t1",
        "is_error": False,
        "content": shown,
        "parent_tool_use_id": "agent-1",
        "truncated": True,
    }


def test_a_claude_call_does_not_give_the_notice_as_a_files_text():
    call = {"type": "tool_use", "id": "t1", "name": "Write"}
    call["input"] = {"file_path": "/w/a", "content": _FILE}
    record = {"type": "assistant", "message": {"id": "m", "content": [call]}}
    event = ClaudeCodeRuntime().parse_event(_shortened(_compact(record)))
    assert event is not None
    assert event.payload["input"] == {"file_path": "/w/a"}
    assert event.payload["truncated"] is True


def _item(method: str, **item: object) -> dict:
    return {"method": method, "params": {"item": item, "threadId": "thread-a", "turnId": "turn-a"}}


def _recorded_changes(tmp_path, changes: list[dict]) -> tuple[list[dict], bool]:
    """The files kept of a patch whose record Codex wrote past the limit, and if any are not."""
    _process, turn = _codex_turn(tmp_path)
    note = _item("item/completed", type="fileChange", id="f", changes=changes, status="completed")
    shorten = CodexRuntime().shorten_line("")
    shorten.feed(_compact(note))
    (event,) = turn.events_for_line(shorten.finish())
    assert (event.event_type, event.payload["truncated"]) == ("raw", True)
    notification = event.payload["notification"]
    return notification["params"]["item"]["changes"], notification.get(LISTS_CUT, False)


def test_the_files_of_a_long_codex_change_are_kept_without_their_diffs(tmp_path):
    changes = [
        {"path": "/w/old.csv", "kind": {"type": "delete"}, "diff": "row\n" * 5000},
        {"path": "/w/a.py", "kind": {"type": "update"}, "diff": "@@ -1 +1 @@\n-a\n+b\n+c\n"},
        *(
            {"path": f"/w/{n}.py", "kind": {"type": "add"}, "diff": "x\n" * 5000}
            for n in range(150)
        ),
    ]
    kept, cut = _recorded_changes(tmp_path, changes)
    assert not cut
    # A diff that is gone has no lines to count.
    assert kept == [
        change if change["path"] == "/w/a.py" else {"path": change["path"], "kind": change["kind"]}
        for change in changes
    ]


def _deleted(count: int) -> list[dict]:
    """Files a patch deleted, some with a text long enough to be left out."""
    return [
        {"path": f"/w/{n:04}.csv", "kind": {"type": "delete"}, "diff": "r\n" * (1 + n % 2 * 5000)}
        for n in range(count)
    ]


def test_a_patch_of_very_many_files_keeps_their_names_longer_than_their_diffs(tmp_path):
    kept, cut = _recorded_changes(tmp_path, _deleted(700))
    assert [(one["path"], one["kind"]) for one in kept] == [
        (f"/w/{n:04}.csv", {"type": "delete"}) for n in range(700)
    ]
    assert not cut


def test_files_a_patch_has_no_room_for_are_not_left_out_silently(tmp_path):
    kept, cut = _recorded_changes(tmp_path, _deleted(3000))
    assert cut
    named = [one["path"] for one in kept if "path" in one]
    assert len(named) > 700
    assert named == [f"/w/{n:04}.csv" for n in range(len(named))]


def test_a_long_path_is_kept_and_one_that_cannot_be_is_left_out(tmp_path):
    def moved(name: str, to: str) -> dict:
        kind = {"type": "update", "move_path": f"/w/{to}"}
        return {"path": f"/w/{name}", "kind": kind, "diff": "+row\n" * 100}

    long = [moved(f"{n:02}" + "a" * 900, f"{n:02}" + "b" * 900) for n in range(15)]
    kept, _cut = _recorded_changes(tmp_path, [*_deleted(150), *long])
    assert [(one["path"], one["kind"]) for one in kept[150:]] == [
        (change["path"], change["kind"]) for change in long
    ]

    kept, _cut = _recorded_changes(
        tmp_path, [moved("a", "b"), moved("c" * 5000, "d"), moved("e", "f")]
    )
    assert [one.get("path") for one in kept] == ["/w/a", None, "/w/e"]


def test_a_codex_output_and_diff_say_that_they_are_missing(tmp_path):
    _process, turn = _codex_turn(tmp_path)
    call = {"type": "mcpToolCall", "id": "c1", "tool": "shot"}
    done = _item(
        "item/completed",
        **call,
        result={"content": [{"type": "image", "data": _FILE}]},
        status="completed",
    )
    diff = {"method": "turn/diff/updated", "params": {"turnId": "turn-a", "diff": _FILE}}
    events = [
        event
        for record in (done, diff)
        for event in turn.events_for_line(_shortened(_compact(record)))
    ]
    assert [event.event_type for event in events] == ["tool_result", "diff"]
    assert events[0].payload["tool_use_id"] == "c1"
    assert events[0].payload["content"] == events[1].payload["text"] == OMITTED
    assert all(event.payload["truncated"] for event in events)


def test_a_secret_in_a_long_text_leaves_no_piece():
    secret = "sk-" + "q7Zp" * 20
    redactor = SecretRedactor({"KEY": secret})
    for before in range(3900, 4010, 7):
        content = "x" * before + secret + "y" * 200
        line = _shortened(_compact(_claude_result(content, {"stdout": secret})), 1000)
        event = ClaudeCodeRuntime().parse_event(line)
        assert event is not None
        masked = json.dumps(redactor.payload(event.payload))
        assert "q7Zp" not in masked
        assert "[secret:KEY]" in masked


#: Answers each prompt with a call whose record passes the limit, as Claude Code does.
_CLAUDE = """
import json, sys
def say(**record):
    print(json.dumps(record, separators=(",", ":")), flush=True)
def asked(id):
    request = {"subtype": "can_use_tool", "tool_name": "ExitPlanMode", "input": {"plan": "p" * LIMIT}}
    say(type="control_request", request_id=id, request=request)
    return json.loads(sys.stdin.readline())["response"]["response"]
for line in sys.stdin:
    word = json.loads(line)["message"]["content"][0]["text"]
    say(type="system", subtype="init", session_id="s")
    text = "answered " + word
    if word == "read":
        call = {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "/w/a.pdf"}}
        say(type="assistant", message={"id": "m1", "content": [call]}, session_id="s")
        document = {"type": "document", "source": {"data": "A" * (LIMIT // 2)}}
        result = {"tool_use_id": "t1", "type": "tool_result", "content": [document]}
        say(type="user", message={"role": "user", "content": [result]}, parent_tool_use_id=None,
            session_id="s", tool_use_result={"file": {"base64": "A" * (LIMIT // 2)}})
    if word == "garbage":
        print("x" * (LIMIT + 1), flush=True)
    if word == "plan":
        text = asked("q1")["behavior"]
    say(type="assistant", message={"id": "m2", "content": [{"type": "text", "text": text}]},
        session_id="s")
    say(type="result", subtype="success", result=text, session_id="s")
"""


@pytest.fixture
def claude(tmp_path):
    program = _CLAUDE.replace("LIMIT", str(MAX_PROTOCOL_LINE_BYTES))
    backend = ProcessBackend(acknowledged_unsafe=True)

    def spawn(_argv, _env):
        argv = [sys.executable, "-c", program]
        return backend.spawn(SandboxSpec(argv=argv, workdir=str(tmp_path), live_input=True))

    session = get_driver("claude-code").launch_live(
        LaunchContext(
            workdir=str(tmp_path),
            model_base_url=connection_url("claude-code"),
            credential="key",
            state_dir=str(tmp_path),
            spawn_live=spawn,
        )
    )
    yield session
    session.close()


def _turn(session, prompt):
    turn = session.start_turn(TurnInput(prompt=prompt, model="m"))
    events = [event for event in turn.iter_events() if event.event_type != "line"]
    return turn.wait(), events


def test_a_turn_goes_on_after_a_record_past_the_limit(claude):
    result, events = _turn(claude, "read")
    assert (result.status, result.final_output) == ("completed", "answered read")
    assert result.native_turn_settled
    [closed] = [event.payload for event in events if event.event_type == "tool_result"]
    assert (closed["tool_use_id"], closed["content"]) == ("t1", OMITTED)
    # The same process takes the next message.
    assert _turn(claude, "again")[0].final_output == "answered again"


def test_a_long_line_that_is_not_json_does_not_end_the_turn(claude):
    result, events = _turn(claude, "garbage")
    assert (result.status, result.native_turn_settled) == ("completed", True)
    assert OMITTED in [str(event.payload.get("text")).strip() for event in events]


def test_a_request_that_lost_its_input_is_not_approved(claude):
    """An approval sends the input back, so the CLI would go on with the notice in its place."""
    assert _turn(claude, "plan")[0].final_output == "deny"


def test_codex_shortens_its_records_too():
    assert isinstance(CodexRuntime().shorten_line('{"method":"item/started"'), ShortenedRecord)
