"""How many lines a change adds and removes, from what is read of its texts."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.domain.tool_calls import TextEdit

#: With more pairs of lines than this, every line of an edit counts as changed: the chat's own card
#: shows such an edit without comparing its lines (``lineDiff`` in ``toolCallReading.ts``). Both
#: are tested on ``tests/fixtures/edit_line_counts.json``.
MATCHED_LINE_PAIRS: Final = 250_000

_PATCH_FILE: Final = re.compile(r"\*\*\* (Add|Update|Delete) File: (.+)")
_PATCH_MOVE: Final = "*** Move to: "

#: Added and removed lines. None is not known.
Lines = tuple[int | None, int | None]


@dataclass(slots=True, kw_only=True)
class ChangedFile:
    """One file of a patch."""

    #: ``add``, ``update`` or ``delete``.
    change: str
    path: str
    renamed_to: str | None = None
    added: int = 0
    removed: int = 0


def patched_files(outline: str) -> list[ChangedFile]:
    """The files of an ``apply_patch`` body. It does not have the lines of a file it deletes."""
    files: list[ChangedFile] = []
    for line in outline.split("\n"):
        header = _PATCH_FILE.match(line)
        if header is not None:
            files.append(ChangedFile(change=header[1].lower(), path=header[2]))
        elif files and line.startswith(_PATCH_MOVE):
            files[-1].renamed_to = line.removeprefix(_PATCH_MOVE)
        elif files:
            files[-1].added += line.startswith("+")
            files[-1].removed += line.startswith("-")
    return files


def diff_lines(outline: str) -> Lines:
    """The lines of a unified diff of one file, whose hunks can come without headers."""
    lines = outline.split("\n")
    first = next((at for at, line in enumerate(lines) if line.startswith("@@")), None)
    if first is not None:
        # What comes before it can look like changed lines: ``--- a.py``.
        lines = lines[first:]
    return (
        sum(line.startswith("+") for line in lines),
        sum(line.startswith("-") for line in lines),
    )


def text_lines(outline: str) -> int:
    """The lines of a whole text. A newline at its end begins no line."""
    return outline.count("\n") + (not outline.endswith("\n")) if outline else 0


def edited_lines(edits: Sequence[TextEdit]) -> Lines:
    """The lines that replacements change together."""
    if not edits:
        return None, None
    added = 0
    removed: int | None = 0
    for edit in edits:
        if edit.new is None or edit.everywhere:
            return None, None
        if edit.old is None:
            added, removed = added + len(_lines(edit.new)), None
            continue
        old, new = _lines(edit.old), _lines(edit.new)
        kept = _kept(old, new) if len(old) * len(new) <= MATCHED_LINE_PAIRS else 0
        added += len(new) - kept
        if removed is not None:
            removed += len(old) - kept
    return added, removed


def _lines(lines: Sequence[int | None]) -> Sequence[int | None]:
    return lines[:-1] if lines and lines[-1] is None else lines


def _kept(old: Sequence[int | None], new: Sequence[int | None]) -> int:
    """The length of the longest run of lines, in order, that both sides have.

    Crochemore's bit-parallel form: each zero bit of ``row`` is one line matched so far. The bits
    stand for the shorter side, since building them costs its length squared.
    """
    if len(old) > len(new):
        old, new = new, old
    places: dict[int | None, int] = {}
    for index, line in enumerate(old):
        places[line] = places.get(line, 0) | 1 << index
    row = every = (1 << len(old)) - 1
    for line in new:
        matched = row & places.get(line, 0)
        row = ((row + matched) | (row - matched)) & every
    return len(old) - row.bit_count()
