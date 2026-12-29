"""File Activity's reducer: what a record proves, and what it does not."""

from __future__ import annotations

import hashlib
import json
import random
import time
import tracemalloc
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import cloud_agent.file_activity.normalize as normalize_module
from cloud_agent.domain.cursors import decode_cursor
from cloud_agent.file_activity.aggregate import (
    build_operations_page,
    build_view,
    group_files,
    sort_rows,
)
from cloud_agent.file_activity.models import (
    FileActivityCoverage,
    FileActivityCursor,
    FileOperation,
    OperationsCursor,
)
from cloud_agent.file_activity.normalize import (
    ACTION_KIND_NAMES,
    ACTION_TOOL_NAMES,
    CodexNotification,
    _diff_deltas,
    changed_lines,
    classify,
    file_labels,
    line_count,
    normalize_path,
    parse_patch,
    tool_operations,
)
from cloud_agent.file_activity.scan import scan_operations
from cloud_agent.storage._sql.file_activity import (
    ACTION_KIND_NAMES as SQL_KIND_NAMES,
    ACTION_TOOL_NAMES as SQL_TOOL_NAMES,
)

NOW = datetime(2026, 10, 31, 9, 0, tzinfo=UTC)


def codex_operations(payload: dict[str, Any], cwd: str | None) -> list[FileOperation]:
    """The operations one raw row alone proves."""
    notification = CodexNotification.read(payload)
    return [] if notification is None else notification.operations(cwd)


def op(
    path: str | None,
    kind: str = "read",
    *,
    status: str = "succeeded",
    added: int | None = None,
    removed: int | None = None,
    call: str = "c",
    event: int = 1,
    at: datetime | None = None,
    attempt: int = 1,
    subagent: bool = False,
) -> FileOperation:
    return FileOperation(
        call_id=call,
        event_id=event,
        result_event_id=event + 1 if status == "succeeded" else None,
        attempt_id=attempt,
        attempt_no=attempt,
        job_id=f"job-{attempt}",
        turn_no=attempt,
        at=at or NOW,
        tool="Read",
        action=kind,
        kind=kind,
        status=status,
        path=path,
        added=added,
        removed=removed,
        subagent=subagent,
    )


def test_classification_reads_exact_recorded_tool_names():
    expected = [
        ("Read", "read", "read"),
        ("mcp__files__read", "read", "read"),
        ("Write", "write", "write"),
        ("Edit", "edit", "edit"),
        ("apply_patch", "edit", "apply_patch"),
        ("Grep", "search", "search"),
        ("view_image", "image", "image"),
    ]
    assert [(tool, *classify(tool)) for tool, _kind, _action in expected] == expected


@pytest.mark.parametrize(
    "tool",
    ["Bash", "read_later", "", None, 7],
)
def test_a_shell_or_unknown_tool_is_never_file_activity(tool):
    assert classify(tool) == (None, "unknown")


@pytest.mark.parametrize(
    ("tool", "tool_kind", "expected"),
    [
        ("Edit app.py", "edit", ("edit", "edit")),
        ("Delete app.py", "delete", ("edit", "delete")),
        # The kind decides: a command's title can be a file tool's name.
        ("ls", "execute", (None, "unknown")),
        ("read_file", "other", ("read", "read")),
        ("read_file", None, ("read", "read")),
    ],
)
def test_an_acp_agents_call_is_read_by_its_kind(tool, tool_kind, expected):
    assert classify(tool, tool_kind) == expected


def test_the_sql_projection_and_the_reducer_agree_on_every_name():
    """The SQL prefilter and the classifier must not drift apart."""
    assert set(SQL_TOOL_NAMES) == set(ACTION_TOOL_NAMES)
    assert set(SQL_KIND_NAMES) == set(ACTION_KIND_NAMES)


def test_a_bash_command_that_mentions_paths_produces_no_operation():
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Bash",
        "input": {"command": "rm -rf src/app.ts && echo /workspace/x"},
    }
    assert tool_operations(payload, "/workspace") == []


def test_line_count_ends_a_file_at_its_newline():
    assert line_count("") == 0
    assert line_count("a") == 1
    assert line_count("a\n") == 1
    assert line_count("a\nb") == 2
    assert line_count("\n") == 1


def test_paths_normalize_lexically_and_keep_their_roots():
    assert normalize_path("./a/../b.py", "/workspace") == ("/workspace/b.py", "cwd_relative")
    assert normalize_path("/abs//a.py", "/workspace") == ("/abs/a.py", "absolute")
    assert normalize_path("a.py", None) == ("a.py", "relative")
    assert normalize_path("a.py", "relative-root") == ("a.py", "relative")
    assert normalize_path("C:\\work\\A.py", "/workspace") == ("C:/work/A.py", "absolute")


def test_two_roots_that_end_the_same_way_stay_apart():
    rows = group_files([op("/one/a.py"), op("/two/a.py"), op("a.py")])
    assert sorted(row.path for row in rows) == ["/one/a.py", "/two/a.py", "a.py"]


def test_case_is_preserved_rather_than_folded():
    rows = group_files([op("/w/A.py"), op("/w/a.py")])
    assert sorted(row.path for row in rows) == ["/w/A.py", "/w/a.py"]


def test_labels_come_from_the_extension_only():
    assert file_labels("/w/a.ts") == ("TS", "code")
    assert file_labels("/w/photo.png") == ("PNG", "image")
    assert file_labels("/w/Makefile") == ("FILE", "other")
    assert file_labels("/w/a.unknownext") == ("UNKNOW", "other")


