"""A CLI's JSON record past the line limit, read without its large values.

A record of a tool call can hold a whole file twice: as the model is sent it, and again for
whoever reads the stream. The CLI has done its work by then, so the turn needs only what the
record says besides: which call it is about, and how that ended.
"""

from __future__ import annotations

import json
import re
from typing import Any

#: Stands for each value that was left out.
OMITTED = "[Content omitted: too large to show.]"
#: The key that marks a record this module shortened.
SHORTENED = "shortened_by_host"
#: The key that marks one whose lists also lost elements. File Activity reads it.
LISTS_CUT = "lists_cut_by_host"

#: Longer strings are left out: fewer are kept once the record has grown, but for the names of
#: files, which are no longer than Linux allows a path to be.
_LONGEST_STRING = 4096
_LONGEST_LATER_STRING = 300
_FILE_NAMES = frozenset({'"path"', '"move_path"', '"filePath"', '"file_path"'})
_EARLY_CHARS = 16_000
#: How long a shortened record may grow before its lists end early. File Activity reads
#: 60,000 characters of a record at most.
_LIST_ROOM = 44_000
#: How much longer it may grow before an object's further members are left out: the outer
#: ones, which say what the record is about, last.
_ROOM_PER_LEVEL = 1000
_LEVELS = 9
#: Members nested deeper are left out.
_DEEPEST = 64
#: Only text that is not JSON passes this.
_MOST_CHARS = 100_000

_IN_STRING = re.compile(r'[^"\\]*+(?:\\.[^"\\]*+)*+', re.DOTALL)
_UNTIL_BRACKET = re.compile(r'[^"\[\]{}]*+')
_BARE = re.compile(r'[^\s"\[\]{},:]++')
_BLANK = re.compile(r"[\s,]++")
_ESCAPE = re.compile(r"\\.", re.DOTALL)
_WHOLE_CONTAINER = re.compile(r"\[[^\[\]{}]*+\]|\{[^\[\]{}]*+\}")
_CLOSERS = {"{": "}", "[": "]"}


