"""Turn one recorded event into the file operations it proves.

Evidence only: a shell command is never scanned for paths, a search's matches are never
turned into files, and an image is one only when the tool or its result says so. A
number the record does not carry is None, never zero. Paths are joined lexically to the
cwd the turn recorded, never resolved against a disk. Each section of a multi-file patch
is one operation.

The payload keys are the ones :mod:`cloud_agent.storage._sql.file_activity` computes in
Postgres, which folds every runtime's spelling into one name.
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from cloud_agent.file_activity.models import (
    FileKind,
    FileOperation,
    OperationKind,
    OperationStatus,
    PathBasis,
)

#: Exact tool names, after the final ``__``/``.`` segment, that are a file action.
READ_TOOLS = frozenset({"read", "read_file", "readfile", "read_text_file", "view_file"})
WRITE_TOOLS = frozenset({"write", "write_file", "writefile", "create_file", "createfile"})
PATCH_TOOLS = frozenset({"apply_patch", "applypatch", "patch", "patch_file"})
EDIT_TOOLS = frozenset(
    {
        "edit",
        "edit_file",
        "editfile",
        "multiedit",
        "multi_edit",
        "str_replace",
        "str_replace_editor",
        "notebookedit",
        "notebook_edit",
    }
)
SEARCH_TOOLS = frozenset(
    {
        "grep",
        "search",
        "search_files",
        "text_search",
        "find",
        "find_files",
        "glob",
        "list",
        "ls",
        "list_files",
        "file_search",
    }
)
IMAGE_TOOLS = frozenset({"view_image", "read_image", "image", "images", "screenshot"})

#: The operation each name records, and the action it is shown as. A test holds the SQL
#: prefilter's copy of the names equal.
_CLASSES: dict[str, tuple[OperationKind, str]] = {
    **dict.fromkeys(SEARCH_TOOLS, ("search", "search")),
    **dict.fromkeys(EDIT_TOOLS, ("edit", "edit")),
    **dict.fromkeys(PATCH_TOOLS, ("edit", "apply_patch")),
    **dict.fromkeys(WRITE_TOOLS, ("write", "write")),
    **dict.fromkeys(READ_TOOLS, ("read", "read")),
    **dict.fromkeys(IMAGE_TOOLS, ("image", "image")),
}
ACTION_TOOL_NAMES = frozenset(_CLASSES)

#: The same for the kind an ACP agent records with a call, whose name is a title for people.
_KIND_CLASSES: dict[str, tuple[OperationKind, str]] = {
    "read": ("read", "read"),
    "edit": ("edit", "edit"),
    "delete": ("edit", "delete"),
    "move": ("edit", "rename"),
    "search": ("search", "search"),
}
ACTION_KIND_NAMES = frozenset(_KIND_CLASSES)

#: The badge of each extension, never evidence of activity.
_EXTENSIONS: dict[str, tuple[str, FileKind]] = {
    "ts": ("TS", "code"),
    "tsx": ("TSX", "code"),
    "js": ("JS", "code"),
    "jsx": ("JSX", "code"),
    "mjs": ("JS", "code"),
    "cjs": ("JS", "code"),
    "py": ("PY", "code"),
    "rs": ("RS", "code"),
    "go": ("GO", "code"),
    "java": ("JAVA", "code"),
    "kt": ("KT", "code"),
    "rb": ("RB", "code"),
    "php": ("PHP", "code"),
    "c": ("C", "code"),
    "h": ("H", "code"),
    "cc": ("C++", "code"),
    "cpp": ("C++", "code"),
    "cs": ("C#", "code"),
    "swift": ("SWIFT", "code"),
    "lua": ("LUA", "code"),
    "sql": ("SQL", "data"),
    "json": ("JSON", "data"),
    "jsonl": ("JSONL", "data"),
    "yaml": ("YAML", "data"),
    "yml": ("YAML", "data"),
    "toml": ("TOML", "data"),
    "ini": ("INI", "data"),
    "csv": ("CSV", "data"),
    "lock": ("LOCK", "data"),
    "md": ("MD", "markup"),
    "mdx": ("MDX", "markup"),
    "html": ("HTML", "markup"),
    "css": ("CSS", "markup"),
    "scss": ("SCSS", "markup"),
    "vue": ("VUE", "markup"),
    "svg": ("SVG", "image"),
    "png": ("PNG", "image"),
    "jpg": ("JPG", "image"),
    "jpeg": ("JPG", "image"),
    "gif": ("GIF", "image"),
    "webp": ("WEBP", "image"),
    "ico": ("ICO", "image"),
    "bmp": ("BMP", "image"),
    "sh": ("SH", "shell"),
    "bash": ("SH", "shell"),
    "zsh": ("SH", "shell"),
    "fish": ("SH", "shell"),
    "ps1": ("PS1", "shell"),
    "txt": ("TXT", "text"),
    "log": ("LOG", "text"),
    "rst": ("RST", "text"),
    "pdf": ("PDF", "other"),
}

#: A Codex ``fileChange`` change kind, as the app-server names it.
_CHANGE_KIND: dict[str, tuple[OperationKind, str]] = {
    "add": ("write", "write"),
    "create": ("write", "write"),
    "delete": ("edit", "delete"),
    "remove": ("edit", "delete"),
    "rename": ("edit", "rename"),
    "update": ("edit", "edit"),
    "edit": ("edit", "edit"),
}

# The name with any blanks around it: a pattern that also dropped the ones at its end
# would try each run of blanks again from every blank in it.
_PATCH_HEADER = re.compile(r"^\*\*\* (Add|Update|Delete) File: (.+)$")
_PATCH_MOVE = re.compile(r"^\*\*\* Move to: (.+)$")
_WINDOWS_PATH = re.compile(r"^[A-Za-z]:[\\/]")


@dataclass
class PatchSection:
    """One file's section of an ``apply_patch`` body, before it is a model."""

    change: str
    path: str
    rename_to: str | None = None
    added: int = 0
    removed: int | None = 0
    action: str = "apply_patch"