def test_a_write_over_an_existing_file_has_an_unknown_removed_side():
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Write",
        "input": {"file_path": "a.py"},
        "content_lines": 3,
        "result_id": 2,
        "result_error": False,
    }
    [operation] = tool_operations(payload, "/w")
    assert (operation.added, operation.removed) == (3, None)


def test_a_failed_write_has_no_delta_and_no_success():
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Write",
        "input": {"file_path": "a.py"},
        "content_lines": 3,
        "result_id": 2,
        "result_error": True,
    }
    [operation] = tool_operations(payload, "/w")
    assert operation.status == "failed"
    assert (operation.added, operation.removed) == (None, None)


@pytest.mark.parametrize(
    ("native_status", "status"),
    [("skipped", "skipped"), ("cancelled", "cancelled"), (None, "failed"), ("other", "failed")],
)
def test_an_error_the_adapter_marked_is_not_a_failure(native_status, status):
    """An edit with nothing to change, or a call stopped on purpose, did not fail."""
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Edit",
        "input": {"file_path": "a.py"},
        "edit_added_lines": 1,
        "edit_removed_lines": 1,
        "edit_old": "a",
        "edit_new": "b",
        "result_id": 2,
        "result_error": True,
        "result_status": native_status,
    }
    [operation] = tool_operations(payload, "/w")
    assert operation.status == status
    assert (operation.added, operation.removed) == (None, None)

    [row] = group_files([operation])
    assert (row.writes, row.failed, row.pending, row.not_recorded) == (
        0,
        1 if status == "failed" else 0,
        0,
        0,
    )
    assert row.operations == 1


def test_a_skipped_result_without_an_error_is_a_success():
    """The marker only explains an error; a result with no error succeeded."""
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Edit",
        "input": {"file_path": "a.py"},
        "edit_added_lines": 1,
        "edit_removed_lines": 1,
        "edit_old": "a",
        "edit_new": "b",
        "result_id": 2,
        "result_error": False,
        "result_status": "skipped",
    }
    [operation] = tool_operations(payload, "/w")
    assert operation.status == "succeeded"
    assert (operation.added, operation.removed) == (1, 1)


def test_an_unanswered_call_is_pending_while_running_and_otherwise_unrecorded():
    base = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Write",
        "input": {"file_path": "a.py"},
        "content_lines": 1,
    }
    [pending] = tool_operations({**base, "attempt_running": True}, "/w")
    [missing] = tool_operations({**base, "attempt_running": False}, "/w")
    assert pending.status == "pending"
    assert missing.status == "not_recorded"
    assert pending.added is None and missing.added is None


_EDITS = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures/edit_line_counts.json").read_text("utf-8")
)["cases"]


@pytest.mark.parametrize("case", _EDITS, ids=[case["name"] for case in _EDITS])
def test_an_edit_counts_the_lines_it_changed_as_the_chats_card_does(case):
    assert changed_lines(case["old"], case["new"]) == (case["added"], case["removed"])


@pytest.mark.parametrize(
    ("lines", "counts"),
    # Few long lines could share some, which cannot be told. So many short ones all count.
    [((2, 3), (None, None)), ((60_000, 60_001), (60_000, 60_001))],
)
def test_an_edit_too_long_to_read_is_unknown_unless_all_its_lines_count(lines, counts):
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Edit",
        "input": {"file_path": "a.py"},
        "edit_added_lines": lines[0],
        "edit_removed_lines": lines[1],
        "result_id": 2,
        "result_error": False,
    }
    [operation] = tool_operations(payload, "/w")
    assert (operation.added, operation.removed) == counts


def test_matching_the_lines_of_many_edits_is_quick():
    old = "\n".join(f"line {number % 90}" for number in range(500))
    new = "\n".join(f"line {number % 70}" for number in range(500))
    started = time.perf_counter()
    for _ in range(1000):
        changed_lines(old, new)
    assert time.perf_counter() - started < 5


def test_matching_a_long_text_with_a_short_one_holds_only_the_short_ones_bits():
    """Bits for each of the long side's lines would take hundreds of megabytes."""
    long, short = "\n".join(f"line {number}" for number in range(100_000)), "line 70000"
    for old, new, counts in ((long, short, (0, 99_999)), (short, long, (99_999, 0))):
        tracemalloc.start()
        try:
            assert changed_lines(old, new) == counts
            assert tracemalloc.get_traced_memory()[1] < 50_000_000
        finally:
            tracemalloc.stop()


def test_replace_all_leaves_the_delta_unknown():
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Edit",
        "input": {"file_path": "a.py", "replace_all": True},
        "edit_added_lines": 1,
        "edit_removed_lines": 1,
        "edit_old": "a",
        "edit_new": "b",
        "result_id": 2,
        "result_error": False,
    }
    [operation] = tool_operations(payload, "/w")
    assert (operation.added, operation.removed) == (None, None)


def test_multiedit_sums_its_pairs_and_refuses_a_clipped_one():
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "MultiEdit",
        "input": {"file_path": "a.py"},
        # The projection puts the pairs at the payload's top level, each with
        # the whole side's length, and clips only its own copy.
        "edits": [
            {"old_string": "a", "new_string": "b", "replace_all": False, "new_chars": 1},
            {"old_string": "c\nd", "new_string": "e", "replace_all": False, "new_chars": 1},
        ],
        "result_id": 2,
        "result_error": False,
    }
    [operation] = tool_operations(payload, "/w")
    # "c\nd" is two lines removed, plus "a": three.
    assert (operation.added, operation.removed) == (2, 3)

    clipped = {
        **payload,
        "edits": [
            {"old_string": "a", "new_string": "b", "replace_all": False, "new_chars": 99},
        ],
    }
    [unknown] = tool_operations(clipped, "/w")
    assert (unknown.added, unknown.removed) == (None, None)