class ShortenedRecord:
    """Reads one record piece by piece, and keeps what is small of it.

    A string is kept whole or left out whole, so none ends inside a secret that masking could
    then not find.
    """

    def __init__(self, *, first_to_go: str | None = None) -> None:
        """Start before the first piece.

        ``first_to_go`` names a text beside others in its object, all of which are left out
        once the record has no more room, before any list loses an element.
        """
        self._first_to_go = None if first_to_go is None else json.dumps(first_to_go)
        #: Where in ``_kept`` each such text begins, with its comma, its key and the colon.
        self._can_go: list[int] = []
        self._gone = self._lists_cut = False
        self._kept: list[str] = []
        self._size = 0
        #: The closing bracket of each open object and list, and whether it has a member yet.
        self._closers: list[str] = []
        self._has_member: list[bool] = []
        #: Whether an object's next text is a key.
        self._key_next = True
        #: How many brackets are open since a list or object had no more room.
        self._passed_over = 0
        self._in_string = False
        #: The string being read, or ``None`` once it is left out.
        self._string: list[str] | None = None
        self._string_size = 0
        #: The end of the last piece, when the next one may go on with it.
        self._unfinished = ""
        self._ended = self._malformed = False

    def feed(self, text: str) -> None:
        """Read the record's next piece."""
        text, self._unfinished = self._unfinished + text, ""
        at = 0
        skims = True
        while at < len(text) and not (self._ended or self._malformed):
            if self._in_string:
                at = self._read_string(text, at)
            elif self._passed_over:
                skimmed = self._skim(text, at) if skims else None
                skims = skimmed is not None
                at = self._pass_over(text, at) if skimmed is None else skimmed
            else:
                at = self._read(text, at)

    def finish(self) -> str:
        """The shortened record, or only the notice for a line that is no JSON object."""
        return "".join(self._kept) if self._ended else OMITTED

    def _read(self, text: str, at: int) -> int:
        """Read one mark, or a number or word."""
        blank = _BLANK.match(text, at)
        if blank is not None:
            return blank.end()
        mark = text[at]
        if mark == ":":
            self._malformed = self._malformed or not self._key_next
            self._key_next = False
            self._keep(":")
            return at + 1
        if mark in "}]":
            self._close(mark)
            return at + 1
        bare = _BARE.match(text, at)
        if bare is not None and bare.end() == len(text):
            self._unfinished = text[at:]
            self._malformed = len(self._unfinished) > _LONGEST_STRING
            return len(text)
        if not self._admit(mark):
            return at
        if mark == '"':
            self._in_string, self._string, self._string_size = True, [], 0
        elif bare is not None:
            self._keep(bare.group())
            return bare.end()
        else:
            self._closers.append(_CLOSERS[mark])
            self._has_member.append(False)
            self._key_next = True
            self._keep(mark)
        return at + 1

    def _admit(self, mark: str) -> bool:
        """Whether what starts here is kept; if not, so is nothing after it in its container."""
        if not self._closers:
            self._malformed = mark != "{"
            return not self._malformed
        in_object = self._closers[-1] == "}"
        if in_object and not self._key_next:
            # The value of a key that was kept.
            self._key_next = True
            return True
        room = _LIST_ROOM
        if in_object:
            room += _ROOM_PER_LEVEL * max(1, _LEVELS - len(self._closers))
        if self._size >= room and not self._gone:
            self._let_go()
        if self._size >= room or len(self._closers) > _DEEPEST:
            self._passed_over = 1
            self._lists_cut = self._lists_cut or not in_object
            return False
        if self._has_member[-1]:
            self._keep(",")
        self._has_member[-1] = True
        return True

    def _let_go(self) -> None:
        """Make room by leaving out the texts that are the first to go."""
        self._gone = True
        for first in self._can_go:
            self._size -= sum(map(len, self._kept[first : first + 4]))
            self._kept[first : first + 4] = [""] * 4

    def _keep_string(self, whole: str) -> None:
        """Keep a string, unless it is one of the first to go and they are gone."""
        if self._kept[-3:] == [",", self._first_to_go, ":"]:
            if self._gone:
                self._size -= sum(map(len, self._kept[-3:]))
                del self._kept[-3:]
                return
            self._can_go.append(len(self._kept) - 3)
        self._keep(whole)

    def _read_string(self, text: str, at: int) -> int:
        """Read up to the string's end, or the piece's."""
        found = _IN_STRING.match(text, at)
        end = at if found is None else found.end()
        self._string_size += end - at
        early = self._size < _EARLY_CHARS or not _FILE_NAMES.isdisjoint(self._kept[-2:-1])
        longest = _LONGEST_STRING if early else _LONGEST_LATER_STRING
        if self._string_size > longest:
            self._string = None
        if self._string is not None:
            self._string.append(text[at:end])
        if end == len(text):
            return end
        if text[end] == "\\":
            # An escape whose other half is in the next piece.
            self._unfinished = "\\"
            return len(text)
        self._in_string = False
        if not self._passed_over:
            whole = None if self._string is None else "".join(self._string)
            self._keep_string(json.dumps(OMITTED) if whole is None else f'"{whole}"')
        return end + 1

    def _skim(self, text: str, at: int) -> int | None:
        """Read on in one step, or ``None`` where the container may end in this text.

        A record can hold millions of small values, and reading them one by one takes the
        interpreter from the host's other chats.
        """
        # Every second part is a string, and an even number says that the last one goes on.
        parts = _ESCAPE.sub("  ", text[at:]).split('"')
        rest = "".join(parts[::2])
        for _ in range(3):
            rest = _WHOLE_CONTAINER.sub("", rest)
        closed = rest.count("]") + rest.count("}")
        if closed >= self._passed_over:
            return None
        self._passed_over += rest.count("[") + rest.count("{") - closed
        if len(parts) % 2:
            return len(text)
        self._in_string, self._string = True, None
        return len(text) - len(parts[-1])

    def _pass_over(self, text: str, at: int) -> int:
        """Read on to the end of a container that has no more room."""
        found = _UNTIL_BRACKET.match(text, at)
        at = at if found is None else found.end()
        if at == len(text):
            return at
        mark = text[at]
        if mark == '"':
            self._in_string, self._string = True, None
        elif mark in "[{":
            self._passed_over += 1
        else:
            self._passed_over -= 1
            if not self._passed_over:
                self._close(mark)
        return at + 1

    def _close(self, mark: str) -> None:
        if not self._closers or self._closers.pop() != mark:
            self._malformed = True
            return
        has_member = self._has_member.pop()
        self._key_next = True
        if not self._closers:
            self._keep(f'{"," if has_member else ""}"{SHORTENED}":true')
            if self._lists_cut:
                self._keep(f',"{LISTS_CUT}":true')
            self._ended = True
        self._keep(mark)

    def _keep(self, text: str) -> None:
        self._kept.append(text)
        self._size += len(text)
        self._malformed = self._malformed or self._size > _MOST_CHARS


#: The payload fields that hold a part of a CLI's record as it came.
_RECORDED = frozenset({"input", "structured_output", "notification"})


def shortened_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """The payload of an event read from a shortened record, marked as incomplete.

    An output that lost any part is the notice alone. What a tool was called with, or recorded
    of a file, loses the members left out, so that nothing counts the notice as a file's text.
    """
    kept = {
        key: _without_omitted(value) if key in _RECORDED else value
        for key, value in payload.items()
    }
    if OMITTED in str(kept.get("content") or ""):
        kept["content"] = OMITTED
    return {**kept, "truncated": True}


def _without_omitted(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _without_omitted(item) for key, item in value.items() if item != OMITTED}
    if isinstance(value, list):
        return [_without_omitted(item) for item in value]
    return value
