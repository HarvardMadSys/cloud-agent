"""The sink a checkpoint is spooled to."""

from __future__ import annotations

import hashlib
import io

import pytest

from cloud_agent_host.archive.bounded_digest_writer import BoundedDigestWriter
from cloud_agent_shared.errors import SandboxError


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


def test_a_sink_refuses_what_is_not_bytes() -> None:
    sink = BoundedDigestWriter(io.BytesIO(), limits=((8, "over the limit"),), what="x", source="y")
    with pytest.raises(SandboxError, match="y wrote non-bytes data"):
        sink.write("text")  # type: ignore[arg-type]