def tool_key(tool: Any) -> str:
    """The final, lower-cased segment of a recorded tool name."""
    if not isinstance(tool, str):
        return ""
    name = tool.strip().lower()
    if not name:
        return ""
    for separator in ("__", "."):
        name = name.rsplit(separator, 1)[-1]
    return name


def classify(tool: Any, tool_kind: Any = None) -> tuple[OperationKind | None, str]:
    """The operation a call records, and the action it is shown as.

    The kind of an ACP agent's call decides, unless it is ``other``, which says nothing.
    """
    if isinstance(tool_kind, str) and tool_kind not in ("", "other"):
        return _KIND_CLASSES.get(tool_kind, (None, "unknown"))
    return _CLASSES.get(tool_key(tool), (None, "unknown"))


def line_count(text: str) -> int:
    """The file lines a recorded string holds; a trailing newline starts no line."""
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


#: Above this many pairs of lines, every line of an edit counts as changed: the chat's own card
#: draws such an edit without matching its lines (``lineDiff`` in ``toolCallReading.ts``). Both
#: are tested on ``tests/fixtures/edit_line_counts.json``.
MATCHED_LINE_PAIRS = 250_000


def _lines(text: str) -> list[str]:
    """A text's lines, as :func:`line_count` counts them."""
    lines = text.split("\n")
    return lines if lines[-1] else lines[:-1]


def _kept_lines(old: list[str], new: list[str]) -> int:
    """The length of the longest run of lines, in order, that both sides have.

    Crochemore's bit-parallel form: each zero bit of ``row`` is one line matched so far. The
    bits stand for the shorter side, since building them costs its length squared.
    """
    if len(old) > len(new):
        old, new = new, old
    places: dict[str, int] = {}
    for index, line in enumerate(old):
        places[line] = places.get(line, 0) | 1 << index
    every = (1 << len(old)) - 1
    row = every
    for line in new:
        matched = row & places.get(line, 0)
        row = ((row + matched) | (row - matched)) & every
    return len(old) - row.bit_count()


def changed_lines(old: str, new: str) -> tuple[int, int]:
    """The lines replacing ``old`` with ``new`` adds and removes."""
    before, after = _lines(old), _lines(new)
    kept = 0
    if len(before) * len(after) <= MATCHED_LINE_PAIRS:
        kept = _kept_lines(before, after)
    return len(after) - kept, len(before) - kept


