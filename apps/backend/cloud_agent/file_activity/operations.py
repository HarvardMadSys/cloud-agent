"""What a call did to files, as far as the call itself says.

A command is not searched for paths, the matches of a search are not taken for files that were
read, and a file is an image only where the tool or what it gave back says so.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from cloud_agent.domain.tool_calls import FILE_KINDS, FILE_TOOLS
from cloud_agent.file_activity.line_changes import (
    diff_lines,
    edited_lines,
    patched_files,
    text_lines,
)
from cloud_agent.file_activity.models import FileOperation

if TYPE_CHECKING:
    from cloud_agent.domain.tool_calls import FileCall, FileUse, ToolCall
    from cloud_agent.file_activity.line_changes import Lines
    from cloud_agent.file_activity.models import OperationStatus

#: Longer than any path.
_MAX_PATH: Final = 4096
#: What Codex calls a change of a file.
_CHANGES: Final[dict[str, tuple[FileUse, str]]] = {
    "add": ("write", "write"),
    "delete": ("edit", "delete"),
}
_UNKNOWN: Final = (None, None)


@dataclass(frozen=True, slots=True, kw_only=True)
class _Part:
    """What a call did to one file."""

    use: FileUse
    action: str
    path: str | None = None
    renamed_to: str | None = None
    lines: Lines = _UNKNOWN


def operations_of(told: FileCall) -> list[FileOperation]:
    """The operations of one call: one for each file of a patch, and none for another tool."""
    found = _use(told)
    if found is None:
        return []
    use, action = found
    call, facts = told.call, told.call.span.facts
    cut = bool(facts.get("input_truncated"))
    if call.span.name == "fileChange":
        changes = told.changes or []
        cut = cut or bool(facts.get("output_truncated"))
        # The host leaves out a path that is too long.
        cut = cut or any(change["path"] is None for change in changes)
        parts = list(map(_changed, changes))
    elif action == "apply_patch":
        parts = _patched(told.patch or "")
        if not (parts or cut):
            return [_operation(call, _Part(use=use, action=action), clipped=False)]
    else:
        lines = _UNKNOWN if cut else _lines(told, use)
        part = _Part(use=use, action=action, path=_path(told.path), lines=lines)
        return [_operation(call, part, clipped=cut)]
    operations = [
        _operation(call, part, clipped=cut, index=index, files=None if cut else len(parts))
        for index, part in enumerate(parts, start=1)
        if part.path is not None
    ]
    if cut:
        # Stands for the files that were left out.
        operations.append(_operation(call, _Part(use=use, action=action), clipped=True))
    return operations


def _use(told: FileCall) -> tuple[FileUse, str] | None:
    """What the call is for. An agent over ACP says it, unless it calls it ``other``."""
    if told.kind and told.kind != "other":
        return FILE_KINDS.get(told.kind)
    return ("image", "image") if told.image else FILE_TOOLS.get(told.tool)


def _status(call: ToolCall) -> OperationStatus:
    if call.span.state == "open":
        return "pending" if call.attempt_status == "running" else "not_recorded"
    if call.span.state == "done":
        return "skipped" if call.span.facts.get("status") == "skipped" else "succeeded"
    return "failed" if call.span.state == "failed" else "cancelled"


def _operation(
    call: ToolCall,
    part: _Part,
    *,
    clipped: bool,
    index: int | None = None,
    files: int | None = None,
) -> FileOperation:
    status = _status(call)
    added, removed = part.lines if status == "succeeded" else _UNKNOWN
    return FileOperation(
        span_id=call.span_id,
        job_id=call.job_id,
        turn_no=call.turn_no,
        attempt_no=call.attempt_no,
        at=call.span.started_at,
        tool=call.span.name or "",
        action=part.action,
        kind=part.use,
        status=status,
        path=part.path,
        added=added,
        removed=removed,
        patch_index=index,
        patch_files=files,
        renamed_to=part.renamed_to,
        subagent=call.span.agent is not None,
        superseded=call.superseded,
        clipped=clipped,
    )


def _path(raw: Any) -> str | None:
    """A path as it is grouped, or None if it names nothing. A relative one stays so."""
    path = raw.strip() if isinstance(raw, str) else ""
    return posixpath.normpath(path) if 0 < len(path) <= _MAX_PATH else None


def _lines(told: FileCall, use: FileUse) -> Lines:
    """An agent over ACP names the texts of an edit in a way of its own, which is not known."""
    if use == "edit" and told.kind is None:
        return edited_lines(told.edits)
    if use == "write" and told.kind is None:
        # What was in the file before is not recorded.
        return told.lines, None
    return _UNKNOWN


def _patched(outline: str) -> list[_Part]:
    parts = []
    for file in patched_files(outline):
        renamed = _path(file.renamed_to)
        parts.append(
            _Part(
                use="write" if file.change == "add" else "edit",
                action="apply_patch" if renamed is None else "rename",
                path=_path(file.path),
                renamed_to=renamed,
                lines=(file.added, None if file.change == "delete" else file.removed),
            )
        )
    return parts


def _changed(change: dict[str, Any]) -> _Part:
    """One file of a Codex change. An added or deleted one comes with its whole text."""
    kind, diff = change["kind"], change["diff"]
    named = kind if isinstance(kind, dict) else {"type": kind}
    use, action = _CHANGES.get(str(named.get("type")), ("edit", "edit"))
    renamed = _path(named.get("move_path"))
    lines: Lines = diff_lines(diff) if diff is not None else _UNKNOWN
    if action == "write":
        lines = (None if diff is None else text_lines(diff), 0)
    elif action == "delete":
        lines = (0, None if diff is None else text_lines(diff))
    return _Part(
        use=use,
        action=action if renamed is None else "rename",
        path=_path(change["path"]),
        renamed_to=renamed,
        lines=lines,
    )
