"""Counting the lines a change adds and removes."""

from __future__ import annotations

import time
import tracemalloc

import pytest

from cloud_agent.domain.tool_calls import TextEdit
from cloud_agent.file_activity.line_changes import (
    diff_lines,
    edited_lines,
    patched_files,
    text_lines,
)


def edit(old: list[int | None] | None, new: list[int | None] | None, everywhere=False) -> TextEdit:
    return TextEdit(old=old, new=new, everywhere=everywhere)


def test_the_lines_of_several_edits_add_up():
    assert edited_lines([edit([1], [2]), edit([3, 4], [5]), edit([6, None], [6])]) == (2, 3)


@pytest.mark.parametrize(
    ("edits", "lines"),
    [
        ([], (None, None)),
        ([edit([1], [2]), edit([1], [2], everywhere=True)], (None, None)),
        ([edit([1], [2]), edit([1], None)], (None, None)),
        ([edit([1], [2]), edit(None, [3, 4])], (3, None)),
    ],
)
def test_lines_that_are_not_recorded_are_not_known(edits, lines):
    assert edited_lines(edits) == lines


def test_matching_the_lines_of_many_edits_is_quick():
    many = [edit([no % 90 for no in range(500)], [no % 70 for no in range(500)])] * 1000
    started = time.perf_counter()
    edited_lines(many)
    assert time.perf_counter() - started < 5


def test_matching_a_long_text_with_a_short_one_holds_only_the_short_ones_bits():
    """Bits for each of the long side's lines would take hundreds of megabytes."""
    long, short = list(range(100_000)), [70_000]
    for old, new, lines in ((long, short, (0, 99_999)), (short, long, (99_999, 0))):
        tracemalloc.start()
        try:
            assert edited_lines([edit(old, new)]) == lines
            assert tracemalloc.get_traced_memory()[1] < 50_000_000
        finally:
            tracemalloc.stop()


def test_a_patch_is_read_file_by_file():
    files = patched_files(
        "*** Begin Patch\n*** Add File: src/new one.py\n+one\n+two\n"
        "*** Update File: src/app.py\n@@\n-a\n+b\n+++c\n---d\n"
        "*** Delete File: src/old.py\n"
        "*** Update File: src/x.py\n*** Move to: src/y.py\n@@\n q\n+r\n*** End Patch"
    )
    assert [(f.change, f.path, f.renamed_to, f.added, f.removed) for f in files] == [
        ("add", "src/new one.py", None, 2, 0),
        ("update", "src/app.py", None, 2, 2),
        ("delete", "src/old.py", None, 0, 0),
        ("update", "src/x.py", "src/y.py", 1, 0),
    ]


@pytest.mark.parametrize(
    ("diff", "lines"),
    [
        ("@@ -1 +1,2 @@\n-a\n+b\n+c\n", (2, 1)),
        # The headers of the file are no lines of it, and a line can look like a header.
        ("--- a.py\n+++ a.py\n@@ -1 +1 @@\n--- x\n+++ y\n z\n", (1, 1)),
        ("-a\n+b", (1, 1)),
        ("", (0, 0)),
    ],
)
def test_a_diff_counts_the_lines_of_its_hunks(diff, lines):
    assert diff_lines(diff) == lines


@pytest.mark.parametrize(("text", "lines"), [("", 0), ("\n", 1), ("a", 1), ("a\nb\n", 2)])
def test_a_newline_at_the_end_of_a_text_begins_no_line(text, lines):
    assert text_lines(text) == lines