def normalize_path(raw: str, cwd: str | None) -> tuple[str, PathBasis]:
    """Resolve ``raw`` lexically, as recorded: a relative path joins only an absolute cwd."""
    if _WINDOWS_PATH.match(raw):
        return posixpath.normpath(raw.replace("\\", "/")), "absolute"
    if raw.startswith("/"):
        return posixpath.normpath(raw), "absolute"
    if cwd and cwd.startswith("/"):
        return posixpath.normpath(posixpath.join(cwd, raw)), "cwd_relative"
    return posixpath.normpath(raw), "relative"


def file_labels(path: str) -> tuple[str, FileKind]:
    """A badge and a kind from the path's own extension."""
    name = posixpath.basename(path)
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return _EXTENSIONS.get(extension, (extension.upper()[:6] or "FILE", "other"))


def is_image_result(content: Any) -> bool:
    """Whether a recorded tool result is an image content block, or a list holding one.

    A nested document that describes an image block is not evidence, nor is text that does
    not parse.
    """
    if not isinstance(content, str) or not content.strip():
        return False
    try:
        parsed = json.loads(content)
    except (json.JSONDecodeError, ValueError):
        return False
    if isinstance(parsed, list):
        return any(_is_image_block(item) for item in parsed)
    return _is_image_block(parsed)


def _is_image_block(value: Any) -> bool:
    """A single content block that is an image, by its own ``type``."""
    if not isinstance(value, dict) or value.get("type") != "image":
        return False
    source = value.get("source")
    if isinstance(source, dict):
        media = source.get("media_type") or source.get("mediaType")
        if isinstance(media, str):
            return media.startswith("image/")
    return isinstance(value.get("url"), str) or isinstance(value.get("data"), str)


def _usable_path(value: Any) -> str | None:
    """A recorded path string that names something, or None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or "\x00" in text or len(text) > 4096:
        return None
    return text


def _usable_id(value: Any) -> str | None:
    return value if isinstance(value, str) and value and len(value) <= 512 else None


def _fields(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    """The whitelisted recorded arguments of one tool call."""
    value = payload.get("input")
    return value if isinstance(value, Mapping) else {}


def _explicit_file(payload: Mapping[str, Any]) -> str | None:
    """The path of one file, from a field a runtime records as one.

    A generic ``path`` counts only without a search-shaped argument: for a search it
    usually names a directory.
    """
    fields = _fields(payload)
    for key in ("file_path", "filePath", "notebook_path"):
        raw = _usable_path(fields.get(key))
        if raw is not None:
            return raw
    if _is_search_shaped(fields):
        return None
    return _usable_path(fields.get("path")) or _usable_path(fields.get("file"))


def _is_search_shaped(fields: Mapping[str, Any]) -> bool:
    """Whether the arguments describe a search rather than one file."""
    return any(
        isinstance(fields.get(key), str) and fields.get(key)
        for key in ("pattern", "glob", "query", "directory")
    )


def parse_patch(text: str) -> list[PatchSection]:
    """Split an ``apply_patch`` body into its files, counting hunk lines.

    A deleted file's removed side is unknown: the body does not carry its content.
    """
    sections: list[PatchSection] = []
    current: PatchSection | None = None
    for line in text.splitlines():
        header = _PATCH_HEADER.match(line)
        if header is not None:
            current = PatchSection(header.group(1).lower(), header.group(2).strip())
            sections.append(current)
            continue
        if current is None:
            continue
        move = _PATCH_MOVE.match(line)
        if move is not None:
            current.rename_to = move.group(1).strip()
            current.action = "rename"
            continue
        # ``+++`` or ``---`` here is hunk content, not a file header.
        if line.startswith("+"):
            current.added += 1
        elif line.startswith("-"):
            current.removed = (current.removed or 0) + 1
    for section in sections:
        if section.change == "add":
            section.removed = 0  # an added file removes nothing
        elif section.change == "delete":
            section.removed = None
    return sections


def _replaces_all(arguments: Mapping[str, Any]) -> bool:
    """Whether an edit replaces every match; how many there were is not recorded."""
    return bool(arguments.get("replace_all") or arguments.get("replaceAll"))


def _multi_edit(payload: Mapping[str, Any]) -> tuple[int | None, int | None]:
    """Sum the changes of a MultiEdit's pairs; a replace-all or a clipped side is unknown."""
    pairs = payload.get("edits")
    if not isinstance(pairs, list) or not pairs:
        return None, None
    added = removed = 0
    for pair in pairs:
        if not isinstance(pair, dict) or _replaces_all(pair):
            return None, None
        new = pair.get("new_string")
        old = pair.get("old_string")
        # A side the projection clipped cannot be counted.
        if not isinstance(new, str) or len(new) < int(pair.get("new_chars") or 0):
            return None, None
        if old is not None and len(old) < int(pair.get("old_chars") or 0):
            return None, None
        more, fewer = changed_lines(old if isinstance(old, str) else "", new)
        added += more
        removed += fewer
    return added, removed