def test_a_replace_all_pair_leaves_a_multiedit_unknown():
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "MultiEdit",
        "input": {"file_path": "a.py"},
        "edits": [
            {
                "old_string": "a",
                "new_string": "b",
                "replace_all": True,
                "new_chars": 1,
                "old_chars": 1,
            },
        ],
        "result_id": 2,
        "result_error": False,
    }
    [operation] = tool_operations(payload, "/w")
    assert (operation.added, operation.removed) == (None, None)


def test_a_multi_file_patch_is_one_operation_per_file():
    patch = (
        "*** Begin Patch\n"
        "*** Add File: new.py\n"
        "+x\n"
        "*** Update File: old.py\n"
        "*** Move to: moved.py\n"
        "@@\n"
        "-a\n"
        "+b\n"
        "*** End Patch\n"
    )
    sections = parse_patch(patch)
    assert [(s.change, s.path, s.added, s.removed, s.rename_to) for s in sections] == [
        ("add", "new.py", 1, 0, None),
        ("update", "old.py", 1, 1, "moved.py"),
    ]
    payload = {
        "id": 5,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "apply_patch",
        "patch": patch,
        "patch_source_chars": len(patch),
        "result_id": 6,
        "result_error": False,
    }
    built = tool_operations(payload, "/w")
    assert [(o.path, o.patch_index, o.patch_files, o.action) for o in built] == [
        ("/w/new.py", 1, 2, "apply_patch"),
        ("/w/old.py", 2, 2, "rename"),
    ]


def test_names_with_many_blanks_are_read_in_linear_time():
    """A pattern that tried the blanks again from each of them took seconds."""
    old, new = f"old{' ' * 30_000}.py", f"new{' ' * 30_000}.py"
    started = time.thread_time()
    [section] = parse_patch(f"*** Update File:  {old} \n*** Move to:  {new} \n")
    assert time.thread_time() - started < 0.5
    assert (section.path, section.rename_to) == (old, new)


def test_a_deleted_file_in_a_patch_has_an_unknown_removed_side():
    patch = "*** Begin Patch\n*** Delete File: old.py\n-a\n-b\n*** End Patch\n"
    sections = parse_patch(patch)
    assert sections[0].removed is None


def test_a_clipped_patch_is_an_edit_without_a_path_or_delta():
    payload = {
        "id": 5,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "apply_patch",
        "patch": "*** Begin Patch\n*** Add File: a.py\n+",
        "patch_source_chars": 999_999,
        "result_id": 6,
        "result_error": False,
    }
    [operation] = tool_operations(payload, "/w")
    assert operation.clipped is True
    assert operation.path is None
    assert (operation.added, operation.removed) == (None, None)


def test_a_search_with_a_pattern_and_directory_attaches_to_no_file():
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Grep",
        "input": {"pattern": "TODO", "path": "src", "glob": "*.ts"},
        "result_id": 2,
        "result_error": False,
    }
    [operation] = tool_operations(payload, "/w")
    assert operation.kind == "search"
    assert operation.path is None


def test_a_search_names_one_file_only_through_an_explicit_file_field():
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Grep",
        "input": {"pattern": "TODO", "file_path": "src/a.ts"},
        "result_id": 2,
        "result_error": False,
    }
    [operation] = tool_operations(payload, "/w")
    assert operation.path == "/w/src/a.ts"


def test_an_image_extension_alone_is_not_image_activity():
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Read",
        "input": {"file_path": "logo.png"},
        "result_id": 2,
        "result_error": False,
        "result_skeleton": '# a document that mentions {"type": "image"}',
    }
    [operation] = tool_operations(payload, "/w")
    assert operation.kind == "read"
    assert file_labels(operation.path or "") == ("PNG", "image")


def test_a_missing_path_is_an_operation_that_attaches_to_nothing():
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Read",
        "input": {},
        "result_id": 2,
        "result_error": False,
    }
    [operation] = tool_operations(payload, "/w")
    assert operation.path is None
    assert operation.path_basis == "unknown"


def test_codex_file_change_reads_only_its_own_notification():
    item = {
        "method": "item/completed",
        "params": {
            "item": {
                "type": "fileChange",
                "status": "completed",
                "changes": [
                    {"path": "a.py", "kind": {"type": "add"}, "diff": "x\ny\n"},
                    {"path": "b.py", "kind": {"type": "delete"}},
                    {"path": "c.py", "kind": {"type": "update"}, "diff": "@@\n-a\n+b\n"},
                ],
            }
        },
    }
    payload = {
        "id": 3,
        "attempt_id": 1,
        "job_id": "j",
        "file_change_method": "item/completed",
        "file_change": json.dumps(item),
    }
    built = codex_operations(payload, "/w")
    by_path = {o.path: o for o in built}
    assert (by_path["/w/a.py"].added, by_path["/w/a.py"].removed) == (2, 0)
    # No diff was recorded for the delete: its removed side is unknown.
    assert by_path["/w/b.py"].removed is None
    assert (by_path["/w/c.py"].added, by_path["/w/c.py"].removed) == (1, 1)
    assert by_path["/w/a.py"].kind == "write"
    assert by_path["/w/c.py"].kind == "edit"


