"""What an agent over ACP does that the owner's prompt did not ask for.

An agent starts a turn of its own when a command it left ends, or when a schedule or a subagent
calls for it. ACP has no such turn. :class:`SharedOutput` reads the process between the owner's
turns, so that the session can stop it, and :class:`OwnCalls` keeps the calls it made until then.
:class:`GrokWork` tells Grok Build's own turns, and the
subagents it keeps, from the owner's: only Grok marks them.
"""

from __future__ import annotations

import json
import queue
import threading
from typing import TYPE_CHECKING, Any

from cloud_agent_host.bounded_output import HeldOutput, OutputPump

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_shared.log_context import LogIds

#: How much is kept of the calls that an agent makes by itself between two turns.
OWN_CALLS_CHARS = 1_000_000
#: What an ended call's last update says beside its output.
_END = ("sessionUpdate", "toolCallId", "status")
#: How the id of a prompt begins that Grok Build gave itself (1.0.92). Every other is a client's.
_GROKS_OWN = (
    "task-completed-",
    "subagent-completed-",
    "workflow-completed-",
    "parent-agent-message-",
    "parent-message-",
    "notifications-",
    "scheduler-fired-",
    "goal-summary-",
    "goal-classifier-nudge-",
    "plan-resume-",
)


class SharedOutput:
    """The lines of a process: a turn's while one runs, else handed to ``between_turns``."""

    def __init__(
        self,
        lines: Iterator[str],
        between_turns: Callable[[str], None],
        *,
        log_ids: LogIds | None = None,
    ) -> None:
        self._between_turns = between_turns
        self._watching = False
        self._ended = False
        self._error: Exception | None = None
        # Held while a line is handled, so that a turn starts after the line before it.
        self._lock = threading.Lock()
        self._pump = OutputPump(self._a_turns(lines), name="acp-output", log_ids=log_ids)

    def _a_turns(self, lines: Iterator[str]) -> Iterator[str]:
        for line in lines:
            with self._lock:
                if self._watching:
                    self._between_turns(line)
                    continue
            yield line

    def __iter__(self) -> Iterator[str]:
        return self

    def __next__(self) -> str:
        line = self.get(None)
        if line is None:
            raise StopIteration
        return line

    def get(self, timeout: float | None) -> str | None:
        """The turn's next line, ``None`` at the end; ``queue.Empty`` after ``timeout``."""
        if self._error is not None:
            raise self._error
        if self._ended:
            return None
        try:
            line = self._pump.get(timeout)
        except queue.Empty:
            raise
        except Exception as exc:
            self._error = exc
            raise
        self._ended = line is None
        return line

    def watch(self, watching: bool) -> None:
        """Hand lines to ``between_turns`` or to a turn, from here on.

        What nobody has read yet came between the turns, whichever way this goes.
        """
        with self._lock:
            self._watching = watching
            try:
                while (line := self.get(0)) is not None:
                    self._between_turns(line)
            except queue.Empty:
                pass
            except Exception as exc:
                # Kept for the turn that reads next.
                self._error = exc

    def close(self) -> None:
        """Read the rest of the output without keeping it."""
        self._pump.close(drain=True)


class OwnCalls:
    """The tool calls an agent made by itself between two turns, for the next turn to show.

    They may have changed the workspace, and the sandbox chooses how many there are.
    """

    def __init__(self) -> None:
        #: Each call as its first update names it, and the update that ended it.
        self._calls: dict[str, dict[str, Any]] = {}
        self._ends: dict[str, dict[str, Any]] = {}
        self._chars = 0
        self._left_out = 0

    def __contains__(self, call_id: object) -> bool:
        return call_id in self._calls

    def begin(self, call_id: str, update: dict[str, Any]) -> None:
        """Keep a call, or only count it once the calls kept hold enough."""
        if self._chars >= OWN_CALLS_CHARS:
            self._left_out += 1
            return
        self._chars += len(json.dumps(update))
        self._calls[call_id] = update

    def add(self, call_id: str, update: dict[str, Any]) -> None:
        """Take over what a later update names, unless the calls kept hold enough."""
        if self._chars >= OWN_CALLS_CHARS:
            return
        named = {key: update[key] for key in ("title", "kind", "locations") if update.get(key)}
        call = self._calls[call_id]
        self._calls[call_id] = {**call, **named}
        self._chars += len(json.dumps(self._calls[call_id])) - len(json.dumps(call))

    def end(self, call_id: str, update: dict[str, Any]) -> None:
        """Keep how a call ended, without its output once the calls kept hold enough."""
        self._chars += len(json.dumps(update))
        if self._chars >= OWN_CALLS_CHARS:
            left = {"type": "text", "text": "[The output was left out.]"}
            update = {**{key: update.get(key) for key in _END}, "content": [left]}
        self._ends[call_id] = update

    def updates(self) -> list[dict[str, Any]]:
        """The updates that show the calls, and how many were left out."""
        updates = [
            update
            for call_id, call in self._calls.items()
            for update in (call, self._ends.get(call_id))
            if update is not None
        ]
        if self._left_out:
            more = "call was" if self._left_out == 1 else "calls were"
            updates.append(
                {
                    "sessionUpdate": "tool_call",
                    "toolCallId": "calls-left-out",
                    "title": f"{self._left_out} more tool {more} left out",
                    "kind": "other",
                    "status": "completed",
                }
            )
        return updates