def _write_edit_deltas(
    payload: Mapping[str, Any], fields: Mapping[str, Any], kind: OperationKind
) -> tuple[int | None, int | None]:
    """The line change a write or edit's own recorded content proves."""
    if payload.get("tool_kind"):
        # An ACP agent names an edit's text, and replacing every match, in its own way.
        return None, None
    if kind == "write":
        if payload.get("content_lines") is None:
            return None, None
        # What the write replaced was not recorded.
        return int(payload["content_lines"]), None
    if payload.get("edits") is not None:
        return _multi_edit(payload)
    if _replaces_all(fields):
        return None, None
    if payload.get("edit_added_lines") is None:
        return None, None
    added = int(payload["edit_added_lines"])
    if payload.get("edit_removed_lines") is None:
        return added, None
    removed = int(payload["edit_removed_lines"])
    if added * removed > MATCHED_LINE_PAIRS:
        return added, removed
    old, new = payload.get("edit_old"), payload.get("edit_new")
    # A side too long to be read cannot be compared.
    return (None, None) if old is None or new is None else changed_lines(old, new)


#: Error results the runtime adapter marked (``native_tool_status``) as no failure: an
#: edit with nothing to change, or a call stopped on purpose.
_SETTLED_ERRORS: dict[str, OperationStatus] = {"skipped": "skipped", "cancelled": "cancelled"}


def _operation_status(payload: Mapping[str, Any]) -> OperationStatus:
    """Whether the recorded pair proves the call finished, failed or never ended."""
    if payload.get("result_id") is not None:
        if not payload.get("result_error"):
            return "succeeded"
        return _SETTLED_ERRORS.get(str(payload.get("result_status")), "failed")
    if payload.get("attempt_running"):
        return "pending"
    return "not_recorded"


def _base(
    payload: Mapping[str, Any],
    *,
    tool: str,
    action: str,
    kind: OperationKind,
    status: OperationStatus,
) -> dict[str, Any]:
    """The identity fields every operation carries."""
    result_id = payload.get("result_id")
    return {
        "call_id": _usable_id(payload.get("tool_id")),
        "event_id": int(payload["id"]),
        "result_event_id": int(result_id) if result_id is not None else None,
        "attempt_id": int(payload["attempt_id"]),
        "attempt_no": int(payload.get("attempt_no") or 0),
        "job_id": str(payload["job_id"]),
        "turn_no": int(payload.get("turn_no") or 0),
        "at": payload.get("created_at"),
        "tool": tool,
        "action": action,
        "kind": kind,
        "status": status,
        "subagent": bool(payload.get("subagent")),
        "superseded": bool(payload.get("superseded")),
    }


def _file_operation(
    payload: Mapping[str, Any],
    cwd: str | None,
    kind: OperationKind,
    action: str,
) -> FileOperation:
    """One read, write, edit or image operation on the file the call names."""
    fields = _fields(payload)
    raw = _usable_path(payload.get("tool_path")) or _explicit_file(payload)
    path: str | None = None
    basis: PathBasis = "unknown"
    if raw is not None:
        path, basis = normalize_path(raw, cwd)
    status = _operation_status(payload)
    added = removed = None
    if status == "succeeded" and kind in {"write", "edit"}:
        added, removed = _write_edit_deltas(payload, fields, kind)
    if kind == "read" and is_image_result(payload.get("result_skeleton")):
        kind, action = "image", "image"
    return FileOperation(
        **_base(
            payload,
            tool=str(payload.get("tool") or ""),
            action=action,
            kind=kind,
            status=status,
        ),
        path=path,
        path_basis=basis,
        added=added,
        removed=removed,
    )


