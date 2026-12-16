"""What a host may ask the control plane to sign, and what each signed request says.

``plan_operation`` reads the object out of its key and checks every value the
request would carry against that object and the policy; ``first_refusal``
then asks the store whether this host holds what the operation needs. The
store's answers are SQL and are tested against Postgres in the ``dbtest``
tier; here they are a fake that records each question, so these tests say
which question each operation asks.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from cloud_agent.sandbox_archive.archive_requests import (
    ArchiveRequestRefused,
    first_refusal,
    plan_operation,
)
from cloud_agent.schemas.archive_requests import (
    MAX_ARCHIVE_OPERATIONS,
    ArchiveOperation,
    ArchiveRequestsRequest,
)
from cloud_agent_host.archive.sandbox_archive_s3 import (
    lifecycle_object_key,
)
from cloud_agent_shared.environment_snapshots import owner_hash, snapshot_object_key
from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key
from cloud_agent_shared.sandbox_archive_settings import MAX_ARCHIVE_BYTES, SandboxArchivePolicy

MIB = 1024 * 1024
OWNER = "123456789012"
KMS_KEY = f"arn:aws:kms:us-west-2:{OWNER}:key/00000000-0000-0000-0000-000000000000"
POLICY = SandboxArchivePolicy(
    enabled=True,
    bucket="archive-bucket",
    region="us-west-2",
    kms_key_arn=KMS_KEY,
    expected_bucket_owner=OWNER,
    max_archive_bytes=64 * MIB,
    multipart_threshold_bytes=8 * MIB,
    multipart_part_bytes=8 * MIB,
    revision=3,
)
ACCESS_KEY_POLICY = SandboxArchivePolicy(
    enabled=True,
    bucket="archive-bucket",
    region="us-west-2",
    aws_access_key_id="AKIAIOSFODNN7EXAMPLE",
    aws_secret_access_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    revision=3,
)

NAMESPACE = hashlib.sha256(b"cloud-agent-host").hexdigest()
SANDBOX = "asbx_archive"
SANDBOX_SHA256 = hashlib.sha256(SANDBOX.encode()).hexdigest()
INITIAL = lifecycle_object_key(
    namespace_sha256=NAMESPACE, sandbox_sha256=SANDBOX_SHA256, generation=2, phase="initial"
)
FINAL = lifecycle_object_key(
    namespace_sha256=NAMESPACE, sandbox_sha256=SANDBOX_SHA256, generation=2, phase="final"
)
CHECKPOINT = checkpoint_object_key(sandbox_id=SANDBOX, generation=2, checkpoint_id="c" * 32)
SNAPSHOT_ID = "e" * 32
SNAPSHOT = snapshot_object_key(owner_hash("alice"), SNAPSHOT_ID)

BODY = b"archive bytes"
DIGEST = hashlib.sha256(BODY).hexdigest()
CHECKSUM = base64.b64encode(hashlib.sha256(BODY).digest()).decode()

_OPERATION = TypeAdapter(ArchiveOperation)


def _metadata(phase: str, *, size: int = len(BODY), digest: str = DIGEST) -> dict[str, str]:
    return {
        "archive-phase": phase,
        "archive-format": "oci-layer-archive-v1" if phase == "checkpoint" else "tar-gzip-v1",
        "archive-size-bytes": str(size),
        "archive-sha256": digest,
    }


def _put(key: str, phase: str, **changes: Any) -> dict[str, Any]:
    operation = {
        "action": "put_object",
        "key": key,
        "content_length": len(BODY),
        "content_type": "application/x-tar" if phase == "checkpoint" else "application/gzip",
        "metadata": _metadata(phase),
        "checksum_sha256": CHECKSUM,
        "if_none_match": phase != "final",
    }
    return {**operation, **changes}


def _plan(operation: dict[str, Any], policy: SandboxArchivePolicy = POLICY):
    return plan_operation(_OPERATION.validate_python(operation), policy)


def _refusal(operation: dict[str, Any], policy: SandboxArchivePolicy = POLICY) -> str:
    with pytest.raises(ArchiveRequestRefused) as refused:
        _plan(operation, policy)
    return refused.value.reason


# ── What is signed ─────────────────────────────────────────────────────


def test_a_single_write_signs_its_object_condition_checksum_and_encryption() -> None:
    planned = _plan(_put(CHECKPOINT, "checkpoint"))

    assert (planned.entitlement, planned.target.kind) == ("write", "checkpoint")
    assert planned.signing.client_method == "put_object"
    assert planned.signing.http_method == "PUT"
    assert planned.signing.needs_versioning is True
    assert planned.signing.params == {
        "Bucket": "archive-bucket",
        "Key": CHECKPOINT,
        "ExpectedBucketOwner": OWNER,
        "ContentType": "application/x-tar",
        "Metadata": _metadata("checkpoint"),
        "ServerSideEncryption": "aws:kms",
        "SSEKMSKeyId": KMS_KEY,
        "IfNoneMatch": "*",
        "ContentLength": len(BODY),
        "ChecksumAlgorithm": "SHA256",
        "ChecksumSHA256": CHECKSUM,
    }


def test_an_access_key_policy_writes_with_s3_managed_encryption_and_no_owner() -> None:
    params = _plan(_put(FINAL, "final"), ACCESS_KEY_POLICY).signing.params

    assert params["ServerSideEncryption"] == "AES256"
    assert "SSEKMSKeyId" not in params
    assert "ExpectedBucketOwner" not in params
    # A final stop replaces the last one; S3 keeps the version it replaces.
    assert "IfNoneMatch" not in params


def test_the_host_names_no_bucket_encryption_or_owner() -> None:
    for extra in ({"bucket": "elsewhere"}, {"sse": "none"}, {"expected_bucket_owner": "1" * 12}):
        with pytest.raises(ValidationError):
            _OPERATION.validate_python(_put(CHECKPOINT, "checkpoint", **extra))


def test_each_multipart_step_is_signed_for_its_upload() -> None:
    create = _plan(
        {
            "action": "create_multipart_upload",
            "key": INITIAL,
            "content_type": "application/gzip",
            "metadata": _metadata("initial", size=20 * MIB),
        }
    )
    part = _plan(
        {
            "action": "upload_part",
            "key": INITIAL,
            "upload_id": "upload-1",
            "part_number": 3,
            "content_length": 4 * MIB,
            "checksum_sha256": CHECKSUM,
        }
    )
    complete = _plan(
        {
            "action": "complete_multipart_upload",
            "key": INITIAL,
            "upload_id": "upload-1",
            "if_none_match": True,
        }
    )
    abort = _plan({"action": "abort_multipart_upload", "key": INITIAL, "upload_id": "upload-1"})

    assert create.signing.params["Metadata"]["archive-size-bytes"] == str(20 * MIB)
    assert create.signing.params["ChecksumAlgorithm"] == "SHA256"
    assert create.signing.params["ServerSideEncryption"] == "aws:kms"
    assert part.signing.params == {
        "Bucket": "archive-bucket",
        "Key": INITIAL,
        "ExpectedBucketOwner": OWNER,
        "UploadId": "upload-1",
        "PartNumber": 3,
        "ContentLength": 4 * MIB,
        "ChecksumAlgorithm": "SHA256",
        "ChecksumSHA256": CHECKSUM,
    }
    assert complete.signing.params["IfNoneMatch"] == "*"
    assert (create.signing.needs_versioning, complete.signing.needs_versioning) == (True, True)
    assert (part.signing.needs_versioning, abort.signing.needs_versioning) == (False, False)
    assert abort.signing.http_method == "DELETE"
    assert {create.entitlement, part.entitlement, complete.entitlement, abort.entitlement} == {
        "write"
    }


def test_reads_name_their_version_range_and_entity_tag() -> None:
    planned = _plan(
        {
            "action": "get_object",
            "key": CHECKPOINT,
            "version_id": "version-7",
            "range": "bytes=0-1023",
            "if_match": '"etag"',
        }
    )

    assert planned.entitlement == "restore"
    assert planned.version_id == "version-7"
    assert planned.signing.params == {
        "Bucket": "archive-bucket",
        "Key": CHECKPOINT,
        "ExpectedBucketOwner": OWNER,
        "VersionId": "version-7",
        "Range": "bytes=0-1023",
        "IfMatch": '"etag"',
    }
    assert _plan({"action": "get_object", "key": SNAPSHOT, "version_id": "v1"}).entitlement == "use"


@pytest.mark.parametrize("key", [CHECKPOINT, SNAPSHOT])
@pytest.mark.parametrize("version", [None, "null", "NULL"])
def test_a_read_without_its_recorded_version_is_refused(key: str, version: str | None) -> None:
    """Without a version S3 serves whatever the key holds now, not what was recorded."""
    read = {"action": "get_object", "key": key, "range": "bytes=0-1023"}
    if version is not None:
        read["version_id"] = version
    assert "version" in _refusal(read)


def test_only_an_environment_snapshot_is_deleted_by_a_host() -> None:
    planned = _plan({"action": "delete_object", "key": SNAPSHOT, "version_id": "v1"})

    assert planned.entitlement == "delete"
    assert planned.signing.params["VersionId"] == "v1"
    for key in (CHECKPOINT, INITIAL, FINAL):
        assert "not allowed" in _refusal({"action": "delete_object", "key": key})


def test_no_host_reads_a_lifecycle_archive() -> None:
    for key in (INITIAL, FINAL):
        assert "not allowed" in _refusal({"action": "get_object", "key": key})


# ── What is refused before any entitlement is read ─────────────────────


@pytest.mark.parametrize(
    "key",
    [
        "cloud-agent/sandbox/deletion/v1/" + "a" * 64 + "/backup.tar.gz",
        "cloud-agent/sandbox/v1/" + "a" * 64 + "/../../escape.tar.gz",
        "other-prefix/v2/" + "a" * 64 + "/g1/" + "c" * 32 + ".oci.tar",
        CHECKPOINT + ".extra",
    ],
)
def test_a_key_outside_the_archive_grammar_is_refused(key: str) -> None:
    assert _refusal({"action": "head_object", "key": key}) == "the key is not an archive object key"


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"content_type": "application/gzip"}, "content type"),
        ({"metadata": _metadata("initial")}, "phase or format"),
        ({"metadata": {**_metadata("checkpoint"), "archive-format": "tar-gzip-v1"}}, "format"),
        ({"metadata": _metadata("checkpoint", size=len(BODY) + 1)}, "length"),
        ({"metadata": _metadata("checkpoint", size=MAX_ARCHIVE_BYTES + 1)}, "than any archive"),
        ({"checksum_sha256": base64.b64encode(b"\0" * 32).decode()}, "checksum"),
        ({"if_none_match": False}, "only if absent"),
        ({"content_length": 64 * MIB + 1}, "in parts"),
    ],
)
def test_a_write_that_does_not_fit_its_object_or_any_archive_is_refused(
    changes: dict[str, Any], reason: str
) -> None:
    operation = _put(CHECKPOINT, "checkpoint", **changes)
    if "content_length" in changes:
        operation["metadata"] = _metadata("checkpoint", size=changes["content_length"])

    assert reason in _refusal(operation)


def test_a_final_stop_is_not_written_only_if_absent() -> None:
    assert "only if absent" in _refusal(_put(FINAL, "final", if_none_match=True))
    assert "only if absent" in _refusal(
        {
            "action": "complete_multipart_upload",
            "key": FINAL,
            "upload_id": "upload-1",
            "if_none_match": True,
        }
    )
    assert "only if absent" in _refusal(
        {"action": "complete_multipart_upload", "key": CHECKPOINT, "upload_id": "upload-1"}
    )


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"content_length": 64 * MIB + 1}, "part size"),
        # The largest archive in the smallest parts S3 takes.
        ({"part_number": 821}, "largest archive"),
    ],
)
def test_a_part_outside_any_archives_shape_is_refused(changes: dict[str, Any], reason: str) -> None:
    operation = {
        "action": "upload_part",
        "key": CHECKPOINT,
        "upload_id": "upload-1",
        "part_number": 8,
        "content_length": 8 * MIB,
        "checksum_sha256": CHECKSUM,
        **changes,
    }

    assert reason in _refusal(operation)


def test_sizes_a_shrunken_policy_no_longer_uses_are_still_signed() -> None:
    """An upload finishes under the revision it began with, whose limits may be larger."""
    large = 32 * MIB
    put = _put(
        CHECKPOINT,
        "checkpoint",
        content_length=large,
        metadata=_metadata("checkpoint", size=large),
    )
    part = {
        "action": "upload_part",
        "key": CHECKPOINT,
        "upload_id": "upload-1",
        "part_number": 100,
        "content_length": large,
        "checksum_sha256": CHECKSUM,
    }

    # The policy's threshold and part size are 8 MiB, and its largest archive 64.
    assert _plan(put).signing.params["ContentLength"] == large
    assert _plan(part).signing.params["PartNumber"] == 100


@pytest.mark.parametrize("byte_range", ["bytes=10-9", f"bytes=0-{MAX_ARCHIVE_BYTES}"])
def test_a_range_outside_any_archive_is_refused(byte_range: str) -> None:
    read = {"action": "get_object", "key": CHECKPOINT, "version_id": "v1", "range": byte_range}
    assert "range" in _refusal(read)


@pytest.mark.parametrize(
    "operation",
    [
        {"action": "get_object", "key": CHECKPOINT, "range": "bytes=0-"},
        {
            "action": "upload_part",
            "key": CHECKPOINT,
            "upload_id": "u",
            "part_number": 0,
            "content_length": 1,
            "checksum_sha256": CHECKSUM,
        },
        {**_put(CHECKPOINT, "checkpoint"), "if_none_match": "true"},
        {"action": "copy_object", "key": CHECKPOINT},
    ],
)
def test_malformed_operations_never_reach_planning(operation: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _OPERATION.validate_python(operation)


def test_a_batch_is_bounded_and_names_the_bucket_its_receipts_will() -> None:
    head = {"action": "head_object", "key": CHECKPOINT}
    ArchiveRequestsRequest.model_validate({"bucket": "archive-bucket", "operations": [head]})
    for body in (
        {"bucket": "archive-bucket", "operations": []},
        {"bucket": "archive-bucket", "operations": [head] * (MAX_ARCHIVE_OPERATIONS + 1)},
        {"operations": [head]},
        {"bucket": "Archive_Bucket", "operations": [head]},
        {"bucket": "archive-bucket", "revision": 3, "operations": [head]},
    ):
        with pytest.raises(ValidationError):
            ArchiveRequestsRequest.model_validate(body)


# ── What the host must hold ────────────────────────────────────────────


class RecordingAccess:
    """Answers each entitlement question as configured, recording it."""

    def __init__(self, **answers: bool) -> None:
        self.answers = answers
        self.asked: list[tuple[str, dict[str, Any]]] = []

    def __getattr__(self, name: str):
        async def answer(**kwargs: Any) -> bool:
            self.asked.append((name, kwargs))
            return self.answers.get(name, True)

        return answer


async def _first_refusal(access: RecordingAccess, *operations: dict[str, Any]):
    return await first_refusal(access, "runner-a", [_plan(op) for op in operations])


async def test_a_lifecycle_write_needs_the_sandbox_at_its_generation_and_the_hosts_namespace():
    access = RecordingAccess()

    assert await _first_refusal(access, _put(INITIAL, "initial")) is None
    assert access.asked == [
        (
            "holds_sandbox",
            {"host": "runner-a", "sandbox_sha256": SANDBOX_SHA256, "generation": 2},
        ),
        ("pin_archive_namespace", {"host": "runner-a", "namespace_sha256": NAMESPACE}),
    ]

    other_namespace = RecordingAccess(pin_archive_namespace=False)
    refused = await _first_refusal(other_namespace, _put(INITIAL, "initial"))
    assert refused is not None and "namespace" in refused[1]
    assert [name for name, _ in other_namespace.asked] == [
        "holds_sandbox",
        "pin_archive_namespace",
    ]


async def test_a_refused_request_records_no_namespace():
    # The pin records a host's first namespace, so it is asked only once the
    # whole batch has passed every other check.
    not_held = RecordingAccess(holds_sandbox=False)
    refused = await _first_refusal(not_held, _put(INITIAL, "initial"))
    assert (
        refused is not None
        and refused[1] == "this host does not hold that sandbox at that generation"
    )
    assert [name for name, _ in not_held.asked] == ["holds_sandbox"]

    later_refused = RecordingAccess(building_snapshot=False)
    refused = await _first_refusal(
        later_refused, _put(INITIAL, "initial"), _put(SNAPSHOT, "checkpoint")
    )
    assert refused is not None and refused[0].target.key == SNAPSHOT
    assert [name for name, _ in later_refused.asked] == ["holds_sandbox", "building_snapshot"]


async def test_a_batch_naming_two_namespaces_is_refused_before_either_is_recorded():
    elsewhere = lifecycle_object_key(
        namespace_sha256=hashlib.sha256(b"another-project").hexdigest(),
        sandbox_sha256=SANDBOX_SHA256,
        generation=2,
        phase="final",
    )
    access = RecordingAccess()

    refused = await _first_refusal(access, _put(INITIAL, "initial"), _put(elsewhere, "final"))

    assert refused is not None and refused[0].target.key == elsewhere
    assert refused[1] == "the batch names more than one namespace"
    assert "pin_archive_namespace" not in [name for name, _ in access.asked]


async def test_the_parts_of_a_lifecycle_upload_ask_for_its_namespace_once():
    part = {
        "action": "upload_part",
        "key": INITIAL,
        "upload_id": "upload-1",
        "content_length": MIB,
        "checksum_sha256": CHECKSUM,
    }
    access = RecordingAccess()

    parts = [{**part, "part_number": number} for number in range(1, 4)]
    assert await _first_refusal(access, *parts) is None

    assert [name for name, _ in access.asked] == ["holds_sandbox", "pin_archive_namespace"]


async def test_a_checkpoint_write_needs_the_sandbox_and_no_namespace():
    access = RecordingAccess(holds_sandbox=False)

    refused = await _first_refusal(access, _put(CHECKPOINT, "checkpoint"))

    assert (
        refused is not None
        and refused[1] == "this host does not hold that sandbox at that generation"
    )
    assert [name for name, _ in access.asked] == ["holds_sandbox"]


async def test_a_snapshot_write_needs_the_build_of_that_snapshot_for_that_owner():
    access = RecordingAccess(building_snapshot=False)

    refused = await _first_refusal(access, _put(SNAPSHOT, "checkpoint"))

    assert refused is not None and "building" in refused[1]
    assert access.asked == [
        (
            "building_snapshot",
            {"host": "runner-a", "owner_sha256": owner_hash("alice"), "snapshot_id": SNAPSHOT_ID},
        )
    ]


async def test_reads_and_deletes_ask_for_the_exact_key_and_version():
    access = RecordingAccess()

    await _first_refusal(
        access,
        {"action": "get_object", "key": CHECKPOINT, "version_id": "version-7"},
        {"action": "get_object", "key": SNAPSHOT, "version_id": "v1"},
        {"action": "delete_object", "key": SNAPSHOT, "version_id": "v1"},
    )

    assert access.asked == [
        (
            "restoring_checkpoint",
            {"host": "runner-a", "key": CHECKPOINT, "version_id": "version-7"},
        ),
        (
            "usable_snapshot",
            {"host": "runner-a", "snapshot_id": SNAPSHOT_ID, "key": SNAPSHOT, "version_id": "v1"},
        ),
        (
            "deleting_snapshot",
            {"host": "runner-a", "snapshot_id": SNAPSHOT_ID, "key": SNAPSHOT, "version_id": "v1"},
        ),
    ]


@pytest.mark.parametrize(
    ("question", "operation", "reason"),
    [
        (
            "restoring_checkpoint",
            {"action": "get_object", "key": CHECKPOINT, "version_id": "v1"},
            "restoring",
        ),
        (
            "usable_snapshot",
            {"action": "get_object", "key": SNAPSHOT, "version_id": "v1"},
            "live attempt",
        ),
        ("deleting_snapshot", {"action": "delete_object", "key": SNAPSHOT}, "deletion"),
    ],
)
async def test_each_read_or_delete_is_refused_without_its_entitlement(
    question: str, operation: dict[str, Any], reason: str
):
    refused = await _first_refusal(RecordingAccess(**{question: False}), operation)

    assert refused is not None and reason in refused[1]


async def test_a_batch_asks_once_per_object_and_stops_at_the_first_refusal():
    part = {
        "action": "upload_part",
        "key": CHECKPOINT,
        "upload_id": "upload-1",
        "content_length": MIB,
        "checksum_sha256": CHECKSUM,
    }
    access = RecordingAccess()
    parts = [{**part, "part_number": number} for number in range(1, 5)]

    assert await _first_refusal(access, *parts) is None
    assert [name for name, _ in access.asked] == ["holds_sandbox"]

    refusing = RecordingAccess(building_snapshot=False)
    refused = await _first_refusal(
        refusing,
        parts[0],
        _put(SNAPSHOT, "checkpoint"),
        {"action": "get_object", "key": SNAPSHOT, "version_id": "v1"},
    )
    assert refused is not None and refused[0].target.key == SNAPSHOT
    assert [name for name, _ in refusing.asked] == ["holds_sandbox", "building_snapshot"]