def test_a_codex_change_that_moves_a_file_names_both_paths():
    item = {
        "id": "fc1",
        "type": "fileChange",
        "status": "completed",
        "changes": [
            {
                "path": "/w/a.py",
                "kind": {"type": "update", "move_path": "/w/b.py"},
                "diff": "@@ -1 +1 @@\n-x\n+y\n\n\nMoved to: /w/b.py",
            }
        ],
    }
    [moved] = scan_operations([_announced(1, "item/completed", item, projected=True)])
    assert (moved.action, moved.path, moved.renamed_to) == ("rename", "/w/a.py", "/w/b.py")
    assert (moved.added, moved.removed) == (1, 1)


def test_codex_shell_command_text_is_not_scanned_for_paths():
    payload = {
        "id": 3,
        "attempt_id": 1,
        "job_id": "j",
        "file_change_method": "item/completed",
        "file_change": '{"method":"item/completed","params":{"item":'
        '{"type":"commandExecution","command":"rm a.py"}}}',
    }
    assert codex_operations(payload, "/w") == []


def test_the_same_call_recorded_twice_counts_once():
    row = {
        "event_type": "tool_use",
        "attempt_id": 1,
        "result_id": 2,
        "result_error": False,
        "payload": {
            "id": 1,
            "attempt_id": 1,
            "job_id": "j",
            "tool": "Read",
            "tool_id": "call-1",
            "input": {"file_path": "a.py"},
        },
    }
    operations = scan_operations([row, row])
    assert len(operations) == 1


def test_two_calls_with_their_own_ids_are_two_reads():
    def row(event: int, call: str) -> dict:
        return {
            "event_type": "tool_use",
            "attempt_id": 1,
            "result_id": event + 10,
            "result_error": False,
            "payload": {
                "id": event,
                "attempt_id": 1,
                "job_id": "j",
                "tool": "Read",
                "tool_id": call,
                "input": {"file_path": "a.py"},
            },
        }

    operations = scan_operations([row(1, "a"), row(2, "b")])
    assert len(operations) == 2
    assert group_files(operations)[0].reads == 2


def test_relative_paths_resolve_against_their_own_attempts_cwd():
    lifecycle = {
        "event_type": "lifecycle",
        "attempt_id": 1,
        "payload": {"id": 1, "attempt_id": 1, "job_id": "j", "cwd": "/one"},
    }
    use = {
        "event_type": "tool_use",
        "attempt_id": 1,
        "result_id": 3,
        "result_error": False,
        "payload": {
            "id": 2,
            "attempt_id": 1,
            "job_id": "j",
            "tool": "Read",
            "tool_id": "c1",
            "input": {"file_path": "a.py"},
        },
    }
    operations = scan_operations([lifecycle, use])
    assert operations[0].path == "/one/a.py"
    assert operations[0].path_basis == "cwd_relative"


def test_filter_counts_and_totals_describe_the_search_not_the_page():
    rows = group_files(
        [
            op("/w/a.py", "read", call="a"),
            op("/w/a.py", "write", added=5, call="b", event=3),
            op("/w/b.py", "search", call="c", event=5),
        ]
    )
    view = build_view(
        operations=[
            op("/w/a.py", "read", call="a"),
            op("/w/a.py", "write", added=5, call="b", event=3),
            op("/w/b.py", "search", call="c", event=5),
        ],
        coverage=FileActivityCoverage(turns=2, attempts=3, events_scanned=6, events_capped=False),
        sort="active",
        filter_key="all",
        q="",
        cursor=None,
        limit=1,
        scope="s",
    )
    assert view.totals.files == 2
    assert view.filter_counts == {"all": 2, "read": 1, "written": 1, "searched": 1, "images": 0}
    assert len(view.files) == 1 and view.next_cursor is not None
    assert rows  # grouping is the same input the view used


def test_unknown_deltas_are_counted_apart_from_zero():
    rows = group_files(
        [
            op("/w/a.py", "write", added=4, removed=None, call="a"),
            op("/w/a.py", "write", added=None, removed=None, call="b", event=3),
        ]
    )
    row = rows[0]
    assert row.added == 4
    assert row.added_unknown_ops == 1
    assert row.removed_unknown_ops == 2


def test_a_retry_attempt_keeps_both_real_operations():
    rows = group_files(
        [op("/w/a.py", "read", call="a", attempt=1), op("/w/a.py", "read", call="b", attempt=2)]
    )
    assert rows[0].reads == 2


def test_every_sort_is_total_and_deterministic():
    rows = group_files(
        [
            op("/w/b.py", "read", call="1", event=1),
            op("/w/a.py", "read", call="2", event=2),
            op("/w/c.py", "read", call="3", event=3),
        ]
    )
    for sort in ("active", "lines", "latest", "path", "name"):
        first = [row.path for row in sort_rows(rows, sort)]
        second = [row.path for row in sort_rows(list(reversed(rows)), sort)]
        assert first == second