def _patch_operations(
    payload: Mapping[str, Any], cwd: str | None, sections: list[PatchSection]
) -> list[FileOperation]:
    """One operation per file a multi-file patch names."""
    status = _operation_status(payload)
    total = len(sections)
    built: list[FileOperation] = []
    for index, section in enumerate(sections, start=1):
        raw = _usable_path(section.path)
        if raw is None:
            continue
        path, basis = normalize_path(raw, cwd)
        renamed = _usable_path(section.rename_to)
        built.append(
            FileOperation(
                **_base(
                    payload,
                    tool=str(payload.get("tool") or "apply_patch"),
                    action=section.action,
                    kind="write" if section.change == "add" else "edit",
                    status=status,
                ),
                path=path,
                path_basis=basis,
                added=section.added if status == "succeeded" else None,
                removed=section.removed if status == "succeeded" else None,
                patch_index=index,
                patch_files=total,
                renamed_to=normalize_path(renamed, cwd)[0] if renamed is not None else None,
            )
        )
    return built


def _search_operation(payload: Mapping[str, Any], cwd: str | None) -> FileOperation:
    """A search: attached to a file only when its input names one explicitly."""
    fields = _fields(payload)
    raw = _usable_path(fields.get("file_path")) or _usable_path(fields.get("filePath"))
    if raw is None and not _is_search_shaped(fields):
        raw = _usable_path(fields.get("path"))
    path: str | None = None
    basis: PathBasis = "unknown"
    if raw is not None:
        path, basis = normalize_path(raw, cwd)
    return FileOperation(
        **_base(
            payload,
            tool=str(payload.get("tool") or ""),
            action="search",
            kind="search",
            status=_operation_status(payload),
        ),
        path=path,
        path_basis=basis,
    )


def _patch_clipped(payload: Mapping[str, Any]) -> bool:
    text = payload.get("patch")
    source_chars = payload.get("patch_source_chars")
    return isinstance(text, str) and isinstance(source_chars, int) and len(text) < source_chars


def tool_operations(payload: Mapping[str, Any], cwd: str | None) -> list[FileOperation]:
    """Every file operation one recorded tool call stands for."""
    tool = str(payload.get("tool") or "")
    kind, action = classify(tool, payload.get("tool_kind"))
    if kind is None:
        return []
    if kind == "search":
        return [_search_operation(payload, cwd)]
    if action == "apply_patch":
        text = payload.get("patch")
        if isinstance(text, str) and not _patch_clipped(payload):
            sections = parse_patch(text)
            if sections:
                return _patch_operations(payload, cwd, sections)
        # A patch that names no file (clipped or empty) is still a real edit.
        return [
            FileOperation(
                **_base(
                    payload,
                    tool=tool,
                    action=action,
                    kind="edit",
                    status=_operation_status(payload),
                ),
                clipped=_patch_clipped(payload),
            )
        ]
    return [_file_operation(payload, cwd, kind, action)]


def _diff_deltas(diff: str) -> tuple[int, int]:
    """Count a unified diff's own added and removed lines.

    ``---``/``+++`` are file headers only before the first hunk; inside one they are content.
    A bare body without a hunk header counts from its first +/- line.
    """
    added = removed = 0
    in_hunk = False
    for line in diff.splitlines():
        if line.startswith("@@"):
            in_hunk = True
            continue
        if not in_hunk:
            if line.startswith(("--- ", "+++ ")) or not line.startswith(("+", "-")):
                continue
            in_hunk = True
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return added, removed


