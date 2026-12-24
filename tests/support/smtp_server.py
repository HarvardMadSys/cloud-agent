"""A mail server on loopback without TLS or SMTPUTF8, which refuses messages as a test says."""

from __future__ import annotations

import contextlib
import socketserver
import threading
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Iterator

    import pytest

#: As a greylisting server answers the first attempt.
TRY_LATER = "451 4.7.1 try again later"


class SmtpServer(socketserver.ThreadingTCPServer):
    """Takes each message unless ``answers`` holds something else for the next one.

    An answer is the reply to ``RCPT``, or ``"drop"``: take the message and close the connection
    without saying so, or ``"hold"``: answer :data:`TRY_LATER` once ``released`` is set.
    ``goodbye`` is the reply to ``QUIT``.
    """

    allow_reuse_address = True
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Session)
        self.answers: list[str] = []
        self.goodbye = "221 bye"
        self.released = threading.Event()
        self.recipients: list[str] = []
        self.delivered: list[tuple[str, str]] = []


class _Session(socketserver.StreamRequestHandler):
    def _say(self, reply: str) -> None:
        self.wfile.write(f"{reply}\r\n".encode())

    def handle(self) -> None:
        server: Any = self.server
        self._say("220 test")
        recipient, answer = "", None
        while line := self.rfile.readline():
            verb = line.split(b":")[0].split()[0].upper()
            if verb == b"RCPT":
                recipient = line.decode().split("<")[1].split(">")[0]
                server.recipients.append(recipient)
                answer = server.answers.pop(0) if server.answers else None
                if answer == "hold":
                    server.released.wait(30)
                    answer = TRY_LATER
                self._say(answer if answer and answer != "drop" else "250 ok")
            elif verb == b"DATA":
                self._say("354 go")
                body = []
                while (part := self.rfile.readline()) != b".\r\n":
                    body.append(part.decode())
                server.delivered.append((recipient, "".join(body)))
                if answer == "drop":
                    return
                self._say("250 ok")
            elif verb == b"QUIT":
                self._say(server.goodbye)
                return
            else:
                self._say("250 ok")


@contextlib.contextmanager
def smtp_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[SmtpServer]:
    """The server, running, with the account mailer's settings pointing at it."""
    with SmtpServer() as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        monkeypatch.setenv("AGENT_SMTP_HOST", "127.0.0.1")
        monkeypatch.setenv("AGENT_SMTP_PORT", str(server.server_address[1]))
        monkeypatch.setenv("AGENT_SMTP_FROM", "noreply@school.edu")
        monkeypatch.setenv("AGENT_SMTP_SECURITY", "none")
        yield server
        server.shutdown()
