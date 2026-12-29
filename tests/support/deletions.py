"""The steps of a deletion as a host answers them, without a container or an archive."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

KEY = "archives/ü.tar"
_NAMED = {"request_id": "delete-1", "generation": 3, "expected_container_id": "container-shared"}

# -- what the control plane asks, in the order in which it sends it --------------

#: A deletion that has an archive.
DELETION: dict[str, Any] = {**_NAMED, "archive_key": KEY}
#: The archive that the host packed.
PACKED: dict[str, Any] = {"sha256": "a" * 64, "size_bytes": 12}
#: The signed request for one part of it.
PART: dict[str, Any] = {
    "number": 1,
    "url": "https://s3.example/part?signature=x",
    "headers": {"Content-Length": "12", "x-amz-checksum-sha256": "YWJj"},
    "expires_in": 300,
}
DISCARD: dict[str, Any] = {**_NAMED, "sandbox_id": "asbx_shared"}
#: A deletion of a sandbox that records no container.
ABSENT: dict[str, Any] = {
    "request_id": "delete-1",
    "sandbox_id": "asbx_shared",
    "generation": 3,
}

# -- what the host answers ------------------------------------------------------

_OF_THE_REQUEST = {"request_id": "delete-1", "container_id": "container-shared"}
RECEIPT: dict[str, Any] = {**_OF_THE_REQUEST, "archive_key": KEY, **PACKED}


class DeletionSteps:
    """A stand-in for the host's ``SandboxDeletionBackup``, which gives a receipt for each step."""

    def __init__(self, may: Callable[[], None] = lambda: None) -> None:
        self._may = may
        #: What it was asked, by the step's name.
        self.asked: list[tuple[Any, ...]] = []
        self.receipts: dict[str, dict[str, Any]] = {
            "prepare": {
                **RECEIPT,
                "part_bytes": 8,
                "part_sha256s": ["YWJj", "ZGVm"],
                "upload_ids": ["upload-0"],
            },
            "upload": {**RECEIPT, "parts": [{"number": 1, "etag": '"e1"'}]},
            "commit": {**RECEIPT, "deleted": True},
            "abort": {
                **_OF_THE_REQUEST,
                "archive_key": KEY,
                "aborted": True,
                "upload_ids": ["upload-0"],
            },
            "discard": {**_OF_THE_REQUEST, "deleted": True},
            "discard_absent": {**ABSENT, "absent": True},
        }
        #: The containers whose files a move set aside.
        self.set_aside: list[dict[str, Any]] = []
        self.aside = SimpleNamespace(rows=lambda: self.set_aside)

    def _step(self, name: str, *args: Any, **kwargs: Any) -> dict[str, Any]:
        self._may()
        self.asked.append((name, *args, kwargs))
        return dict(self.receipts[name])

    def prepare(self, *args: Any) -> dict[str, Any]:
        return self._step("prepare", *args)

    def upload(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._step("upload", *args, **kwargs)

    def commit(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._step("commit", *args, **kwargs)

    def abort(self, *args: Any) -> dict[str, Any]:
        return self._step("abort", *args)

    def discard(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._step("discard", *args, **kwargs)

    def discard_absent(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return self._step("discard_absent", *args, **kwargs)