def _change_kind(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("type")
    return str(value or "update")


def _codex_notification(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The native notification one raw row carries, empty when it carries none."""
    raw = payload.get("file_change")
    if not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


#: The notifications that announce an item: each proves something of its outcome.
_CODEX_ITEM_METHODS = ("item/started", "item/updated", "item/completed")


@dataclass(eq=False)
class CodexNotification:
    """One raw row's ``fileChange`` notification.

    The item's id, status and type are projected apart from the bounded body, so a clipped
    one keeps its identity and outcome, and telling notifications apart decodes nothing.
    """

    payload: Mapping[str, Any]
    method: str

    @classmethod
    def read(cls, payload: Mapping[str, Any]) -> CodexNotification | None:
        """The notification a raw row records; ``None`` when it is not a ``fileChange``."""
        method = str(payload.get("file_change_method") or "")
        if not method.endswith(_CODEX_ITEM_METHODS):
            return None
        if (payload.get("file_change_item_type") or "fileChange") != "fileChange":
            return None
        return cls(payload, method)

    @cached_property
    def notification(self) -> dict[str, Any]:
        """The decoded body: bounded but large, so read only when needed, and once."""
        return _codex_notification(self.payload)

    @property
    def item(self) -> dict[str, Any]:
        """The native item it carries, empty when it carries none."""
        params = self.notification.get("params")
        item = params.get("item") if isinstance(params, dict) else None
        return item if isinstance(item, dict) else {}

    @property
    def item_id(self) -> str:
        """The native item's identity within its attempt, else its ledger event's."""
        if native := self.payload.get("file_change_item_id"):
            return str(native)
        for value in (self.item.get("id"), self.payload.get("tool_id")):
            if isinstance(value, str) and value:
                return value[:512]
        return f"event:{self.payload['id']}"

    def status(self) -> OperationStatus:
        """What the notification proves about the item's outcome."""
        if not self.method.endswith("item/completed"):
            return "pending"
        native = self.payload.get("file_change_item_status") or self.item.get("status")
        return "failed" if native in {"failed", "declined"} else "succeeded"

    def operations(self, cwd: str | None) -> list[FileOperation]:
        """The file changes this notification proves."""
        status = self.status()

        def base(action: str, kind: OperationKind) -> dict[str, Any]:
            fields = _base(self.payload, tool="fileChange", action=action, kind=kind, status=status)
            return {**fields, "call_id": None, "result_event_id": None}

        changes = self.item.get("changes")
        if not isinstance(changes, list) or not changes:
            # A clipped notification's item is known, its files are not.
            clipped = self.payload.get("file_change_clipped")
            return [FileOperation(**base("edit", "edit"), clipped=True)] if clipped else []
        # The host left out the last files of a very large patch (``LISTS_CUT`` in
        # ``shortened_record``), or a path: one operation stands for all that is not named.
        cut = self.notification.get("lists_cut_by_host") is True or any(
            isinstance(change, dict) and "path" not in change for change in changes
        )
        built: list[FileOperation] = []
        for index, change in enumerate(changes, start=1):
            raw = _usable_path(change.get("path")) if isinstance(change, dict) else None
            if raw is None:
                continue
            path, basis = normalize_path(raw, cwd)
            native = change.get("kind")
            kind, action = _CHANGE_KIND.get(_change_kind(native), ("edit", "edit"))
            added, removed = _change_deltas(action, change.get("diff"))
            # Codex reports a renamed file as an update that names where it went.
            renamed = _usable_path(native.get("move_path")) if isinstance(native, dict) else None
            if renamed is not None:
                action = "rename"
            built.append(
                FileOperation(
                    **base(action, kind),
                    path=path,
                    path_basis=basis,
                    added=added if status == "succeeded" else None,
                    removed=removed if status == "succeeded" else None,
                    patch_index=index,
                    patch_files=None if cut else len(changes),
                    renamed_to=normalize_path(renamed, cwd)[0] if renamed is not None else None,
                    clipped=cut,
                )
            )
        if cut:
            built.append(FileOperation(**base("edit", "edit"), clipped=True))
        return built


def _change_deltas(action: str, diff: Any) -> tuple[int | None, int | None]:
    """A change's line counts, or only what its kind proves when Codex sent no ``diff``.

    An update's is a unified diff. An added or deleted file's is the file's whole text.
    """
    text = diff if isinstance(diff, str) else None
    if action == "write":
        return None if text is None else line_count(text), 0
    if action == "delete":
        return 0, None if text is None else line_count(text)
    return (None, None) if text is None else _diff_deltas(text)
