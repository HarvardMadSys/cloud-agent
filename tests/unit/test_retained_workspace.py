"""Contract tests for fixed in-container retained workspace programs."""

from __future__ import annotations

import base64
import json
import os
import resource
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest

from cloud_agent_host.bounded_output import OutputLimitExceeded
from cloud_agent_host.container.chat_sandbox import CHAT_WORKDIR
from cloud_agent_host.container.sandbox_commands import EXEC_CAPTURE_LIMIT_BYTES
from cloud_agent_host.workspace.retained_workspace import (
    _IMAGES_PROGRAM,
    _READ_PROGRAM,
    _WRITE_PROGRAM,
    ARTIFACTS_RELATIVE,
    IMAGE_MAX_BYTES,
    RetainedWorkspaceError,
    _error_from_result,
    read_retained_bytes,
    read_retained_file,
    read_retained_image,
)


def _read(root, relative: str, *, max_bytes: int = 1024, entries: int = 100):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _READ_PROGRAM,
            str(root),
            relative,
            str(max_bytes),
            str(entries),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    return result, json.loads(result.stdout) if result.stdout else None


def test_retained_reader_matches_file_and_directory_response_contract(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "README.md").write_text("hello\n")
    os.symlink("README.md", tmp_path / "linked")

    root_result, root = _read(tmp_path, "")
    file_result, file = _read(tmp_path, "README.md")

    assert root_result.returncode == file_result.returncode == 0
    assert [entry["name"] for entry in root["entries"]] == ["src", "linked", "README.md"]
    assert all(entry["name"] != ".git" for entry in root["entries"])
    assert (
        next(entry for entry in root["entries"] if entry["name"] == "linked")["omitted_reason"]
        == "symlink"
    )
    assert file["content"] == "hello\n"
    assert file["source"] == "workspace"
    assert file["writable"] is True