def test_paging_never_repeats_or_skips_a_file():
    operations = [
        op(f"/w/f{index:02d}.py", "read", call=str(index), event=index) for index in range(7)
    ]
    seen: list[str] = []
    cursor = None
    for _ in range(10):
        view = build_view(
            operations=operations,
            coverage=FileActivityCoverage(
                turns=2, attempts=3, events_scanned=7, events_capped=False
            ),
            sort="path",
            filter_key="all",
            q="",
            cursor=cursor,
            limit=3,
            scope="s",
        )
        seen.extend(row.path for row in view.files)
        if view.next_cursor is None:
            break
        cursor = decode_cursor(view.next_cursor, FileActivityCursor, "s")
    assert seen == [f"/w/f{index:02d}.py" for index in range(7)]


def test_operations_page_keeps_retries_and_reads_apart():
    operations = [
        op("/w/a.py", "read", call="a", event=1, at=NOW),
        op("/w/a.py", "read", call="b", event=3, at=NOW + timedelta(seconds=5)),
        op("/w/b.py", "read", call="c", event=5, at=NOW),
    ]
    page = build_operations_page(
        path="/w/a.py", operations=operations, cursor=None, limit=10, scope="s"
    )
    assert page.total == 2
    assert [operation.call_id for operation in page.operations] == ["b", "a"]


def test_operations_page_continues_without_repeating():
    operations = [
        op("/w/a.py", "read", call=str(index), event=index, at=NOW + timedelta(seconds=index))
        for index in range(5)
    ]
    first = build_operations_page(
        path="/w/a.py", operations=operations, cursor=None, limit=2, scope="s"
    )
    cursor = decode_cursor(first.next_cursor, OperationsCursor, "s")
    rest = build_operations_page(
        path="/w/a.py", operations=operations, cursor=cursor, limit=10, scope="s"
    )
    ids = [operation.event_id for operation in first.operations + rest.operations]
    assert ids == [4, 3, 2, 1, 0]


def test_operations_page_continues_within_one_patch():
    """A patch may change one file in several sections, which share their event and time."""
    section = op("/w/a.py", "edit", event=2)
    operations = [
        op("/w/a.py", "read", event=1),
        *(section.model_copy(update={"patch_index": index}) for index in (1, 2, 3)),
    ]
    seen: list[tuple[int, int | None]] = []
    cursor = None
    for _ in operations:
        page = build_operations_page(
            path="/w/a.py", operations=operations, cursor=cursor, limit=1, scope="s"
        )
        seen += [(operation.event_id, operation.patch_index) for operation in page.operations]
        cursor = decode_cursor(page.next_cursor, OperationsCursor, "s")
    assert seen == [(2, 1), (2, 2), (2, 3), (1, None)]
    assert cursor is None

    without_a_section = OperationsCursor(scope="s", at=NOW, event_id=2)
    rest = build_operations_page(
        path="/w/a.py", operations=operations, cursor=without_a_section, limit=10, scope="s"
    )
    assert [operation.event_id for operation in rest.operations] == [1]


def test_coverage_reports_its_events_and_cap():
    view = build_view(
        operations=[op("/w/a.py")],
        coverage=FileActivityCoverage(turns=2, attempts=3, events_scanned=4, events_capped=True),
        sort="active",
        filter_key="all",
        q="",
        cursor=None,
        limit=10,
        scope="s",
    )
    assert (view.coverage.turns, view.coverage.attempts) == (2, 3)
    assert view.coverage.events_scanned == 4
    assert view.coverage.events_capped is True


# ── Review regressions ──────────────────────────────────────────────────────


def _codex_row(event_id: int, seq: int, method: str, item: dict) -> dict:
    notification = {"method": method, "params": {"item": item}}
    return {
        "event_type": "raw",
        "attempt_id": 1,
        "payload": {
            "id": event_id,
            "attempt_id": 1,
            "seq": seq,
            "job_id": "j",
            "file_change_method": method,
            "file_change": json.dumps(notification),
        },
    }


def test_one_codex_item_announced_three_times_is_one_operation():
    """item/started, item/updated and item/completed are three rows, one item."""
    item_started = {
        "id": "fc-1",
        "type": "fileChange",
        "status": "inProgress",
        "changes": [{"path": "a.py", "kind": {"type": "update"}}],
    }
    item_updated = {
        **item_started,
        "changes": [{"path": "a.py", "kind": {"type": "update"}, "diff": "@@\n-a\n+b\n+c\n"}],
    }
    item_completed = {**item_updated, "status": "completed"}
    rows = [
        _codex_row(1, 1, "item/started", item_started),
        _codex_row(2, 2, "item/updated", item_updated),
        _codex_row(3, 3, "item/completed", item_completed),
    ]
    operations = scan_operations(rows)
    assert len(operations) == 1
    operation = operations[0]
    # The completed notification is the one that counts, with its own churn.
    assert operation.status == "succeeded"
    assert (operation.added, operation.removed) == (2, 1)


def test_a_duplicated_completed_codex_item_counts_once():
    item = {
        "id": "fc-2",
        "type": "fileChange",
        "status": "completed",
        "changes": [{"path": "b.py", "kind": {"type": "add"}, "diff": "x\ny\n"}],
    }
    rows = [_codex_row(1, 1, "item/completed", item), _codex_row(2, 2, "item/completed", item)]
    operations = scan_operations(rows)
    assert len(operations) == 1
    assert operations[0].added == 2


def test_two_codex_items_with_their_own_ids_stay_two_operations():
    first = {
        "id": "fc-a",
        "type": "fileChange",
        "status": "completed",
        "changes": [{"path": "a.py", "kind": {"type": "update"}, "diff": "+1\n"}],
    }
    second = {**first, "id": "fc-b", "changes": [{"path": "b.py", "kind": {"type": "update"}}]}
    rows = [
        _codex_row(1, 1, "item/completed", first),
        _codex_row(2, 2, "item/completed", second),
    ]
    operations = scan_operations(rows)
    # No attempt recorded a cwd, so the relative paths stay relative.
    assert sorted(op.path for op in operations if op.path) == ["a.py", "b.py"]


