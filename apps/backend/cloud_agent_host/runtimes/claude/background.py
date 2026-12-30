"""Claude Code's background work, as a resident turn must follow it to end.

A resident turn ends where the one-shot ``claude -p`` run would: not while a background
agent or a workflow is still running (``background_tasks_changed`` lists them), and not
before Claude has answered every background task that finished (``task_notification``).

Claude reads the notice of a finished task as a message, echoed as a ``user`` replay whose
text is ``<task-notification>`` and which 2.1.300 and later mark with an ``origin``. It reads
it in the turn it is running, between tool calls, so that turn's result answers it; or, when
no request follows, in a turn of its own that it opens after its result with a
``system``/``init``. Only the second kind needs waiting for.
"""

from __future__ import annotations

import re
from typing import Any

from cloud_agent_host.bounded_output import HeldOutput
from cloud_agent_host.cli_events.normalized_event import content_text
from cloud_agent_host.cli_events.unreadable_fields import (
    OPTIONAL_FLAG,
    OPTIONAL_LIST,
    OPTIONAL_OBJECT,
    OPTIONAL_TEXT,
    require,
    unreadable,
    unreadable_text,
)
from cloud_agent_host.driver_errors import UnreadableLine
from cloud_agent_shared.event_payloads import parsed_cli_line

#: The tasks that do an agent's work, which the turn waits for: a background agent and a
#: workflow, which runs agents of its own.
_AGENT_TASKS = frozenset({"local_agent", "local_workflow"})

#: Claude's notification message, and the task it names.
_NOTIFIED_TASK = re.compile(r"<task-notification>\s*<task-id>([^<]+)</task-id>")

#: A stdout line's record, and for a replay in the main conversation its text
#: and the tasks it tells Claude finished (``None``: not a notification).
ReadLine = tuple[dict[str, Any] | None, str | None, frozenset[str] | None]


def json_object(line: str) -> dict[str, Any] | None:
    """The object a stdout line holds, or ``None``."""
    try:
        value = parsed_cli_line(line)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def is_task_notification(record: dict[str, Any]) -> bool:
    """Whether Claude marked this record as coming from a task notification."""
    origin = record.get("origin")
    return isinstance(origin, dict) and origin.get("kind") == "task-notification"


def is_task_record(record: dict[str, Any]) -> bool:
    """Whether this record says which background tasks are running, or that one ended."""
    return record.get("type") == "system" and record.get("subtype") in (
        "background_tasks_changed",
        "task_notification",
    )


def notified_tasks(record: dict[str, Any], text: str, known: set[str]) -> frozenset[str] | None:
    """The tasks a replayed message tells Claude finished; ``None`` for any other message.

    Without the ``origin`` mark (before 2.1.300) the text must name a task Claude listed for
    this session, which an owner's message quoting a notification does not. An empty set is a
    marked notification naming no task the driver can match.
    """
    tasks = frozenset(task.strip() for task in _NOTIFIED_TASK.findall(text))
    return tasks if is_task_notification(record) else (tasks & known or None)


def _unreadable_tasks(record: dict[str, Any]) -> str | None:
    """What keeps a ``background_tasks_changed`` record's list from being read."""
    problem = unreadable(record, "tasks", *OPTIONAL_LIST)
    for task in [] if problem else record.get("tasks") or []:
        if not isinstance(task, dict):
            return "one of its tasks is not an object"
        problem = (
            problem
            or unreadable(task, "task_id", *OPTIONAL_TEXT)
            or unreadable(task, "task_type", *OPTIONAL_TEXT)
        )
    return problem


def require_readable(record: dict[str, Any]) -> None:
    """Fail the turn on a record that may bear on when it ends, if it cannot be read."""
    require(record, "type", str)
    kind = record.get("type")
    if kind in ("system", "user"):
        require(record, "parent_tool_use_id", *OPTIONAL_TEXT)
    if kind == "system":
        _require_readable_system(record)
    elif kind == "result":
        require(record, "session_id", *OPTIONAL_TEXT)
        _require_readable_origin(record)
    elif kind == "control_request":
        require(record, "request_id", str)
        require(record, "request", dict)
        require(record.get("request") or {}, "subtype", str)
    elif kind == "user":
        require(record, "isReplay", *OPTIONAL_FLAG)
        if record.get("isReplay") is True:
            _require_readable_origin(record)
            _require_readable_message(record)


def _require_readable_system(record: dict[str, Any]) -> None:
    require(record, "subtype", str)
    if record.get("subtype") == "init":
        require(record, "session_id", *OPTIONAL_TEXT)
    elif record.get("subtype") == "task_notification":
        require(record, "task_id", str)
        require(record, "status", *OPTIONAL_TEXT)
        require(record, "reason", *OPTIONAL_TEXT)


def _require_readable_origin(record: dict[str, Any]) -> None:
    """Whether a notification is the origin says which prompt a result or message is for."""
    require(record, "origin", *OPTIONAL_OBJECT)
    require(record.get("origin") or {}, "kind", *OPTIONAL_TEXT)


def _require_readable_message(record: dict[str, Any]) -> None:
    require(record, "message", dict)
    message = record.get("message") or {}
    require(message, "content", str, list)
    content = message.get("content")
    for block in content if isinstance(content, list) else []:
        if not isinstance(block, dict):
            raise UnreadableLine(unreadable_text("a block of its content is not an object"))
        require(block, "type", str)
        if block.get("type") == "text":
            require(block, "text", str)


