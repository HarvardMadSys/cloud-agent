"""What a call did to files, and the rows and pages made of it."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from tests.support.tool_calls import NOON, OWNER

from cloud_agent.domain.tool_calls import ConversationCalls, FileCall, TextEdit, ToolCall
from cloud_agent.file_activity.files import (
    MAX_FILE_CALLS,
    files_of,
    read_file_activity,
    read_file_operations,
)
from cloud_agent.file_activity.operations import operations_of
from cloud_agent_shared.trajectory.spans import Span


def told(
    tool: str = "read",
    path: Any = "/w/a.py",
    *,
    no: int = 1,
    state: str = "done",
    attempt: str = "finished",
    facts: dict[str, Any] | None = None,
    agent: int | None = None,
    **more: Any,
) -> FileCall:
    """A call that worked on ``path``."""
    span = Span(
        no=no,
        kind="tool",
        name=tool,
        state=state,
        started_at=NOON + timedelta(seconds=no),
        facts=facts or {},
        agent=agent,
        opened=no,
    )
    call = ToolCall(
        job_id="ajob_1", turn_no=1, attempt_id=7, attempt_no=1, attempt_status=attempt, span=span
    )
    fields = {
        "kind": None,
        "lines": None,
        "edits": [],
        "patch": None,
        "changes": None,
        "image": False,
    }
    return FileCall(call=call, tool=tool.lower(), path=path, **fields | more)


def changed(*changes: tuple[Any, Any, str | None], **more: Any) -> FileCall:
    """A Codex change of files, each a path, a kind and a diff."""
    files = [{"path": path, "kind": kind, "diff": diff} for path, kind, diff in changes]
    return told("fileChange", None, changes=files, **more)


ONE_LINE = {"edits": [TextEdit(old=[1], new=[2], everywhere=False)]}


def test_what_a_call_is_for():
    wrong = []
    for call, expected in [
        (told("Read"), [("read", "read")]),
        (told("Read", image=True), [("image", "image")]),
        (told("MultiEdit"), [("edit", "edit")]),
        (told("Glob"), [("search", "search")]),
        # An agent over ACP says the kind. A command's title can be a file tool's name.
        (told("Edit a.py", kind="edit"), [("edit", "edit")]),
        (told("Delete a.py", kind="delete"), [("edit", "delete")]),
        (told("read_file", kind="other"), [("read", "read")]),
        (told("ls", kind="execute"), []),
        (told("think", kind="other"), []),
    ]:
        found = [(one.kind, one.action) for one in operations_of(call)]
        if found != expected:
            wrong.append((call.tool, found, expected))
    assert not wrong


def test_only_an_edit_that_succeeded_changed_lines():
    wrong = []
    for call, status in [
        (told("Edit", **ONE_LINE), "succeeded"),
        (told("Edit", facts={"status": "skipped"}, **ONE_LINE), "skipped"),
        (told("Edit", state="failed", **ONE_LINE), "failed"),
        (told("Edit", state="stopped", **ONE_LINE), "cancelled"),
        (told("Edit", state="open", attempt="running", **ONE_LINE), "pending"),
        (told("Edit", state="open", **ONE_LINE), "not_recorded"),
        (told("Edit", state="open", attempt="superseded", **ONE_LINE), "not_recorded"),
    ]:
        [operation] = operations_of(call)
        lines = (1, 1) if status == "succeeded" else (None, None)
        found = (operation.status, operation.added, operation.removed, operation.superseded)
        if found != (status, *lines, call.call.attempt_status == "superseded"):
            wrong.append((status, found))
    assert not wrong


def test_what_a_write_replaced_is_not_known():
    [operation] = operations_of(told("Write", lines=3))
    assert (operation.kind, operation.added, operation.removed) == ("write", 3, None)


def test_the_texts_of_a_call_over_acp_are_not_read():
    [operation] = operations_of(told("Edit", kind="edit", **ONE_LINE))
    assert (operation.added, operation.removed) == (None, None)


def test_a_call_whose_arguments_were_cut_can_have_changed_more():
    [operation] = operations_of(told("Edit", facts={"input_truncated": True}, **ONE_LINE))
    assert (operation.clipped, operation.added, operation.removed) == (True, None, None)


def test_a_path_is_kept_as_it_was_told():
    """A relative path stays so, since the folder it starts from is not recorded."""
    paths = {
        " /w/./src/../a.py ": "/w/a.py",
        "docs/README.md": "docs/README.md",
        "/W/A.py": "/W/A.py",
        "": None,
        "   ": None,
        None: None,
        "a" * 5000: None,
    }
    assert {path: operations_of(told(path=path))[0].path for path in paths} == paths


def test_a_patch_is_an_operation_for_each_of_its_files():
    patch = (
        "*** Begin Patch\n*** Add File: new.py\n+a\n*** Update File: a.py\n@@\n-a\n+b\n"
        "*** Delete File: old.py\n*** Update File: x.py\n*** Move to: y.py\n+c\n*** End Patch"
    )
    operations = operations_of(told("apply_patch", None, patch=patch))
    assert [
        (one.kind, one.action, one.path, one.renamed_to, one.added, one.removed)
        for one in operations
    ] == [
        ("write", "apply_patch", "new.py", None, 1, 0),
        ("edit", "apply_patch", "a.py", None, 1, 1),
        # A patch does not have the lines of a file that it deletes.
        ("edit", "apply_patch", "old.py", None, 0, None),
        ("edit", "rename", "x.py", "y.py", 1, 0),
    ]
    assert [(one.patch_index, one.patch_files) for one in operations] == [
        (1, 4),
        (2, 4),
        (3, 4),
        (4, 4),
    ]


def test_a_patch_that_cannot_be_read_is_an_edit_of_an_unknown_file():
    [operation] = operations_of(told("apply_patch", None, patch="nonsense", state="failed"))
    assert (operation.path, operation.status, operation.clipped) == (None, "failed", False)


def test_a_codex_change_has_the_whole_text_of_a_new_and_of_a_deleted_file():
    operations = operations_of(
        changed(
            ("/w/new.py", {"type": "add"}, "+a\n-b\n"),
            ("/w/old.py", {"type": "delete"}, "-a\nb"),
            ("/w/a.py", {"type": "update", "move_path": None}, "@@ -1 +1 @@\n-a\n+b\n+c\n"),
            ("/w/x.py", {"type": "update", "move_path": "/w/y.py"}, "@@ -1 +1 @@\n-a\n"),
        )
    )
    assert [
        (one.kind, one.action, one.path, one.renamed_to, one.added, one.removed)
        for one in operations
    ] == [
        ("write", "write", "/w/new.py", None, 2, 0),
        ("edit", "delete", "/w/old.py", None, 0, 2),
        ("edit", "edit", "/w/a.py", None, 2, 1),
        ("edit", "rename", "/w/x.py", "/w/y.py", 0, 1),
    ]


def test_a_codex_change_without_a_diff_has_unknown_lines_and_an_empty_one_none():
    kinds = [{"type": "add"}, {"type": "delete"}, {"type": "update"}]
    without = operations_of(changed(*(("/w/a", kind, None) for kind in kinds)))
    empty = operations_of(changed(*(("/w/a", kind, "") for kind in kinds)))
    assert [(one.added, one.removed) for one in without] == [(None, 0), (0, None), (None, None)]
    assert [(one.added, one.removed) for one in empty] == [(0, 0)] * 3


@pytest.mark.parametrize(
    "call",
    [
        changed(("/w/a", {"type": "add"}, "a"), facts={"output_truncated": True}),
        changed(("/w/a", {"type": "add"}, "a"), (None, {"type": "add"}, "a")),
    ],
)
def test_files_that_were_left_out_of_a_change_are_told_of(call):
    named, rest = operations_of(call)
    assert (named.path, named.patch_files, named.clipped) == ("/w/a", None, True)
    assert (rest.path, rest.status, rest.clipped) == (None, "succeeded", True)


def test_a_codex_change_without_files_is_no_operation():
    assert operations_of(changed()) == []


def test_a_row_counts_what_succeeded_by_its_kind_and_the_rest_by_how_it_ended():
    calls = [
        told("Read", no=1),
        told("Write", no=2, lines=5),
        told("Edit", no=3, **ONE_LINE),
        told("Edit", no=4),
        told("Grep", no=5),
        told("Read", no=6, image=True),
        told("Edit", no=7, state="failed"),
        told("Edit", no=8, state="stopped"),
        told("Edit", no=9, facts={"status": "skipped"}),
        told("Read", no=10, state="open", attempt="running"),
        told("Read", no=11, state="open", agent=2),
    ]
    [row] = files_of(operation for call in calls for operation in operations_of(call))
    assert row.model_dump() == {
        "path": "/w/a.py",
        "name": "a.py",
        "type_label": "PY",
        "file_kind": "code",
        "reads": 1,
        "writes": 3,
        "searches": 1,
        "images": 1,
        "failed": 1,
        "pending": 1,
        "not_recorded": 1,
        "added": 6,
        "removed": 1,
        "added_unknown_ops": 1,
        "removed_unknown_ops": 2,
        "operations": 11,
        "last_at": NOON + timedelta(seconds=11),
    }


def test_the_label_comes_from_the_extension():
    wrong = []
    for path, *expected in [
        ("/w/photo.jpeg", "JPG", "image"),
        ("/w/a.test.mjs", "JS", "code"),
        ("/w/Makefile", "FILE", "other"),
        ("/w/a.unusual", "UNUSUA", "other"),
        ("/", "FILE", "other"),
    ]:
        [row] = files_of(operations_of(told(path=path)))
        if [row.type_label, row.file_kind] != expected:
            wrong.append((path, row.type_label, row.file_kind))
    assert not wrong


class _Calls:
    """The ``ToolCalls`` of one conversation, whose calls are given the oldest first."""

    def __init__(self, *calls: FileCall, older: int = 0) -> None:
        self.read = ConversationCalls(
            turns=2,
            copied_turns=0,
            attempts=3,
            total=len(calls) + older,
            calls=list(reversed(calls)),
        )

    async def file_calls(self, job_id: str, *, user_id: str, limit: int) -> Any:
        assert limit == MAX_FILE_CALLS
        return self.read if (job_id, user_id) == ("ajob_1", OWNER) else None


async def _view(calls: _Calls, **asked: Any) -> Any:
    known = {"sort": "active", "filter": "all", "q": "", "cursor": None, "limit": 100}
    return await read_file_activity(calls, "ajob_1", **{"user_id": OWNER, **known, **asked})


SOME = _Calls(
    told("Read", "/w/b.py", no=1),
    told("Write", "/w/B/a.py", no=2, lines=9),
    told("Read", "/w/B/a.py", no=3),
    told("Edit", "/w/c.py", no=4, **ONE_LINE),
    told("Grep", None, no=5),
    told("fileChange", None, no=6, changes=[], facts={"output_truncated": True}),
    older=1,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sort", "order"),
    [
        ("active", ["/w/B/a.py", "/w/b.py", "/w/c.py"]),
        ("lines", ["/w/B/a.py", "/w/c.py", "/w/b.py"]),
        ("latest", ["/w/c.py", "/w/B/a.py", "/w/b.py"]),
        ("path", ["/w/B/a.py", "/w/b.py", "/w/c.py"]),
        ("name", ["/w/B/a.py", "/w/b.py", "/w/c.py"]),
    ],
)
async def test_the_pages_have_every_file_once(sort, order):
    walked: list[str] = []
    cursor = None
    while True:
        view = await _view(SOME, sort=sort, limit=1, cursor=cursor)
        walked += [row.path for row in view.files]
        cursor = view.next_cursor
        if cursor is None:
            break
    assert walked == order


@pytest.mark.asyncio
async def test_a_search_narrows_the_totals_and_a_filter_does_not():
    view = await _view(SOME, q=" B/A ", filter="searched")
    assert view.files == []
    assert view.filter_counts == {"all": 1, "read": 1, "written": 1, "searched": 0, "images": 0}
    assert (view.totals.files, view.totals.added, view.totals.removed) == (1, 9, 0)
    assert (view.totals.added_unknown_files, view.totals.removed_unknown_files) == (0, 1)
    # Nobody can say whether a search for a file would find these.
    assert (view.totals.unattributed, view.totals.incomplete_changes) == (1, 1)
    assert view.coverage.model_dump() == {"turns": 2, "attempts": 3, "calls": 6, "capped": True}


@pytest.mark.asyncio
async def test_a_cursor_of_another_list_is_refused():
    cursor = (await _view(SOME, limit=1)).next_cursor
    with pytest.raises(ValueError, match="cursor"):
        await _view(SOME, limit=1, cursor=cursor, sort="path")


@pytest.mark.asyncio
async def test_the_operations_of_a_file_go_on_within_one_patch():
    twice = "*** Update File: a.py\n+a\n*** Update File: b.py\n+a\n*** Update File: a.py\n-a\n"
    calls = _Calls(
        told("Read", "a.py", no=1), told("apply_patch", None, no=2, patch=twice), told(no=3)
    )
    walked: list[tuple[str, int | None]] = []
    cursor = None
    while True:
        page = await read_file_operations(
            calls, "ajob_1", user_id=OWNER, path="a.py", cursor=cursor, limit=1
        )
        assert page is not None and page.total == 3
        walked += [(one.span_id, one.patch_index) for one in page.operations]
        cursor = page.next_cursor
        if cursor is None:
            break
    assert walked == [("7:2", 1), ("7:2", 3), ("7:1", None)]


@pytest.mark.asyncio
async def test_the_files_of_somebody_elses_conversation_are_absent():
    asked = {"user_id": "somebody else", "path": "a.py", "cursor": None, "limit": 1}
    assert await _view(SOME, user_id="somebody else") is None
    assert await read_file_operations(SOME, "ajob_1", **asked) is None