def test_a_clipped_codex_notification_is_reported_not_dropped():
    row = {
        "event_type": "raw",
        "attempt_id": 1,
        "payload": {
            "id": 9,
            "attempt_id": 1,
            "seq": 9,
            "job_id": "j",
            "tool_id": "fc-clipped",
            "file_change_method": "item/completed",
            "file_change": '{"method":"item/completed","params":{"item":{"id":"fc-cli',
            "file_change_clipped": True,
        },
    }
    operations = scan_operations([row])
    assert len(operations) == 1
    # The item is known, its files are not: no path is invented, and the
    # projection's clip is carried so the UI can say so.
    assert operations[0].path is None
    assert operations[0].status == "succeeded"


def test_codex_change_without_a_diff_keeps_both_sides_unknown():
    item = {
        "id": "fc-3",
        "type": "fileChange",
        "status": "completed",
        "changes": [{"path": "c.py", "kind": {"type": "update"}}],
    }
    [operation] = codex_operations(_codex_row(1, 1, "item/completed", item)["payload"], "/w")
    assert (operation.added, operation.removed) == (None, None)


def test_codex_change_with_an_explicitly_empty_diff_is_zero():
    item = {
        "id": "fc-4",
        "type": "fileChange",
        "status": "completed",
        "changes": [{"path": "d.py", "kind": {"type": "update"}, "diff": ""}],
    }
    [operation] = codex_operations(_codex_row(1, 1, "item/completed", item)["payload"], "/w")
    assert (operation.added, operation.removed) == (0, 0)


def test_a_read_of_json_mentioning_an_image_is_not_an_image_operation():
    payload = {
        "id": 1,
        "attempt_id": 1,
        "job_id": "j",
        "tool": "Read",
        "input": {"file_path": "schema.json"},
        "result_id": 2,
        "result_error": False,
        "result_skeleton": '{"description": "a block of type image", "type": "text"}',
    }
    [operation] = tool_operations(payload, "/w")
    assert operation.kind == "read"


def test_an_apply_patch_keeps_lines_that_start_with_plus_or_minus():
    patch = (
        "*** Begin Patch\n"
        "*** Update File: a.py\n"
        "@@\n"
        "++++ four pluses\n"
        "----- five minuses\n"
        "+ordinary\n"
        "-ordinary\n"
        "*** End Patch\n"
    )
    sections = parse_patch(patch)
    assert len(sections) == 1
    # The ++++/----- lines are content, not file headers: all counted.
    assert (sections[0].added, sections[0].removed) == (2, 2)


def test_a_unified_diff_with_file_headers_counts_only_hunk_content():
    diff = (
        "diff --git a/a.py b/a.py\n"
        "index 111..222 100644\n"
        "--- a/a.py\n"
        "+++ b/a.py\n"
        "@@ -1,2 +1,3 @@\n"
        "--- content beginning with two dashes\n"
        "+++ content beginning with two pluses\n"
        " context\n"
    )
    assert _diff_deltas(diff) == (1, 1)


# ── One decode per Codex body ───────────────────────────────────────────────


class _CountingJson:
    """The reducer's ``json``, counting each text it decodes."""

    JSONDecodeError = json.JSONDecodeError

    def __init__(self) -> None:
        self.decoded: Counter[str] = Counter()

    def loads(self, text: str) -> Any:
        self.decoded[text] += 1
        return json.loads(text)


def _announced(event_id: int, method: str, item: dict, *, projected: bool) -> dict:
    """One notification row; ``projected`` adds the item fields the query reads."""
    row = _codex_row(event_id, event_id, method, item)
    if projected:
        row["payload"].update(
            file_change_item_id=item["id"],
            file_change_item_status=item["status"],
            file_change_item_type=item["type"],
        )
    return row


@pytest.mark.parametrize("projected", [True, False], ids=["projected", "body-only"])
def test_a_read_decodes_each_codex_body_at_most_once(monkeypatch, projected):
    """An item's rows are told apart by the projection's own item fields."""
    counting = _CountingJson()
    monkeypatch.setattr(normalize_module, "json", counting)
    rows: list[dict] = []
    newest: list[str] = []
    for n in range(3):
        for offset, method in enumerate(("item/started", "item/updated", "item/completed")):
            item = {
                "id": f"fc-{n}",
                "type": "fileChange",
                "status": "completed" if method == "item/completed" else "inProgress",
                "changes": [
                    {"path": f"f{n}.py", "kind": {"type": "update"}, "diff": "+x\n" * (offset + 1)}
                ],
            }
            rows.append(_announced(3 * n + offset + 1, method, item, projected=projected))
        newest.append(rows[-1]["payload"]["file_change"])
    operations = scan_operations(rows)
    assert [(op.status, op.added) for op in operations] == [("succeeded", 3)] * 3
    assert max(counting.decoded.values()) == 1
    if projected:
        assert sorted(counting.decoded) == sorted(newest)
    else:
        assert len(counting.decoded) == len(rows)