def test_retained_reader_never_follows_a_symlink_parent(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("not visible")
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    os.symlink(outside, workspace / "escape")

    result, payload = _read(workspace, "escape/secret.txt")

    assert result.returncode == 40
    assert payload["error"] == "workspace path crosses an invalid directory"


@pytest.mark.parametrize(
    ("raw", "media_type"),
    [
        (b"\x89PNG\r\n\x1a\n\x00image", "image/png"),
        (b"RIFF\x00\x00\x00\x00WEBPimage", "image/webp"),
        (b"\x00\xffbinary", None),
    ],
)
def test_retained_reader_exposes_exact_bounded_binary_bytes(tmp_path, raw, media_type):
    # Extension is deliberately unrelated: preview types come from bytes.
    (tmp_path / "artifact.dat").write_bytes(raw)

    result, payload = _read(tmp_path, "artifact.dat", max_bytes=len(raw))

    assert result.returncode == 0
    assert payload["content"] is None
    assert payload["binary"] is True
    assert payload["media_type"] == media_type
    assert base64.b64decode(payload["content_base64"], validate=True) == raw
    assert payload["size"] == len(raw)
    assert payload["truncated"] is False
    assert payload["writable"] is False


@pytest.mark.parametrize("content", ['<svg onload="alert(1)"/>'])
def test_retained_reader_does_not_trust_image_extensions_for_active_content(tmp_path, content):
    (tmp_path / "fake.png").write_text(content)

    result, payload = _read(tmp_path, "fake.png")

    assert result.returncode == 0
    assert payload["content"] == content
    assert payload["media_type"] is None
    assert payload["content_base64"] is None


def test_retained_reader_never_returns_download_bytes_for_symlinks(tmp_path):
    (tmp_path / "image.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00image")
    os.symlink("image.png", tmp_path / "linked.png")

    result, payload = _read(tmp_path, "linked.png")

    assert result.returncode == 0
    assert payload["kind"] == "symlink"
    assert payload.get("content_base64") is None


def _backend(root, *, lang: str | None = None):
    """A retained backend whose exec runs the fixed argv against ``root``."""

    def exec_capture(
        _spec,
        argv,
        *,
        workdir,
        timeout_s,
        observer=None,
        max_stdout_bytes=EXEC_CAPTURE_LIMIT_BYTES,
    ):
        command = [sys.executable, *argv[1:]]
        command[command.index(CHAT_WORKDIR)] = str(root)
        result = subprocess.run(
            command,
            cwd=workdir,
            env={"PATH": "/usr/bin:/bin", **({"LANG": lang} if lang else {})},
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
        if len(result.stdout) > max_stdout_bytes:
            raise OutputLimitExceeded("stdout", max_stdout_bytes, result.stdout[-4096:])
        return result

    return SimpleNamespace(
        spec=SimpleNamespace(resident_slot_capacity=4),
        manager=SimpleNamespace(exec_capture=exec_capture),
    )


@pytest.mark.skipif(sys.platform != "linux", reason="other filesystems refuse non-UTF-8 names")
@pytest.mark.parametrize("lang", [None])
def test_a_name_that_is_not_utf8_leaves_the_rest_of_its_directory_listed(tmp_path, lang):
    (tmp_path / "README.md").write_text("hello\n")
    (tmp_path / "café.txt").write_text("x")
    # Latin-1: a reply cannot name it, so no request could name it back.
    with open(os.path.join(os.fsencode(tmp_path), b"caf\xe9.dat"), "wb") as handle:
        handle.write(b"x")

    listing = read_retained_file(
        _backend(tmp_path, lang=lang), "", max_preview_bytes=1024, max_directory_entries=100
    )

    assert [entry["name"] for entry in listing["entries"]] == ["café.txt", "README.md"]
    assert listing["truncated"] is True


def test_a_directory_listed_up_to_its_entry_limit_says_so(tmp_path):
    for name in ("a.txt", "b.txt", "c.txt"):
        (tmp_path / name).write_text(name)

    capped = read_retained_file(
        _backend(tmp_path), "", max_preview_bytes=1024, max_directory_entries=2
    )
    whole = read_retained_file(
        _backend(tmp_path), "", max_preview_bytes=1024, max_directory_entries=3
    )

    assert [entry["name"] for entry in capped["entries"]] == ["a.txt", "b.txt"]
    assert capped["truncated"] is True
    assert len(whole["entries"]) == 3
    assert whole["truncated"] is False


def test_a_listing_past_what_an_exec_holds_by_default_is_answered_whole(tmp_path):
    """A read's exec holds what an honest reply can be, not a receipt's default."""
    names = [f"{index:04d}-{'n' * 200}" for index in range(3000)]
    for name in names:
        (tmp_path / name).touch()

    listing = read_retained_file(
        _backend(tmp_path), "", max_preview_bytes=1024, max_directory_entries=5000
    )

    assert [entry["name"] for entry in listing["entries"]] == names
    assert listing["truncated"] is False


def test_a_preview_of_text_that_json_escapes_at_length_is_answered_whole(tmp_path):
    # Each of these characters is printed as six: ``\u0001``.
    raw = "\x01" * (512 * 1024)
    (tmp_path / "control.txt").write_text(raw)

    preview = read_retained_file(
        _backend(tmp_path), "control.txt", max_preview_bytes=512 * 1024, max_directory_entries=1
    )

    assert preview["content"] == raw


def test_an_image_at_its_bound_is_answered_whole(tmp_path):
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" + os.urandom(IMAGE_MAX_BYTES - 9)
    (tmp_path / "shot.png").write_bytes(raw)

    image = read_retained_image(_backend(tmp_path), "shot.png")

    assert image["media_type"] == "image/png"
    assert base64.b64decode(image["content_base64"]) == raw


@pytest.mark.parametrize("raw", [b"", b"plain text", b"%PDF-1.7\n\x00\xff"])
def test_a_download_answers_any_file_as_its_bytes(tmp_path, raw):
    (tmp_path / "file").write_bytes(raw)

    body = read_retained_bytes(_backend(tmp_path), "file")

    assert base64.b64decode(body["content_base64"]) == raw
    assert "content" not in body


def test_a_download_is_whole_at_its_bound_and_refused_past_it(tmp_path):
    raw = os.urandom(IMAGE_MAX_BYTES)
    (tmp_path / "at").write_bytes(raw)
    (tmp_path / "past").write_bytes(raw + b"x")

    assert base64.b64decode(read_retained_bytes(_backend(tmp_path), "at")["content_base64"]) == raw
    past = read_retained_bytes(_backend(tmp_path), "past")
    assert past["omitted_reason"] == "too_large"
    assert "content_base64" not in past


def test_a_download_follows_no_symlink_and_lists_no_folder(tmp_path):
    (tmp_path / "folder").mkdir()
    (tmp_path / "link").symlink_to("/etc/passwd")

    assert read_retained_bytes(_backend(tmp_path), "link")["kind"] == "symlink"
    with pytest.raises(RetainedWorkspaceError, match="not a regular file"):
        read_retained_bytes(_backend(tmp_path), "folder")


@pytest.mark.parametrize("path", ["../image.png", "nested/../image.png"])
def test_retained_reader_refuses_download_path_traversal(tmp_path, path):
    result, payload = _read(tmp_path, path)

    assert result.returncode == 40
    assert payload["error"] == "workspace path is invalid"


def test_retained_writer_uses_stdin_and_refuses_symlink_targets(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("before")
    command = [
        sys.executable,
        "-c",
        _WRITE_PROGRAM,
        str(tmp_path),
        "note.txt",
        "100",
    ]

    written = subprocess.run(command, input=b"after\n", capture_output=True, check=False)
    assert written.returncode == 0
    assert target.read_text() == "after\n"

    os.symlink(target, tmp_path / "linked.txt")
    refused = subprocess.run(
        [*command[:-2], "linked.txt", "100"],
        input=b"overwrite",
        capture_output=True,
        check=False,
    )
    assert refused.returncode == 49
    assert target.read_text() == "after\n"


def test_retained_writer_keeps_files_group_writable_for_fork_members(tmp_path):
    command = [
        sys.executable,
        "-c",
        _WRITE_PROGRAM,
        str(tmp_path),
        "shared.txt",
        "100",
    ]

    written = subprocess.run(command, input=b"shared\n", capture_output=True, check=False)

    assert written.returncode == 0
    assert stat.S_IMODE((tmp_path / "shared.txt").stat().st_mode) == 0o664


def _write_with_file_size_limit(
    root, relative: str, content: bytes, *, limit: int, prefix: str = ""
):
    """Run the writer, after ``prefix``, where no file may grow past ``limit`` bytes."""

    def limit_file_size() -> None:
        resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))

    return subprocess.run(
        [sys.executable, "-c", prefix + _WRITE_PROGRAM, str(root), relative, "20000"],
        input=content,
        capture_output=True,
        check=False,
        preexec_fn=limit_file_size,
    )


def test_an_unexplained_failure_hides_its_stderr_but_a_helpers_own_message_is_kept(caplog):
    docker = b"Error response from daemon: container 4f1c is not running\n"

    hidden = _error_from_result(1, b"", docker)
    told = _error_from_result(1, b'{"error": "workspace cannot be read"}', docker)

    assert (hidden.status_code, hidden.message) == (502, "retained workspace operation failed")
    assert (told.status_code, told.message) == (502, "workspace cannot be read")
    assert caplog.messages == [f"workspace request failed: exit 1: {docker.decode().strip()!r}"]


def test_retained_writer_leaves_the_file_unchanged_when_the_new_content_has_no_room(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("original content\n")

    refused = _write_with_file_size_limit(tmp_path, "note.txt", b"replacement " * 10, limit=32)
    refused_new = _write_with_file_size_limit(tmp_path, "new.txt", b"replacement " * 10, limit=32)

    assert refused.returncode == 47
    assert target.read_text() == "original content\n"
    assert refused_new.returncode == 47
    assert not (tmp_path / "new.txt").exists()
    error = _error_from_result(refused.returncode, refused.stdout, refused.stderr)
    assert (error.status_code, error.message) == (
        507,
        "workspace has no room for this file; it was not changed",
    )


#: One system call made to fail as a full disk does, where a real one cannot be
#: arranged: creating a file, or copying it up out of an image layer, can run
#: out of room at its open; NFS can take the reservation and say only when it is
#: flushed that it had no room; overwriting blocks that are shared (copy-on-write,
#: reflinked copies) can run out after the reservation succeeded.
_NO_ROOM_AT = {
    "open": (
        "import errno, os\n"
        "_open = os.open\n"
        "def _no_room_to_open(path, flags, *args, **kwargs):\n"
        "    if flags & os.O_CREAT:\n"
        "        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))\n"
        "    return _open(path, flags, *args, **kwargs)\n"
        "os.open = _no_room_to_open\n"
    ),
    "reserve": (
        "import errno, os\n"
        "def _no_room_to_flush(_fd):\n"
        "    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))\n"
        "os.fsync = _no_room_to_flush\n"
    ),
    "write": (
        "import errno, os\n"
        "def _no_room_to_write(*_args):\n"
        "    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))\n"
        "os.pwrite = _no_room_to_write\n"
    ),
}


@pytest.mark.parametrize(
    ("stage", "returncode", "message"),
    [
        ("open", 47, "workspace has no room for this file; it was not changed"),
        ("reserve", 47, "workspace has no room for this file; it was not changed"),
        ("write", 47, "workspace has no room for this file; it was not changed"),
        (
            "write in place",
            48,
            "workspace ran out of room while writing this file; it may be incomplete",
        ),
    ],
)
def test_retained_writer_names_a_full_workspace_wherever_room_runs_out(
    tmp_path, stage, returncode, message
):
    target = tmp_path / "note.txt"
    target.write_text("original content\n")
    if stage == "write in place":
        os.link(target, tmp_path / "same.txt")

    refused = subprocess.run(
        [
            sys.executable,
            "-c",
            _NO_ROOM_AT[stage.removesuffix(" in place")] + _WRITE_PROGRAM,
            str(tmp_path),
            "note.txt",
            "1000",
        ],
        input=b"replacement\n",
        capture_output=True,
        check=False,
    )

    assert refused.returncode == returncode, refused.stderr
    error = _error_from_result(refused.returncode, refused.stdout, refused.stderr)
    assert (error.status_code, error.message) == (507, message)
    if returncode == 47:
        assert target.read_text() == "original content\n"
        assert os.listdir(tmp_path) == ["note.txt"]


@pytest.mark.parametrize("in_place", [False, True], ids=["one name", "two names"])
def test_retained_writer_keeps_the_files_mode_and_its_other_names(tmp_path, in_place):
    target = tmp_path / "run.sh"
    target.write_text("#!/bin/sh\necho a much longer original script\n")
    target.chmod(0o755)
    if in_place:
        os.link(target, tmp_path / "same.sh")
    before = target.stat()

    written = subprocess.run(
        [sys.executable, "-c", _WRITE_PROGRAM, str(tmp_path), "run.sh", "100"],
        input=b"#!/bin/sh\necho short\n",
        capture_output=True,
        check=False,
    )

    after = target.stat()
    assert written.returncode == 0
    assert target.read_text() == "#!/bin/sh\necho short\n"
    assert stat.S_IMODE(after.st_mode) == 0o755
    assert (after.st_ino == before.st_ino) is in_place
    assert sorted(os.listdir(tmp_path)) == (["run.sh", "same.sh"] if in_place else ["run.sh"])


#: Makes the kernel refuse ``fallocate``, as it does where the filesystem has none (NFSv3), so that
#: the C library's own way of reserving room runs. A seccomp filter: load the call's number, and
#: answer EOPNOTSUPP to that one.
_NO_FALLOCATE = """
import ctypes, errno, os, struct
fallocate = {"x86_64": 285, "aarch64": 47}[os.uname().machine]
steps = [(0x20, 0, 0, 0), (0x15, 0, 1, fallocate),
         (0x06, 0, 0, 0x50000 | errno.EOPNOTSUPP), (0x06, 0, 0, 0x7FFF0000)]
code = ctypes.create_string_buffer(b"".join(struct.pack("HBBI", *step) for step in steps))
prctl = ctypes.CDLL(None, use_errno=True).prctl
assert prctl(38, 1, 0, 0, 0) == 0, "PR_SET_NO_NEW_PRIVS"
program = struct.pack("HP", len(steps), ctypes.addressof(code))
assert prctl(22, 2, program, 0, 0) == 0, "PR_SET_SECCOMP"
"""


@pytest.mark.parametrize(
    "content", [b"short\n", b"a longer line than before\n" * 400], ids=["shorter", "longer"]
)
def test_retained_writer_replaces_a_file_where_the_filesystem_has_no_fallocate(tmp_path, content):
    (tmp_path / "note.txt").write_bytes(b"original content\n" * 300)

    written = _write_with_file_size_limit(
        tmp_path, "note.txt", content, limit=20_000, prefix=_NO_FALLOCATE
    )

    assert written.returncode == 0, written.stderr
    assert (tmp_path / "note.txt").read_bytes() == content


def test_retained_writer_reserves_room_where_the_filesystem_has_no_fallocate(tmp_path):
    target = tmp_path / "note.txt"
    target.write_text("original content\n")

    refused = _write_with_file_size_limit(
        tmp_path, "note.txt", b"replacement " * 1000, limit=8192, prefix=_NO_FALLOCATE
    )

    assert refused.returncode == 47, refused.stderr
    assert target.read_text() == "original content\n"


#: What the type check saw before a sibling swapped a FIFO in at the path: the
#: regular file that was there a moment earlier.
_FIFO_SWAPPED_IN_AFTER_THE_CHECK = (
    "import os, stat\n"
    "_stat = os.stat\n"
    "def _stat_before_the_swap(path, *args, **kwargs):\n"
    "    found = _stat(path, *args, **kwargs)\n"
    "    if stat.S_ISFIFO(found.st_mode):\n"
    "        nanoseconds = {'st_mtime_ns': found.st_mtime_ns}\n"
    "        regular = (stat.S_IFREG | 0o664,) + tuple(found)[1:]\n"
    "        return os.stat_result(regular, nanoseconds)\n"
    "    return found\n"
    "os.stat = _stat_before_the_swap\n"
)


@pytest.mark.parametrize("swapped_in", [False, True], ids=["already_there", "swapped_in"])
def test_retained_writer_refuses_a_fifo_without_blocking_on_it(tmp_path, swapped_in):
    """A FIFO with no reader would block the open, and the save, for good."""
    os.mkfifo(tmp_path / "pipe")
    prefix = _FIFO_SWAPPED_IN_AFTER_THE_CHECK if swapped_in else ""

    refused = subprocess.run(
        [sys.executable, "-c", prefix + _WRITE_PROGRAM, str(tmp_path), "pipe", "100"],
        input=b"data",
        capture_output=True,
        check=False,
        timeout=10,
    )

    assert refused.returncode == 49, refused.stderr


@pytest.mark.parametrize("swapped_in", [False, True], ids=["already_there", "swapped_in"])
def test_retained_reader_refuses_a_fifo_without_blocking_on_it(tmp_path, swapped_in):
    """A FIFO with no writer would hold the open, and the read, until the exec's timeout."""
    os.mkfifo(tmp_path / "pipe")
    prefix = _FIFO_SWAPPED_IN_AFTER_THE_CHECK if swapped_in else ""

    refused = subprocess.run(
        [sys.executable, "-c", prefix + _READ_PROGRAM, str(tmp_path), "pipe", "100", "1"],
        capture_output=True,
        check=False,
        timeout=10,
    )

    assert refused.returncode == 49, refused.stderr
    assert json.loads(refused.stdout) == {"error": "workspace path is not a regular file"}


def _read_image(root, relative: str, *, max_bytes: int = 1024):
    result = subprocess.run(
        [sys.executable, "-c", _READ_PROGRAM, str(root), relative, str(max_bytes), "1", "images"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result, json.loads(result.stdout) if result.stdout else None


def test_the_image_read_answers_an_image_past_the_preview_bound(tmp_path):
    raw = b"\x89PNG\r\n\x1a\n" + b"\x00" * 4000
    (tmp_path / "page.png").write_bytes(raw)

    preview_result, preview = _read(tmp_path, "page.png", max_bytes=1024)
    result, image = _read_image(tmp_path, "page.png", max_bytes=8192)

    # The preview returns no partial download of an image past its bound.
    assert preview_result.returncode == 0
    assert preview["truncated"] is True
    assert preview["omitted_reason"] == "too_large"
    assert preview["content"] is None
    assert preview.get("content_base64") is None
    assert result.returncode == 0
    assert image["media_type"] == "image/png"
    assert base64.b64decode(image["content_base64"], validate=True) == raw


@pytest.mark.parametrize(
    "raw",
    [b"\x00\xffbinary", b'<svg onload="alert(1)"/>'],
    ids=["bin", "svg"],
)
def test_the_image_read_answers_nothing_for_a_file_that_is_not_an_image(tmp_path, raw):
    # The name says image; the bytes decide, and the larger bound buys nothing else.
    (tmp_path / "fake.png").write_bytes(raw)

    result, payload = _read_image(tmp_path, "fake.png")

    assert result.returncode == 0
    assert payload["omitted_reason"] == "not_an_image"
    assert payload["content"] is None
    assert payload.get("content_base64") is None


def test_the_image_read_refuses_a_directory(tmp_path):
    (tmp_path / "shots").mkdir()

    result, payload = _read_image(tmp_path, "shots")

    assert result.returncode == 49
    assert payload == {"error": "workspace path is not an image"}


def _images(root, *, since: float = 0.0, max_images: int = 200, max_scan: int = 5000):
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _IMAGES_PROGRAM,
            str(root),
            ARTIFACTS_RELATIVE,
            repr(since),
            str(max_images),
            str(max_scan),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def _shot(path, mtime: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n")
    os.utime(path, (mtime, mtime))


def test_the_artifacts_images_since_a_time_are_listed_newest_first(tmp_path):
    artifacts = tmp_path / ARTIFACTS_RELATIVE
    _shot(artifacts / "old.png", 1_000.0)
    _shot(artifacts / "playwright-mcp" / "page-1.png", 2_000.0)
    _shot(artifacts / "playwright-mcp" / "page-2.JPEG", 3_000.0)
    (artifacts / "trace.zip").write_bytes(b"PK")
    _shot(tmp_path / "outside.png", 4_000.0)

    listed = _images(tmp_path, since=1_500.0)

    assert listed == {
        "images": [
            {
                "path": f"{ARTIFACTS_RELATIVE}/playwright-mcp/page-2.JPEG",
                "size": 8,
                "modified_at": 3_000.0,
            },
            {
                "path": f"{ARTIFACTS_RELATIVE}/playwright-mcp/page-1.png",
                "size": 8,
                "modified_at": 2_000.0,
            },
        ],
        "truncated": False,
    }


def test_a_workspace_without_artifacts_has_no_images(tmp_path):
    assert _images(tmp_path) == {"images": [], "truncated": False}


def test_the_listing_never_follows_a_symlink(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    _shot(elsewhere / "secret.png", 2_000.0)
    artifacts = tmp_path / ARTIFACTS_RELATIVE
    artifacts.mkdir()
    os.symlink(elsewhere, artifacts / "linked-dir")
    os.symlink(elsewhere / "secret.png", artifacts / "linked.png")

    assert _images(tmp_path) == {"images": [], "truncated": False}
    # Nor a symlinked artifacts directory itself.
    (tmp_path / "other").mkdir()
    _shot(tmp_path / "other" / "x.png", 2_000.0)
    for child in artifacts.iterdir():
        child.unlink()
    artifacts.rmdir()
    os.symlink(tmp_path / "other", artifacts)
    assert _images(tmp_path) == {"images": [], "truncated": False}


def test_the_listing_says_when_it_left_images_out(tmp_path):
    artifacts = tmp_path / ARTIFACTS_RELATIVE
    for index in range(5):
        _shot(artifacts / f"s{index}.png", 1_000.0 + index)

    newest = _images(tmp_path, max_images=2)
    scanned = _images(tmp_path, max_scan=3)

    assert [image["path"] for image in newest["images"]] == [
        f"{ARTIFACTS_RELATIVE}/s4.png",
        f"{ARTIFACTS_RELATIVE}/s3.png",
    ]
    assert newest["truncated"] is True
    assert len(scanned["images"]) == 3
    assert scanned["truncated"] is True
