"""A pi in RPC mode for unit tests: its output stays open, and it says whether it is idle."""

from __future__ import annotations

import json
import queue
from typing import TYPE_CHECKING, Any

from cloud_agent_host.runtimes import PI_MCP_BRIDGE
from cloud_agent_host.runtimes.pi.fork_point import TURNS_COMMAND

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

SESSION_FILE = "/agent-state/pi-a.jsonl"


def pi_answer(command: str, request_id: str, **data: Any) -> dict[str, Any]:
    """pi's answer to a command that it carried out."""
    answer = {"id": request_id, "type": "response", "command": command, "success": True}
    return {**answer, "data": data} if data else answer


class PiProcess:
    """A resident pi: the lines a test has it write, and its answers to ``get_state``.

    An answer comes after every line written before the question, as the real program's does.
    A test gives the state it reports: idle unless ``state`` says otherwise. ``mute`` keeps it
    from answering, and ``before_reading`` runs before it reads a command. It also answers the
    command that tells the model of a Stop, unless ``holds_note`` is set.
    """

    def __init__(self, session_id: str = "pi-a") -> None:
        self.sent: list[str] = []
        self.killed = False
        self.stdin_closed = False
        self.mute = self.holds_note = False
        #: The one command it lists; ``None`` leaves the answer to the test.
        self.command: dict[str, Any] | None = {
            "name": TURNS_COMMAND,
            "source": "extension",
            "sourceInfo": {"path": PI_MCP_BRIDGE},
        }
        self.before_reading: Callable[[str], None] = lambda _line: None
        self.state: dict[str, Any] = {
            "sessionId": session_id,
            "sessionFile": SESSION_FILE,
            "isStreaming": False,
            "isCompacting": False,
            "pendingMessageCount": 0,
        }
        self._stdout: queue.Queue[str | None] = queue.Queue()

    @property
    def commands(self) -> list[dict[str, Any]]:
        """Every command pi was sent, decoded."""
        return [json.loads(line) for line in self.sent]

    def sent_of(self, kind: str) -> list[dict[str, Any]]:
        """The commands of one type that pi was sent."""
        return [command for command in self.commands if command["type"] == kind]

    def say(self, *records: dict[str, Any]) -> None:
        """Write one line for each record."""
        self.feed = [json.dumps(record) for record in records]

    @property
    def feed(self) -> list[str]:
        """Lines a test writes at once; reading them back is not supported."""
        raise AttributeError("pi's written lines are not kept")

    @feed.setter
    def feed(self, lines: list[str]) -> None:
        for line in lines:
            self._stdout.put(line)

    def exit(self) -> None:
        """End the output, as a pi that has ended does."""
        self._stdout.put(None)

    def write_line(self, text: str) -> None:
        self.before_reading(text)
        self.sent.append(text)
        command = json.loads(text)
        if self.mute:
            return
        if command["type"] == "get_state":
            self.say(pi_answer("get_state", command["id"], **self.state))
        elif command["type"] == "get_commands":
            if self.command is not None:
                self.say(pi_answer("get_commands", command["id"], commands=[self.command]))
        elif command["id"].startswith("stopped-") and not self.holds_note:
            self.say(pi_answer("prompt", command["id"]))

    def lines(self) -> Iterator[str]:
        while True:
            line = self._stdout.get()
            if line is not None:
                yield line  # Goes on once the reader has kept the line.
            self._stdout.task_done()
            if line is None:
                return

    @property
    def delivered(self) -> bool:
        """Whether the reader of ``lines`` has kept every line written so far."""
        return not self._stdout.unfinished_tasks

    def close_stdin(self) -> None:
        self.stdin_closed = True

    def kill(self) -> None:
        self.killed = True
        self.exit()

    def poll(self) -> int | None:
        return None

    def wait(self) -> int:
        return 0

    def stderr_text(self) -> str:
        return ""

    def meter_records(self) -> list[Any]:
        """No request meter runs beside this stand-in."""
        return []