_PATHS: tuple[Any, ...] = (
    "a.py",
    "src/b.ts",
    "./src/b.ts",
    "/abs/c.md",
    "../up.txt",
    "img/shot.png",
    "",
    None,
    7,
)
_TOOLS = ("Read", "Write", "Edit", "MultiEdit", "apply_patch", "Grep", "LS", "view_image", "Bash")
_CODEX_KINDS = ("add", "create", "delete", "remove", "rename", "update", "edit", "mystery", None)
_DIFFS = (None, "", "@@\n-a\n+b\n+c\n", "+x\n+y\n", "--- a/f\n+++ b/f\n@@\n-q\n")


def _patch_text(rng: random.Random) -> str:
    lines = ["*** Begin Patch"]
    for _ in range(rng.randint(0, 3)):
        change = rng.choice(["Add", "Update", "Delete"])
        lines.append(f"*** {change} File: {rng.choice(['a.py', 'src/b.ts', '/abs/c.md'])}")
        if change == "Update" and rng.random() < 0.4:
            lines.append(f"*** Move to: {rng.choice(['moved/a.py', 'src/c.ts'])}")
        if change != "Delete":
            lines.append("@@")
            lines += [rng.choice(["+x", "-y", " z", "++++ q"]) for _ in range(rng.randint(0, 4))]
    lines.append("*** End Patch")
    return "\n".join(lines) + "\n"


def _tool_rows(rng: random.Random, event_id: int, attempt: int) -> list[dict]:
    """One Claude-style tool call as the projection reads it, sometimes re-sent."""
    tool = rng.choice(_TOOLS)
    path = rng.choice(_PATHS)
    payload: dict[str, Any] = {
        "id": event_id,
        "attempt_id": attempt,
        "attempt_no": attempt,
        "job_id": f"job-{attempt}",
        "turn_no": attempt,
        "seq": event_id,
        "tool": tool,
        "attempt_running": rng.random() < 0.2,
        "subagent": rng.random() < 0.1,
        "superseded": attempt == 1 and rng.random() < 0.3,
    }
    call_id = rng.choice([f"call-{event_id}", f"call-{rng.randrange(4)}", None])
    if call_id is not None:
        payload["tool_id"] = call_id
    if tool in ("Read", "view_image", "LS"):
        payload["input"] = {"file_path" if tool == "Read" else "path": path}
    elif tool == "Write":
        payload["input"] = {"file_path": path}
        payload["content_lines"] = rng.choice([None, 0, 3, 12])
    elif tool == "Edit":
        payload["input"] = {"file_path": path, "replace_all": rng.random() < 0.2}
        payload["edit_added_lines"] = rng.choice([None, 0, 2])
        payload["edit_removed_lines"] = rng.choice([None, 1])
        payload["edit_old"] = "a\n"
        payload["edit_new"] = "b\nc\n" if payload["edit_added_lines"] else ""
    elif tool == "MultiEdit":
        payload["input"] = {"file_path": path}
        payload["edits"] = [
            {
                "old_string": "a\n",
                "new_string": "b\nc\n",
                "replace_all": rng.random() < 0.1,
                "old_chars": 2,
                "new_chars": rng.choice([4, 9]),
            }
            for _ in range(rng.randint(1, 3))
        ]
    elif tool == "apply_patch":
        payload["patch"] = _patch_text(rng)
        payload["patch_source_chars"] = len(payload["patch"]) + rng.choice([0, 0, 0, 5])
    elif tool == "Grep":
        payload["input"] = {"pattern": "TODO", "path": rng.choice(["src", None])}
    else:
        payload["input"] = {"command": "rm a.py"}
    row: dict[str, Any] = {
        "event_type": "tool_use",
        "attempt_id": attempt,
        "created_at": NOW + timedelta(seconds=event_id),
        "payload": payload,
    }
    if rng.random() < 0.7:
        row["result_id"] = event_id + 100_000
        row["result_error"] = rng.random() < 0.2
        row["result_content"] = rng.choice(["ok", "a.py:1:TODO"])
        row["result_skeleton"] = rng.choice(
            ['{"type":"image","source":{"media_type":"image/png","data":""}}', '"ok"', None]
        )
    return [row, row] if rng.random() < 0.15 else [row]


