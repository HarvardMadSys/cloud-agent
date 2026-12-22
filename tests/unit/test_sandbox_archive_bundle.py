"""Focused tests for the stopped-sandbox archive primitive."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import tarfile
from typing import TYPE_CHECKING, BinaryIO

import pytest

from cloud_agent_host.archive.sandbox_archive_bundle import (
    BoundedDigestWriter,
    spool_sandbox_archive,
)
from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from cloud_agent_host.archive.sandbox_archive_bundle import ArchiveFetcher, ArchivePhase

CONTAINER_PATHS = (
    "/workspace",
    "/agent-state",
    "/home/agent/.freeinference-platform",
)
ARCHIVE_PATHS = (
    "paths/workspace.tar",
    "paths/agent-state.tar",
    "paths/freeinference-platform.tar",
)


def _payloads() -> dict[str, bytes]:
    return {
        "/workspace": b"workspace docker tar\0" * 3,
        "/agent-state": b"agent state docker tar\0" * 2,
        "/home/agent/.freeinference-platform": b"platform docker tar\0",
    }


def _write_bundle(
    out: BinaryIO,
    *,
    phase: ArchivePhase,
    fetch_archive: ArchiveFetcher,
    metadata: dict[str, object] | None = None,
    max_member_bytes: int = 1024 * 1024,
    max_total_bytes: int = 3 * 1024 * 1024,
    compression_level: int = 6,
) -> None:
    with spool_sandbox_archive(
        phase=phase,
        fetch_archive=fetch_archive,
        metadata=metadata or {},
        max_member_bytes=max_member_bytes,
        max_total_bytes=max_total_bytes,
    ) as spooled:
        spooled.write(out, compression_level=compression_level)


def _build(
    payloads: dict[str, bytes],
    *,
    phase: ArchivePhase = "final",
    metadata: dict[str, object] | None = None,
    compression_level: int = 6,
) -> tuple[bytes, list[str]]:
    fetched: list[str] = []

    def fetch(path: str, destination, *, max_bytes: int) -> int:
        fetched.append(path)
        content = payloads[path]
        assert len(content) <= max_bytes
        written = 0
        for offset in range(0, len(content), 7):
            chunk = content[offset : offset + 7]
            written += destination.write(chunk)
        return written

    out = io.BytesIO()
    _write_bundle(
        out,
        phase=phase,
        fetch_archive=fetch,
        metadata=metadata,
        compression_level=compression_level,
    )
    return out.getvalue(), fetched


def _read_bundle(payload: bytes) -> tuple[list[tarfile.TarInfo], dict[str, bytes]]:
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        members = archive.getmembers()
        contents = {}
        for member in members:
            extracted = archive.extractfile(member)
            assert extracted is not None
            contents[member.name] = extracted.read()
    return members, contents


def test_bundle_has_fixed_paths_hashes_sizes_and_normalized_metadata() -> None:
    payloads = _payloads()

    bundle, fetched = _build(
        payloads,
        phase="final",
        metadata={"runtime": "codex", "members": [{"thread": "thr_1"}]},
    )
    members, contents = _read_bundle(bundle)

    assert fetched == list(CONTAINER_PATHS)
    assert [member.name for member in members] == ["manifest.json", *ARCHIVE_PATHS]
    assert all(member.isfile() for member in members)
    assert all(member.mtime == 0 for member in members)
    assert all(member.uid == member.gid == 0 for member in members)
    assert all(member.uname == member.gname == "" for member in members)
    assert members[0].mode & 0o777 == 0o444
    assert all(member.mode & 0o777 == 0o400 for member in members[1:])

    manifest = json.loads(contents["manifest.json"])
    assert manifest["format"] == "cloud-agent-stopped-sandbox"
    assert manifest["format_version"] == 1
    assert manifest["metadata"] == {
        "members": [{"thread": "thr_1"}],
        "runtime": "codex",
    }
    assert manifest["phase"] == "final"
    assert manifest["payload_count"] == 3
    assert manifest["payload_size_bytes"] == sum(map(len, payloads.values()))
    assert [item["container_path"] for item in manifest["payloads"]] == list(CONTAINER_PATHS)
    assert [item["archive_path"] for item in manifest["payloads"]] == list(ARCHIVE_PATHS)
    for archive_path, container_path, item in zip(
        ARCHIVE_PATHS, CONTAINER_PATHS, manifest["payloads"], strict=True
    ):
        inner = payloads[container_path]
        assert contents[archive_path] == inner
        assert item == {
            "archive_path": archive_path,
            "container_path": container_path,
            "content_type": "application/x-tar",
            "disposition": "opaque",
            "sha256": hashlib.sha256(inner).hexdigest(),
            "size_bytes": len(inner),
        }


def test_initial_bundle_fetches_only_workspace() -> None:
    bundle, fetched = _build(_payloads(), phase="initial")
    members, contents = _read_bundle(bundle)
    manifest = json.loads(contents["manifest.json"])

    assert fetched == ["/workspace"]
    assert [member.name for member in members] == ["manifest.json", "paths/workspace.tar"]
    assert manifest["phase"] == "initial"
    assert manifest["payload_count"] == 1
    assert manifest["metadata"] == {}


def test_bundle_is_byte_deterministic_for_equal_inputs() -> None:
    first, _ = _build(_payloads(), metadata={"a": 1, "z": {"b": 2, "c": 3}})
    second, _ = _build(_payloads(), metadata={"z": {"c": 3, "b": 2}, "a": 1})

    assert first == second
    # RFC 1952 MTIME is bytes 4..8 of the gzip header.
    assert first[:2] == b"\x1f\x8b"
    assert first[4:8] == b"\0\0\0\0"


def test_the_level_changes_only_the_compressed_bytes() -> None:
    level_6, _ = _build(_payloads(), compression_level=6)
    level_9, _ = _build(_payloads(), compression_level=9)

    assert level_6 != level_9
    assert gzip.decompress(level_6) == gzip.decompress(level_9)
    # RFC 1952 XFL is byte 8: 2 marks the slowest, best compression (level 9)
    # and 0 the levels between it and the fastest.
    assert (level_6[8], level_9[8]) == (0, 2)


def test_one_spool_writes_every_level_exactly_as_a_fresh_build() -> None:
    payloads = _payloads()
    fetched: list[str] = []

    def fetch(path: str, destination, *, max_bytes: int) -> int:
        fetched.append(path)
        assert len(payloads[path]) <= max_bytes
        return destination.write(payloads[path])

    written: list[tuple[int, bytes]] = []
    with spool_sandbox_archive(
        phase="final",
        fetch_archive=fetch,
        metadata={},
        max_member_bytes=1024,
        max_total_bytes=4096,
    ) as spooled:
        for level in (6, 9, 6):
            out = io.BytesIO()
            spooled.write(out, compression_level=level)
            written.append((level, out.getvalue()))

    assert fetched == list(CONTAINER_PATHS)
    for level, bundle in written:
        assert bundle == _build(payloads, compression_level=level)[0]
    assert written[0][1] == written[2][1]
    assert written[0][1] != written[1][1]


def test_inner_tar_names_are_opaque_and_cannot_escape_the_outer_bundle() -> None:
    inner = io.BytesIO()
    with tarfile.open(fileobj=inner, mode="w") as archive:
        traversal = tarfile.TarInfo("../../outside")
        traversal.size = 6
        archive.addfile(traversal, io.BytesIO(b"secret"))
        symlink = tarfile.TarInfo("absolute-link")
        symlink.type = tarfile.SYMTYPE
        symlink.linkname = "/etc/passwd"
        archive.addfile(symlink)
    payloads = dict.fromkeys(CONTAINER_PATHS, inner.getvalue())

    bundle, _ = _build(payloads)
    members, contents = _read_bundle(bundle)

    assert [member.name for member in members] == ["manifest.json", *ARCHIVE_PATHS]
    assert all(member.isfile() for member in members)
    assert contents["paths/workspace.tar"] == inner.getvalue()
    assert "../../outside" not in contents
    assert "absolute-link" not in contents


def test_member_limit_refuses_before_writing_the_outer_bundle() -> None:
    out = io.BytesIO()

    def fetch(_path: str, destination, *, max_bytes: int) -> int:
        assert max_bytes == 4
        return destination.write(b"12345")

    with pytest.raises(SandboxError, match=r"'/workspace'.*4-byte member limit"):
        _write_bundle(
            out,
            phase="final",
            fetch_archive=fetch,
            max_member_bytes=4,
            max_total_bytes=100,
        )

    assert out.getvalue() == b""


def test_total_limit_is_enforced_across_path_archives() -> None:
    out = io.BytesIO()

    def fetch(_path: str, destination, *, max_bytes: int) -> int:
        assert max_bytes == 4
        return destination.write(b"1234")

    with pytest.raises(SandboxError, match="10-byte total limit"):
        _write_bundle(
            out,
            phase="final",
            fetch_archive=fetch,
            max_member_bytes=4,
            max_total_bytes=10,
        )

    assert out.getvalue() == b""


def test_fetch_failure_after_a_partial_stream_leaves_output_untouched() -> None:
    def fetch(path: str, destination, *, max_bytes: int) -> int:
        assert max_bytes > 0
        if path == "/agent-state":
            destination.write(b"partial")
            raise OSError("connection closed")
        return destination.write(b"valid")

    out = io.BytesIO()
    with pytest.raises(SandboxError, match=r"'/agent-state'.*connection closed"):
        _write_bundle(out, phase="final", fetch_archive=fetch)

    assert out.getvalue() == b""


def test_a_restarted_sink_holds_and_hashes_only_what_follows() -> None:
    stream = io.BytesIO()
    sink = BoundedDigestWriter(stream, limits=((8, "over the limit"),), what="x", source="y")
    sink.write(b"abandon")

    sink.restart()
    sink.write(b"kept")

    assert stream.getvalue() == b"kept"
    assert (sink.size, sink.sha256) == (4, hashlib.sha256(b"kept").hexdigest())
    # The limit counts from the restart too.
    with pytest.raises(SandboxError, match="over the limit"):
        sink.write(b"fives")


def test_empty_or_non_byte_fetch_stream_is_refused() -> None:
    with pytest.raises(SandboxError, match=r"'/workspace' is empty"):
        _write_bundle(
            io.BytesIO(),
            phase="final",
            fetch_archive=lambda _path, _destination, *, max_bytes: 0,
        )

    def writes_text(_path: str, destination, *, max_bytes: int) -> int:
        assert max_bytes > 0
        return destination.write("not bytes")

    with pytest.raises(SandboxError, match="wrote non-bytes"):
        _write_bundle(
            io.BytesIO(),
            phase="final",
            fetch_archive=writes_text,
        )


def test_final_bundle_omits_missing_optional_platform_path() -> None:
    payloads = _payloads()
    fetched: list[str] = []

    def fetch(path: str, destination, *, max_bytes: int) -> int:
        fetched.append(path)
        if path == "/home/agent/.freeinference-platform":
            raise FileNotFoundError(path)
        content = payloads[path]
        assert len(content) <= max_bytes
        return destination.write(content)

    out = io.BytesIO()
    _write_bundle(out, phase="final", fetch_archive=fetch)
    members, contents = _read_bundle(out.getvalue())
    manifest = json.loads(contents["manifest.json"])

    assert fetched == list(CONTAINER_PATHS)
    assert [member.name for member in members] == [
        "manifest.json",
        "paths/workspace.tar",
        "paths/agent-state.tar",
    ]
    assert manifest["payload_count"] == 2
    assert [item["container_path"] for item in manifest["payloads"]] == list(CONTAINER_PATHS[:2])


def test_missing_required_path_and_partially_written_optional_path_are_refused() -> None:
    def missing_required(_path: str, _destination, *, max_bytes: int) -> int:
        assert max_bytes > 0
        raise FileNotFoundError

    with pytest.raises(SandboxError, match=r"required.*'/workspace'.*missing"):
        _write_bundle(
            io.BytesIO(),
            phase="initial",
            fetch_archive=missing_required,
        )

    def partial_optional(path: str, destination, *, max_bytes: int) -> int:
        assert max_bytes > 0
        if path == "/home/agent/.freeinference-platform":
            destination.write(b"partial")
            raise FileNotFoundError
        return destination.write(b"tar")

    with pytest.raises(SandboxError, match="disappeared after streaming bytes"):
        _write_bundle(
            io.BytesIO(),
            phase="final",
            fetch_archive=partial_optional,
        )


def test_fetch_callback_must_report_the_exact_written_size() -> None:
    def wrong_size(_path: str, destination, *, max_bytes: int) -> int:
        assert max_bytes > 0
        destination.write(b"tar")
        return 2

    with pytest.raises(SandboxError, match="reported 2 bytes after writing 3"):
        _write_bundle(
            io.BytesIO(),
            phase="initial",
            fetch_archive=wrong_size,
        )
