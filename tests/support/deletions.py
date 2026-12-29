"""The steps of a deletion as a host answers them, without a container or an archive."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

from tests.support.host_calls import AnswersCalls

from cloud_agent_shared.contract.manager_deletion import (
    ABORT_DELETION,
    DELETE_ARCHIVED,
    DISCARD_ABSENT,
    DISCARD_SANDBOX,
    PREPARE_ARCHIVE,
    READ_SANDBOX,
    SEND_ARCHIVE,
)
from cloud_agent_shared.contract.manager_host import READ_INVENTORY

if TYPE_CHECKING:
    from collections.abc import Callable

    from tests.support.host_calls import Asked

    from cloud_agent_shared.contract.call import Call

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


def discarded(asked: Asked) -> dict[str, Any]:
    """What a host answers that removed the container it was asked to."""
    return {
        "request_id": asked.request.request_id,
        "container_id": asked.request.expected_container_id,
        "deleted": True,
    }


#: The mock of :class:`OwningHost` that answers each call.
_ANSWERS = {
    READ_INVENTORY: "listing",
    READ_SANDBOX: "state",
    PREPARE_ARCHIVE: "prepare",
    SEND_ARCHIVE: "send_archive",
    DELETE_ARCHIVED: "delete",
    ABORT_DELETION: "abort",
    DISCARD_SANDBOX: "discard",
    DISCARD_ABSENT: "discard_absent",
}


class OwningHost(AnswersCalls):
    """A client for the host that holds a sandbox, with one mock for each of its answers.

    A mock is given the :class:`~tests.support.host_calls.Asked` of the request. Without
    another answer the host is healthy and holds no sandbox.
    """

    def __init__(self, **answers: AsyncMock) -> None:
        assert answers.keys() <= set(_ANSWERS.values())
        self.health = AsyncMock(return_value={})
        self.listing = AsyncMock(return_value={"sandboxes": []})
        self.state = AsyncMock()
        self.prepare = AsyncMock()
        self.send_archive = AsyncMock()
        self.delete = AsyncMock()
        self.abort = AsyncMock()
        self.discard = AsyncMock()
        self.discard_absent = AsyncMock()
        vars(self).update(answers)

    def _method(self, call: Call[Any, Any]) -> Callable[..., Any]:
        method: Callable[..., Any] = getattr(self, _ANSWERS[call])
        return method