def _codex_item_rows(rng: random.Random, first_event: int, attempt: int) -> list[dict]:
    """One Codex item's notifications, in the shapes a reader can meet."""
    item_id = rng.choice([*(f"fc-{n}" for n in range(6)), None, "", "x" * 600])
    changes: list[Any] = []
    for _ in range(rng.randint(0, 3)):
        if rng.random() < 0.08:
            changes.append("not a change")
            continue
        change: dict[str, Any] = {"path": rng.choice(_PATHS)}
        kind = rng.choice(_CODEX_KINDS)
        if kind is not None:
            change["kind"] = {"type": kind} if rng.random() < 0.7 else kind
        diff = rng.choice(_DIFFS)
        if diff is not None:
            change["diff"] = diff
        changes.append(change)
    native_type = "fileChange" if rng.random() < 0.95 else "commandExecution"
    methods = ["item/started"]
    if rng.random() < 0.4:
        methods.append("item/updated")
    if rng.random() < 0.85:
        methods.append(rng.choice(["item/completed", "item/completed", "turn/diff"]))
    if rng.random() < 0.15:
        methods.append(methods[-1])
    final = rng.choice(["completed", "completed", "failed", "declined"])
    projected = rng.random() < 0.6
    rows: list[dict] = []
    for offset, method in enumerate(methods):
        event_id = first_event + offset
        item: dict[str, Any] = {
            "type": native_type,
            "status": final if method == "item/completed" else "inProgress",
            # Earlier notifications may not carry every diff yet.
            "changes": changes if method == "item/completed" else changes[: rng.randint(0, 3)],
        }
        if item_id is not None:
            item["id"] = item_id
        text = json.dumps({"method": method, "params": {"item": item}})
        payload: dict[str, Any] = {
            "id": event_id,
            "attempt_id": attempt,
            "attempt_no": attempt,
            "job_id": f"job-{attempt}",
            "turn_no": attempt,
            "seq": event_id,
            "file_change_method": method,
            "file_change": text,
            "subagent": rng.random() < 0.1,
        }
        shape = rng.random()
        if shape < 0.08:
            payload["file_change"] = text[: rng.randint(1, len(text) - 1)]
            payload["file_change_clipped"] = True
        elif shape < 0.11:
            payload["file_change"] = rng.choice(["not json", "[1, 2]", '{"method": "x"}'])
        if projected:
            payload["file_change_item_id"] = item_id
            payload["file_change_item_status"] = item["status"]
            payload["file_change_item_type"] = native_type
        if rng.random() < 0.2:
            payload["tool_id"] = f"call-{rng.randrange(3)}"
        rows.append(
            {
                "event_type": "raw",
                "attempt_id": attempt,
                "created_at": NOW + timedelta(seconds=event_id),
                "payload": payload,
            }
        )
    if len(rows) > 1 and rng.random() < 0.2:
        # The ledger's order, not the arrival order, says which is newest.
        last, before = rows[-1]["payload"], rows[-2]["payload"]
        last["seq"], before["seq"] = before["seq"], last["seq"]
    return rows


def _reducer_corpus(seed: int) -> list[dict]:
    """A fixed-seed conversation of Claude-style calls and Codex notifications."""
    rng = random.Random(seed)
    rows: list[dict] = []
    event = 1
    for attempt in (1, 2, 3):
        if attempt != 3:
            # Attempt 3 recorded no cwd, so its relative paths stay relative.
            rows.append(
                {
                    "event_type": "lifecycle",
                    "attempt_id": attempt,
                    "payload": {"id": event, "attempt_id": attempt, "cwd": f"/w{attempt}"},
                }
            )
            event += 1
        for _ in range(40):
            built = (
                _tool_rows(rng, event, attempt)
                if rng.random() < 0.4
                else _codex_item_rows(rng, event, attempt)
            )
            rows.extend(built)
            event += len(built)
    return rows


def _reduced(seed: int) -> dict[str, Any]:
    """Everything the reducer derives from one corpus, as plain JSON."""
    rows = _reducer_corpus(seed)
    operations = scan_operations(rows)
    cwds = {1: "/w1", 2: "/w2"}
    one_row_at_a_time = [
        [
            operation.model_dump(mode="json")
            for operation in codex_operations(
                {**row["payload"], "created_at": row.get("created_at")},
                cwds.get(row["attempt_id"]),
            )
        ]
        for row in rows
        if row["event_type"] == "raw"
    ]
    return {
        "operations": [operation.model_dump(mode="json") for operation in operations],
        "codex_operations": one_row_at_a_time,
    }


def _reduction_digest(reduced: dict[str, Any]) -> str:
    """The SHA-256 of one corpus's reduction, the value a recorded digest pins."""
    return hashlib.sha256(json.dumps(reduced, sort_keys=True).encode()).hexdigest()


#: SHA-256 of each corpus's reduction.
_RECORDED_REDUCTIONS: dict[int, str] = {
    0: "ca34ba3be58524c056d90e8152c7f84bcca694a5b9ecc43d3a0e49125b34bf5b",
    1: "7f3dae549f25ac90e824952e757cec25cadbcb74b31f5d368edc0680f0bc4407",
    2: "1ecf6e7206380ab99af5ed584f90bdc4a12b8ae968f2f73655c515537f7a94f4",
    3: "ee921863b2bca01d190ba7fd2dd74cb8fb367ee4f54b6829213c031d84d72472",
}


def test_the_recorded_corpora_reduce_to_the_same_operations():
    """Pins the reducer's output, not that it is right."""
    reductions = {seed: _reduced(seed) for seed in sorted(_RECORDED_REDUCTIONS)}
    digests = {seed: _reduction_digest(reduced) for seed, reduced in reductions.items()}
    assert digests == _RECORDED_REDUCTIONS
    # The recorded corpora cover what the reducer branches on.
    operations = [op for reduced in reductions.values() for op in reduced["operations"]]
    codex = [op for op in operations if op["tool"] == "fileChange"]
    patched = [op for op in operations if op["tool"] == "apply_patch"]
    assert {op["action"] for op in codex} >= {"write", "edit", "delete", "rename"}
    assert {op["status"] for op in codex} == {"succeeded", "failed", "pending"}
    assert any(op["clipped"] for op in codex)
    assert any(op["path"] is None for op in codex)
    assert {op["kind"] for op in patched} >= {"write", "edit"}
    assert any(op["renamed_to"] for op in patched)
    assert {op["kind"] for op in operations} >= {"read", "write", "edit", "search", "image"}


def print_reduction_digests() -> None:
    """Print :data:`_RECORDED_REDUCTIONS` as the current reducer records it."""
    print("_RECORDED_REDUCTIONS: dict[int, str] = {")
    for seed in sorted(_RECORDED_REDUCTIONS):
        print(f'    {seed}: "{_reduction_digest(_reduced(seed))}",')
    print("}")