class GrokWork:
    """The prompt Grok Build runs and the agents it keeps, from its own notifications."""

    def __init__(self) -> None:
        #: The prompt of its own that Grok runs now.
        self.own_prompt: str | None = None
        #: Subagents and workflows at work, and the prompts of its own by which Grok will take
        #: their results.
        self.agents: set[str] = set()
        self.wakes: set[str] = set()
        #: Counts both: the sandbox chooses how many there are, and their names.
        self._held = HeldOutput("subagents")
        #: The JSON-RPC error that ended the last prompt of its own, if one did.
        self.error: dict[str, Any] | None = None

    @property
    def goes_on(self) -> bool:
        """Whether any of them is at work or Grok has yet to take a result."""
        return bool(self.agents or self.wakes)

    def clear(self) -> None:
        """Forget the subagents, and the results that Grok has yet to take."""
        self.agents.clear()
        self.wakes.clear()
        self._held.clear()

    def _keep(self, name: str, kept: set[str]) -> None:
        self._held.hold_new(name, kept)
        kept.add(name)

    def _drop(self, name: str, kept: set[str]) -> None:
        if name in kept:
            kept.discard(name)
            self._held.release(name)

    @staticmethod
    def prompt_of(value: dict[str, Any]) -> str | None:
        """The prompt an update belongs to; Grok marks most of them."""
        params = value.get("params")
        meta = params.get("_meta") if isinstance(params, dict) else None
        prompt = meta.get("promptId") if isinstance(meta, dict) else None
        return prompt if isinstance(prompt, str) else None

    @staticmethod
    def is_own(prompt: str) -> bool:
        """Whether Grok gave itself this prompt."""
        return prompt.startswith(_GROKS_OWN)

    def note(self, value: dict[str, Any], session_id: str | None) -> bool:
        """Follow one notification; whether it says that a prompt of the owner's runs."""
        params = value.get("params")
        if not isinstance(params, dict) or params.get("sessionId") != session_id:
            return False
        if value.get("method") == "_x.ai/queue/changed":
            running = params.get("runningPromptId")
            running = running if isinstance(running, str) else None
            self.own_prompt = running if running and self.is_own(running) else None
            return running is not None and self.own_prompt is None
        update = params.get("update")
        if value.get("method") == "_x.ai/session_notification" and isinstance(update, dict):
            self._note_agents(update)
        return False

    def _note_agents(self, update: dict[str, Any]) -> None:
        kind, agent = update.get("sessionUpdate"), str(update.get("subagent_id"))
        if kind == "subagent_spawned":
            self._keep(agent, self.agents)
        elif kind == "subagent_finished":
            self._drop(agent, self.agents)
            if update.get("will_wake") is True:
                self._keep(f"subagent-completed-{agent}", self.wakes)
        elif kind == "workflow_updated":
            run = str(update.get("run_id"))
            if update.get("status") == "active":
                self._keep(run, self.agents)
            elif run in self.agents:
                self._drop(run, self.agents)
                self._keep(f"workflow-completed-{run}-{update.get('revision')}", self.wakes)
        elif kind == "turn_completed":
            prompt = str(update.get("prompt_id"))
            self._drop(prompt, self.wakes)
            if prompt == self.own_prompt:
                self.own_prompt = None
            if self.is_own(prompt):
                error = update.get("error")
                self.error = error if isinstance(error, dict) else None