class SessionTasks:
    """Claude's background tasks as one resident session saw them, across its turns."""

    def __init__(self) -> None:
        #: Every task Claude has listed: a shell can outlive the turn that started it, and
        #: its end still opens a turn.
        self.known: set[str] = set()
        #: Every notification Claude has read, whose ``task_notification`` may come later,
        #: even in the next turn's slice.
        self.read: set[str] = set()
        #: The tasks Claude's last list named: what is running.
        self.running: set[str] = set()
        #: The ``Monitor`` calls of the agent and its subagents, and the call of each task.
        self._monitor_calls: set[str] = set()
        self._calls: dict[str, str] = {}
        #: Counts the ids that these keep, all but ``running``, which each list replaces.
        self.held = HeldOutput("background tasks")
        #: Whether a turn has ended with a command still running.
        self.left_commands = False

    @property
    def monitors(self) -> set[str]:
        """The Monitors among the running tasks, which Claude lists as shells like any command."""
        return {task for task in self.running if self._calls.get(task) in self._monitor_calls}

    def observe_calls(self, record: dict[str, Any]) -> None:
        """Note each ``Monitor`` that an ``assistant`` record, or a subagent's, calls."""
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else []:
            if isinstance(block, dict) and block.get("name") == "Monitor":
                call_id = str(block.get("id"))
                self.held.hold_new(call_id, self._monitor_calls)
                self._monitor_calls.add(call_id)

    def observe_start(self, record: dict[str, Any]) -> None:
        """Note which call started a task (``task_started``)."""
        task_id, call_id = str(record.get("task_id")), str(record.get("tool_use_id"))
        self.held.hold_new(task_id, self._calls)
        self.held.change(added=call_id, dropped=self._calls.get(task_id, ""))
        self._calls[task_id] = call_id


class BackgroundWork:
    """What one turn still waits for: running agents and unread notifications."""

    def __init__(self, session: SessionTasks) -> None:
        self._session = session
        self._known = session.known
        self._read = session.read
        self.running_agents: set[str] = set()
        #: Why the last list of tasks could not be read: until the next one, nobody knows
        #: which agents are running.
        self.unlisted: str | None = None
        #: Finished tasks whose notification Claude has not read yet.
        self._unread: set[str] = set()
        #: Notifications read but matched to no task: that many are already answered when
        #: their ``task_notification`` arrives.
        self._unmatched_reads = 0
        #: The last line read, and what ``read`` made of it.
        self._last: tuple[str, ReadLine] | None = None

    def read(self, line: str) -> ReadLine:
        """One stdout line, parsed and, if it is a replay, matched once.

        The turn settles on a line, then turns it into events: both read the same object.
        """
        if self._last is not None and self._last[0] is line:
            return self._last[1]
        record = json_object(line)
        text = notice = None
        # A subagent's replays are its sidechain, not this conversation's.
        if (
            record is not None
            and record.get("type") == "user"
            and record.get("isReplay")
            and not record.get("parent_tool_use_id")
        ):
            message = record.get("message")
            text = content_text(message.get("content")) if isinstance(message, dict) else ""
            notice = notified_tasks(record, text, self._known)
        self._last = (line, (record, text, notice))
        return self._last[1]

    @property
    def unanswered(self) -> bool:
        """Whether a notification turn Claude has yet to open is still owed."""
        return bool(self._unread)

    def observe_system(self, record: dict[str, Any]) -> None:
        """Follow one top-level ``system`` record."""
        subtype = record.get("subtype")
        if subtype == "background_tasks_changed":
            self.unlisted = _unreadable_tasks(record)
            if self.unlisted is not None:
                return  # Whatever ran may still run: the next list says.
            tasks: list[dict[str, Any]] = record.get("tasks") or []
            listed = {str(task["task_id"]): task for task in tasks if task.get("task_id")}
            for task_id in listed:
                self._session.held.hold_new(task_id, self._known)
            self._known |= set(listed)
            self._session.running = set(listed)
            self.running_agents = {
                task_id for task_id, task in listed.items() if task.get("task_type") in _AGENT_TASKS
            }
        elif subtype == "task_notification":
            task_id = str(record.get("task_id") or "")
            # A stopped task gets no turn of its own, a foreground agent's notification is
            # answered by its tool result, and Claude Code starts none for a task a resumed
            # process closed, which it marks with a ``reason``.
            if (
                task_id not in self._known
                or record.get("status") == "stopped"
                or record.get("reason")
                or task_id in self._read
            ):
                return
            if self._unmatched_reads:
                self._unmatched_reads -= 1
                return
            self._unread.add(task_id)
        elif subtype == "task_started":
            self._session.observe_start(record)
        elif subtype == "init":
            # The turn Claude opens reads every notification still queued.
            self._unread.clear()

    def observe_read(self, tasks: frozenset[str]) -> None:
        """Claude read these tasks' notification: the next result answers it."""
        if not tasks:
            # Waiting for a turn Claude will not open would hold the result forever. Its
            # task is one already waited for, or one whose notice is to come.
            if self._unread:
                self._unread.clear()
            else:
                self._unmatched_reads += 1
            return
        for task_id in tasks:
            self._session.held.hold_new(task_id, self._read)
        self._read |= tasks
        self._unread -= tasks
