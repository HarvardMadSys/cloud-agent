"""File names that other systems allow and the sandbox's file system does not."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.claims import CLAIM_DEFAULTS

from cloud_agent.domain.attachments import AttachmentError, safe_attachment_path
from cloud_agent_host.claimed_job import ClaimedJob
from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.container.sandbox_files import SKIPPED_UPLOADS_NOTE
from cloud_agent_host.turn.upload_import import import_uploads

if TYPE_CHECKING:
    from pathlib import Path

#: 104 characters, which macOS and Windows store, and 304 bytes in UTF-8.
TOO_LONG = "文" * 100 + ".pdf"


@pytest.mark.parametrize(
    "path",
    ["a" * 255, "文" * 85, "docs/" + "é" * 127 + "/" + "b" * 255],
    ids=["ascii", "chinese", "each-name-on-its-own"],
)
def test_a_name_the_sandbox_can_write_is_accepted(path: str) -> None:
    assert safe_attachment_path(path) == path


@pytest.mark.parametrize(
    "path",
    ["a" * 256, "文" * 85 + "a", "文" * 86 + "/notes.md", "docs\\" + TOO_LONG],
    ids=["ascii", "chinese", "folder", "below-a-folder"],
)
def test_a_name_the_sandbox_cannot_write_is_refused_with_what_to_do(path: str) -> None:
    with pytest.raises(AttachmentError, match="Shorten the name and attach the file again"):
        safe_attachment_path(path)


class _Docker:
    """``docker cp -`` as an extraction on this machine, whose names are as limited."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def require(self, _spec: Any) -> None:
        """The container exists."""

    def run_bytes(self, argv: list[str], *, timeout: float, input_bytes: Any, stdin: Any) -> Any:
        assert argv[1:3] == ["cp", "-"]
        # The descriptor is what a child process reads, whatever Python has buffered.
        return subprocess.run(
            ["tar", "-x", "-f", "-", "-C", str(self.root)],
            stdin=stdin,
            capture_output=True,
            timeout=timeout,
            check=False,
        )


class _Control:
    """The uploads one conversation holds."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = list(files.items())

    def list_attachments(self) -> list[dict[str, Any]]:
        return [
            {"id": index, "path": path, "size_bytes": len(content)}
            for index, (path, content) in enumerate(self.files)
        ]

    def read_attachment(self, attachment_id: int) -> tuple[str, bytes]:
        return self.files[attachment_id]


@pytest.fixture
def start_turn(tmp_path, monkeypatch):
    """Import a conversation's uploads into its container, as the start of a turn does."""
    monkeypatch.setenv("AGENT_UPLOAD_RECEIPT_DIR", str(tmp_path / "receipts"))
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    monkeypatch.setattr(manager.files, "exact", _Docker(uploads))

    def start(files: dict[str, bytes], *, attached: int) -> dict[str, bytes]:
        import_uploads(
            job=ClaimedJob.from_response(
                {
                    **CLAIM_DEFAULTS,
                    "job_id": "j",
                    "thread_id": "t",
                    "attempt_id": 1,
                    "attempt_no": 1,
                    "repo": "o/r",
                    "task_prompt": "p",
                    "runtime": "claude-code",
                    "model": "m",
                    "worker_token": "w",
                    "thread_attachment_count": len(files),
                    "turn_attachment_count": attached,
                }
            ),
            control=_Control(files),
            files=manager.files,
            spec=SimpleNamespace(container_name="sandbox"),
            fresh_container=False,
            container_id="container-1",
        )
        return {
            str(path.relative_to(uploads)): path.read_bytes()
            for path in uploads.rglob("*")
            if path.is_file()
        }

    return start


def test_a_file_the_sandbox_cannot_write_does_not_stop_the_conversation(start_turn, caplog) -> None:
    """A conversation that holds one: its other files arrive, and a note names the missing one."""
    files = {
        "notes.md": b"notes",
        f"docs/{TOO_LONG}": b"%PDF",
        "文" * 86 + "/inside.md": b"inside",
        "docs/api.md": b"api" * 20_000,
    }

    written = start_turn(files, attached=4)

    note = written.pop(SKIPPED_UPLOADS_NOTE).decode()
    assert written == {"notes.md": b"notes", "docs/api.md": b"api" * 20_000}
    assert f'- "docs/{TOO_LONG}"\n' in note
    assert f'- "{"文" * 86}/inside.md"\n' in note
    assert "shorten the name and attach the file again" in note
    assert [record.files for record in caplog.records if hasattr(record, "files")] == [2]
    # The next turn attaches nothing and finds the conversation's files already there.
    assert set(start_turn(files, attached=0)) == {*written, SKIPPED_UPLOADS_NOTE}


def test_a_file_named_like_the_note_is_the_one_that_is_kept(start_turn) -> None:
    files = {TOO_LONG: b"%PDF", SKIPPED_UPLOADS_NOTE: b"mine"}
    assert start_turn(files, attached=2) == {SKIPPED_UPLOADS_NOTE: b"mine"}


@pytest.mark.parametrize(
    "files",
    [
        # One small file, whose whole archive fits the buffer that the check for names reads into.
        {"a.txt": b"x"},
        {"notes.md": b"notes", "docs/" + "文" * 85: b"longest" * 20_000},
    ],
    ids=["one-small-file", "longest-name"],
)
def test_uploads_the_sandbox_can_write_arrive_without_a_note(start_turn, files) -> None:
    assert start_turn(files, attached=len(files)) == files
