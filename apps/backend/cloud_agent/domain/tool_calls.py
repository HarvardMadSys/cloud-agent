"""The tool calls of a conversation, and which of them run a command or work on a file.

A call's span has its state, times and facts. What went into the call and came out of it can be
long, so a read reduces it in the database to what is shown and counted.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Generic, Literal, TypeVar

from cloud_agent.domain.span_ids import span_id
from cloud_agent_shared.runtime_catalog import RUNTIME_CATALOG

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent_shared.trajectory.records import Ending
    from cloud_agent_shared.trajectory.spans import Span

FileUse = Literal["read", "write", "edit", "search", "image"]

#: The tools that run a command, by the runtime that has them, in lower case. An agent over ACP is
#: none of these runtimes: it names a call for people, and says beside the name what kind it is.
COMMAND_TOOLS: Final = {
    entry.name: entry.command_tools for entry in RUNTIME_CATALOG if entry.command_tools
}
COMMAND_KIND: Final = "execute"

#: What a tool does to a file, and the word for it, by the last part of the tool's name in lower
#: case.
FILE_TOOLS: Final[dict[str, tuple[FileUse, str]]] = {
    **dict.fromkeys(
        ("read", "read_file", "readfile", "read_text_file", "view_file"), ("read", "read")
    ),
    **dict.fromkeys(
        ("write", "write_file", "writefile", "create_file", "createfile"), ("write", "write")
    ),
    **dict.fromkeys(("edit", "edit_file", "editfile", "multiedit", "multi_edit"), ("edit", "edit")),
    **dict.fromkeys(("str_replace", "str_replace_editor"), ("edit", "edit")),
    **dict.fromkeys(("notebookedit", "notebook_edit"), ("edit", "edit")),
    **dict.fromkeys(
        ("apply_patch", "applypatch", "patch", "patch_file", "filechange"), ("edit", "apply_patch")
    ),
    **dict.fromkeys(
        ("grep", "search", "search_files", "text_search", "file_search"), ("search", "search")
    ),
    **dict.fromkeys(
        ("find", "find_files", "glob", "list", "ls", "list_files"), ("search", "search")
    ),
    **dict.fromkeys(
        ("view_image", "read_image", "image", "images", "imageview", "screenshot"),
        ("image", "image"),
    ),
}
#: The same by the kind of a call over ACP.
FILE_KINDS: Final[dict[str, tuple[FileUse, str]]] = {
    "read": ("read", "read"),
    "edit": ("edit", "edit"),
    "delete": ("edit", "delete"),
    "move": ("edit", "rename"),
    "search": ("search", "search"),
}


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolCall:
    """A call's span, and the turn and attempt it is of."""

    job_id: str
    turn_no: int
    attempt_id: int
    attempt_no: int
    attempt_status: str
    span: Span

    @property
    def span_id(self) -> str:
        """The address of the call's span."""
        return span_id(self.attempt_id, self.span.no)

    @property
    def superseded(self) -> bool:
        """Whether a retry replaced the attempt."""
        return self.attempt_status == "superseded"

    @property
    def place(self) -> tuple[int, int]:
        """Sorts the calls of a conversation, the newest first."""
        return -self.attempt_id, -self.span.opened


@dataclass(frozen=True, slots=True, kw_only=True)
class CommandCall:
    """A call that ran a command."""

    call: ToolCall
    #: As much of the command as was asked for, and how long it is.
    command: str
    command_chars: int
    cwd: str | None
    #: Its work went on after it returned, or it was asked to go on so.
    background: bool
    #: How its work ended, if that was told in a later turn.
    ended_later: Ending | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class CallOutput:
    """The beginning of what a call gave back, or has given so far, and how long all of it is."""

    text: str
    chars: int


@dataclass(frozen=True, slots=True, kw_only=True)
class TextEdit:
    """One replacement of an edit. Equal lines have equal numbers; None is a text not recorded."""

    old: Sequence[int | None] | None
    new: Sequence[int | None] | None
    #: It replaced every match, and how many there were is not recorded.
    everywhere: bool


@dataclass(frozen=True, slots=True, kw_only=True)
class FileCall:
    """A call that may have worked on files.

    An outline has every line of its text, cut to the few characters that say what the line is.
    """

    call: ToolCall
    #: The last part of the tool's name, in lower case: a server's name can stand before it.
    tool: str
    #: What an agent over ACP says the call is.
    kind: str | None
    path: str | None
    #: The lines of the text it wrote.
    lines: int | None
    edits: Sequence[TextEdit]
    #: The outline of a patch.
    patch: str | None
    #: The files of a Codex change, each with its ``path``, its ``kind`` and the outline of its
    #: ``diff``.
    changes: Sequence[dict[str, Any]] | None
    #: It gave back an image.
    image: bool


_Call = TypeVar("_Call")


@dataclass(frozen=True, slots=True, kw_only=True)
class ConversationCalls(Generic[_Call]):
    """The newest calls of one kind in a conversation, the newest first."""

    #: The conversation's own turns, those copied from the one it was forked from, and the attempts.
    turns: int
    copied_turns: int
    attempts: int
    #: How many calls there are in all.
    total: int
    calls: Sequence[_Call]
