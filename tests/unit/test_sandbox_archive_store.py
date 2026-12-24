"""S3 archive capabilities attest immutable complete bytes before deletion."""

from __future__ import annotations

import base64
import hashlib
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import boto3
import pytest
from botocore.config import Config
from botocore.exceptions import ClientError

from cloud_agent.sandbox_archive import sandbox_archive
from cloud_agent.sandbox_archive.sandbox_archive import (
    DELETION_ARCHIVE_PREFIX,
    ArchiveParts,
    S3SandboxArchiveStore,
    SandboxArchiveConfiguration,
    SandboxArchiveError,
    SandboxArchiveMissing,
    SandboxArchiveUnavailable,
    SandboxArchiveVerificationError,
)
from cloud_agent.schemas.archive_requests import ARCHIVE_REQUEST_EXPIRES_S
from cloud_agent_host.archive.deletion_upload import ARCHIVE_PART_BYTES
from cloud_agent_shared.sandbox_archive_settings import (
    MAX_DELETION_ARCHIVE_BYTES,
    MAX_MULTIPART_PARTS,
    MIN_MULTIPART_PART_BYTES,
    SandboxArchivePolicy,
    SandboxArchivePolicyError,
)

DIGEST = hashlib.sha256(b"archive").hexdigest()
CHECKSUM = base64.b64encode(bytes.fromhex(DIGEST)).decode("ascii")
SIZE = 7
#: The same seven bytes, split after the fourth.
PARTS = ArchiveParts(
    DIGEST,
    SIZE,
    4,
    tuple(base64.b64encode(hashlib.sha256(part).digest()).decode() for part in (b"arch", b"ive")),
)
KEY = "cloud-agent/sandbox/deletion/sandbox-one/request-one/archive.tar"
ACCESS_KEY_ID = "AKIAIOSFODNN7EXAMPLE"
SECRET_ACCESS_KEY = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"


def policy(**values) -> SandboxArchivePolicy:
    return SandboxArchivePolicy(
        **{
            "enabled": True,
            "bucket": "archive-bucket",
            "region": "us-east-2",
            "aws_access_key_id": ACCESS_KEY_ID,
            "aws_secret_access_key": SECRET_ACCESS_KEY,
            **values,
        }
    )


class PolicySource:
    """The one host-pool read the store makes."""

    def __init__(self, stored: SandboxArchivePolicy | Exception):
        self.stored = stored

    async def sandbox_archive_policy(self) -> SandboxArchivePolicy:
        if isinstance(self.stored, Exception):
            raise self.stored
        return self.stored


def store(**configuration):
    client = MagicMock()
    client.generate_presigned_url.return_value = "https://s3.example/scoped-upload"
    client.head_object.return_value = {
        "ContentLength": SIZE,
        "ChecksumSHA256": CHECKSUM,
        "ChecksumType": "FULL_OBJECT",
        "VersionId": "version-one",
    }
    return S3SandboxArchiveStore(
        SandboxArchiveConfiguration(bucket="archive-bucket", **configuration), client=client
    ), client


async def test_each_part_is_signed_for_its_exact_checksum_and_byte_length():
    archives, client = store()
    [last] = await archives.sign_parts(KEY, "upload-one", PARTS, [2])
    assert last == {
        "number": 2,
        "url": "https://s3.example/scoped-upload",
        "headers": {"Content-Length": "3", "x-amz-checksum-sha256": PARTS.part_sha256s[1]},
        "expires_in": ARCHIVE_REQUEST_EXPIRES_S,
    }
    client.generate_presigned_url.assert_called_once_with(
        "upload_part",
        Params={
            "Bucket": "archive-bucket",
            "Key": KEY,
            "UploadId": "upload-one",
            "PartNumber": 2,
            "ContentLength": 3,
            "ChecksumSHA256": PARTS.part_sha256s[1],
        },
        ExpiresIn=ARCHIVE_REQUEST_EXPIRES_S,
        HttpMethod="PUT",
    )
    assert archives.key_for("sandbox-one", "request-one") == KEY
    assert archives.key_for("sandbox-one", "request-two") != KEY
    assert archives.key_for("sandbox/two", "request/three") == (
        f"{DELETION_ARCHIVE_PREFIX}/sandbox%2Ftwo/request%2Fthree/archive.tar"
    )


async def test_the_object_is_created_only_whole_and_only_where_none_is():
    archives, client = store()
    client.create_multipart_upload.return_value = {"UploadId": "upload-one"}
    assert await archives.start_upload(KEY) == "upload-one"
    client.create_multipart_upload.assert_called_once_with(
        Bucket="archive-bucket",
        Key=KEY,
        ContentType="application/octet-stream",
        ChecksumAlgorithm="SHA256",
    )
    await archives.complete_upload(KEY, "upload-one", PARTS, {2: "etag-2", 1: "etag-1"})
    client.complete_multipart_upload.assert_called_once_with(
        Bucket="archive-bucket",
        Key=KEY,
        UploadId="upload-one",
        MultipartUpload={
            "Parts": [
                {"PartNumber": 1, "ETag": "etag-1", "ChecksumSHA256": PARTS.part_sha256s[0]},
                {"PartNumber": 2, "ETag": "etag-2", "ChecksumSHA256": PARTS.part_sha256s[1]},
            ]
        },
        MpuObjectSize=SIZE,
        IfNoneMatch="*",
    )
    client.abort_multipart_upload.assert_not_called()


async def test_sdk_signature_requires_all_upload_headers_without_any_s3_request():
    client = boto3.client(
        "s3",
        region_name="us-east-1",
        aws_access_key_id="test-access",
        aws_secret_access_key="test-secret",
        config=Config(signature_version="s3v4"),
    )
    archives = S3SandboxArchiveStore(
        SandboxArchiveConfiguration(bucket="archive-bucket"), client=client
    )
    [part] = await archives.sign_parts(KEY, "upload-one", PARTS, [1])
    query = parse_qs(urlsplit(part["url"]).query)
    assert query["X-Amz-SignedHeaders"] == ["content-length;host;x-amz-checksum-sha256"]
    assert query["X-Amz-Expires"] == [str(ARCHIVE_REQUEST_EXPIRES_S)]


async def test_an_upload_is_signed_for_the_buckets_regional_endpoint():
    """The global endpoint refuses a bucket in a region opened since 2019, as this one was."""
    archives = S3SandboxArchiveStore(
        SandboxArchiveConfiguration.from_policy(policy(region="ap-southeast-3"))
    )
    [part] = await archives.sign_parts(KEY, "upload-one", PARTS, [1])
    assert urlsplit(part["url"]).hostname == "archive-bucket.s3.ap-southeast-3.amazonaws.com"


def receipt(**changed):
    """What a host answers once it packed the archive."""
    return {
        "sha256": DIGEST,
        "size_bytes": SIZE,
        "part_bytes": 4,
        "part_sha256s": list(PARTS.part_sha256s),
    } | changed


@pytest.mark.parametrize("size", [0, True, MAX_DELETION_ARCHIVE_BYTES + 1])
def test_an_archive_over_the_limit_is_refused(size):
    with pytest.raises(SandboxArchiveError, match="100 GiB"):
        ArchiveParts.from_receipt(receipt(size_bytes=size))


def test_an_archive_of_exactly_the_limit_fits_the_parts_s3_allows():
    count = MAX_DELETION_ARCHIVE_BYTES // ARCHIVE_PART_BYTES
    archive = ArchiveParts.from_receipt(
        receipt(
            size_bytes=MAX_DELETION_ARCHIVE_BYTES,
            part_bytes=ARCHIVE_PART_BYTES,
            part_sha256s=[CHECKSUM] * count,
        )
    )
    assert count <= MAX_MULTIPART_PARTS and ARCHIVE_PART_BYTES >= MIN_MULTIPART_PART_BYTES
    assert archive.composite_sha256.endswith(f"-{count}")


@pytest.mark.parametrize("digest", ["a" * 63, "g" * 64, None])
def test_an_archive_requires_an_actual_sha256_digest(digest):
    with pytest.raises(SandboxArchiveError, match="SHA-256"):
        ArchiveParts.from_receipt(receipt(sha256=digest))


@pytest.mark.parametrize(
    "changed",
    [
        {"part_sha256s": [CHECKSUM]},
        {"part_sha256s": [CHECKSUM] * 3},
        {"part_sha256s": [CHECKSUM, DIGEST]},
        {"part_sha256s": [CHECKSUM, None]},
        {"part_sha256s": None},
        {"part_bytes": 0},
        {"part_bytes": True},
        {"part_bytes": None},
    ],
)
def test_parts_that_are_not_the_whole_archive_are_refused(changed):
    with pytest.raises(ValueError, match="parts"):
        ArchiveParts.from_receipt(receipt(**changed))


async def test_missing_configuration_is_unavailable_without_sdk_or_credential_lookup(monkeypatch):
    sdk = MagicMock(side_effect=AssertionError("SDK creation must stay lazy"))
    monkeypatch.setattr(sandbox_archive.boto3, "client", sdk)
    archives = S3SandboxArchiveStore(SandboxArchiveConfiguration())
    assert not archives.available
    with pytest.raises(SandboxArchiveUnavailable):
        archives.key_for("sandbox-one", "request-one")
    with pytest.raises(SandboxArchiveUnavailable):
        await archives.start_upload(KEY)
    with pytest.raises(SandboxArchiveUnavailable):
        await archives.verify_archive(KEY, DIGEST, SIZE)
    sdk.assert_not_called()


async def test_the_deployment_archive_policy_is_the_destination_and_credential(monkeypatch):
    archives = await S3SandboxArchiveStore.for_deployment(
        PolicySource(policy(expected_bucket_owner="123456789012"))
    )
    assert archives.available
    configuration = archives.configuration
    assert (
        configuration.bucket,
        configuration.region,
        configuration.expected_bucket_owner,
        configuration.prefix,
    ) == ("archive-bucket", "us-east-2", "123456789012", DELETION_ARCHIVE_PREFIX)
    assert SECRET_ACCESS_KEY not in repr(configuration)

    client = MagicMock()
    client.generate_presigned_url.return_value = "https://s3.example/scoped-upload"
    sdk = MagicMock(return_value=client)
    monkeypatch.setattr(sandbox_archive.boto3, "client", sdk)
    await archives.sign_parts(KEY, "upload-one", PARTS, [1])
    assert sdk.call_args.args == ("s3",)
    kwargs = sdk.call_args.kwargs
    assert set(kwargs) == {"region_name", "config", "aws_access_key_id", "aws_secret_access_key"}
    assert kwargs["region_name"] == "us-east-2"
    assert kwargs["aws_access_key_id"] == ACCESS_KEY_ID
    assert kwargs["aws_secret_access_key"] == SECRET_ACCESS_KEY
    assert kwargs["config"].signature_version == "s3v4"


async def test_a_policy_without_an_access_key_uses_the_standard_aws_chain(monkeypatch):
    workload = policy(
        aws_access_key_id="",
        aws_secret_access_key="",
        kms_key_arn="arn:aws:kms:us-east-2:123456789012:key/example-key",
        expected_bucket_owner="123456789012",
    )
    archives = S3SandboxArchiveStore(SandboxArchiveConfiguration.from_policy(workload))
    client = MagicMock()
    client.generate_presigned_url.return_value = "https://s3.example/scoped-upload"
    sdk = MagicMock(return_value=client)
    monkeypatch.setattr(sandbox_archive.boto3, "client", sdk)
    await archives.sign_parts(KEY, "upload-one", PARTS, [1])
    assert set(sdk.call_args.kwargs) == {"region_name", "config"}


@pytest.mark.parametrize(
    "stored",
    [
        policy(enabled=False),
        SandboxArchivePolicy(),
        # A stored policy that does not parse, or whose key does not open.
        SandboxArchivePolicyError("stored AWS secret access key could not be decrypted"),
    ],
)
async def test_a_disabled_or_unreadable_policy_leaves_deletion_archives_unavailable(stored):
    archives = await S3SandboxArchiveStore.for_deployment(PolicySource(stored))
    assert not archives.available
    assert archives.configuration == SandboxArchiveConfiguration()


async def test_head_attests_checksum_and_size_and_returns_a_durable_receipt():
    archives, client = store()
    receipt = await archives.verify_archive(KEY, DIGEST, SIZE)
    client.head_object.assert_called_once_with(
        Bucket="archive-bucket", Key=KEY, ChecksumMode="ENABLED"
    )
    assert receipt.archive_uri == f"s3://archive-bucket/{KEY}"
    assert receipt.version_id == "version-one"


@pytest.mark.parametrize(
    "remote",
    [
        {"ContentLength": SIZE, "ChecksumSHA256": base64.b64encode(b"x" * 32).decode()},
        {"ContentLength": SIZE + 1, "ChecksumSHA256": CHECKSUM},
        {"ContentLength": True, "ChecksumSHA256": CHECKSUM},
        {"ContentLength": SIZE, "Metadata": {"sha256": DIGEST}, "ETag": DIGEST},
        {"ContentLength": SIZE, "ChecksumSHA256": CHECKSUM, "ChecksumType": "COMPOSITE"},
        {"ChecksumSHA256": CHECKSUM},
    ],
)
async def test_mismatched_incomplete_or_metadata_only_objects_cannot_permit_deletion(remote):
    archives, client = store()
    client.head_object.return_value = remote
    with pytest.raises(SandboxArchiveVerificationError, match="checksum or size"):
        await archives.verify_archive(KEY, DIGEST, SIZE)


def composite(*parts: bytes) -> str:
    digests = b"".join(hashlib.sha256(part).digest() for part in parts)
    return f"{base64.b64encode(hashlib.sha256(digests).digest()).decode()}-{len(parts)}"


async def test_an_archive_stored_in_parts_is_attested_by_the_checksum_over_all_its_parts():
    archives, client = store()
    assert PARTS.composite_sha256 == composite(b"arch", b"ive")
    client.head_object.return_value = {
        "ContentLength": SIZE,
        "ChecksumSHA256": composite(b"arch", b"ive"),
        "ChecksumType": "COMPOSITE",
    }
    assert (
        await archives.verify_archive(KEY, DIGEST, SIZE, PARTS.composite_sha256)
    ).archive_uri == f"s3://archive-bucket/{KEY}"


@pytest.mark.parametrize(
    "remote",
    [
        {"ChecksumSHA256": composite(b"arch", b"ivf")},
        {"ChecksumSHA256": composite(b"ive", b"arch")},
        {"ChecksumSHA256": composite(b"arch")},
        {"ChecksumSHA256": composite(b"arch", b"ive").partition("-")[0]},
        {"ChecksumSHA256": composite(b"arch", b"ive"), "ContentLength": SIZE + 1},
        # A full-object checksum of the same bytes: not what this archive was stored with.
        {"ChecksumSHA256": CHECKSUM, "ChecksumType": "FULL_OBJECT"},
        {"ChecksumSHA256": composite(b"arch", b"ive"), "ChecksumType": "FULL_OBJECT"},
        {"ChecksumSHA256": None, "ETag": PARTS.composite_sha256},
        {"ChecksumSHA256": None, "Metadata": {"sha256": PARTS.composite_sha256}},
    ],
)
async def test_other_parts_or_metadata_never_attest_an_archive_stored_in_parts(remote):
    archives, client = store()
    client.head_object.return_value = {
        "ContentLength": SIZE,
        "ChecksumType": "COMPOSITE",
        **remote,
    }
    with pytest.raises(SandboxArchiveVerificationError, match="checksum or size"):
        await archives.verify_archive(KEY, DIGEST, SIZE, PARTS.composite_sha256)


async def test_head_failure_cannot_return_a_receipt_or_echo_provider_sensitive_text():
    archives, client = store()
    client.head_object.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "provider-sensitive-detail"}}, "HeadObject"
    )
    with pytest.raises(SandboxArchiveError, match="Unable to verify") as error:
        await archives.verify_archive(KEY, DIGEST, SIZE)
    assert "provider-sensitive-detail" not in str(error.value)


@pytest.mark.parametrize(
    "key",
    [
        "other-prefix/sandbox-one/request-one/archive.tar",
        f"{DELETION_ARCHIVE_PREFIX}/sandbox-one/request-one/other-object",
        f"{DELETION_ARCHIVE_PREFIX}/sandbox-one/extra/request-one/archive.tar",
        f"{DELETION_ARCHIVE_PREFIX}/../request-one/archive.tar",
        "s3://user:secret@archive-bucket/sandbox-one/request-one/archive.tar",
        f"s3://archive-bucket/{KEY}?secret=value",
    ],
)
async def test_unknown_scope_and_malformed_receipt_uri_are_rejected_before_s3(key):
    archives, client = store()
    with pytest.raises(SandboxArchiveVerificationError):
        await archives.verify_archive(key, DIGEST, SIZE)
    client.head_object.assert_not_called()


async def test_the_policy_bucket_owner_is_asserted_on_its_own_bucket_only():
    archives, client = store(expected_bucket_owner="123456789012")
    await archives.verify_archive(KEY, DIGEST, SIZE)
    client.head_object.assert_called_once_with(
        Bucket="archive-bucket",
        Key=KEY,
        ChecksumMode="ENABLED",
        ExpectedBucketOwner="123456789012",
    )
    client.head_object.reset_mock()
    # A persisted receipt keeps the bucket and key it was written to, whatever
    # the settings name now.
    old_key = "sandbox-archives/sandbox-one/request-one/archive.tar"
    receipt = await archives.verify_archive(f"s3://original-bucket/{old_key}", DIGEST, SIZE)
    client.head_object.assert_called_once_with(
        Bucket="original-bucket", Key=old_key, ChecksumMode="ENABLED"
    )
    assert receipt.archive_uri == f"s3://original-bucket/{old_key}"


CHECKPOINT_KEY = "cloud-agent/sandbox/v2/sandbox/g1/checkpoint.oci.tar"


async def test_a_checkpoint_is_looked_up_by_the_version_its_record_names():
    archives, client = store(expected_bucket_owner="123456789012")
    await archives.verify_checkpoint(CHECKPOINT_KEY, "version-one", SIZE)
    client.head_object.assert_called_once_with(
        Bucket="archive-bucket",
        Key=CHECKPOINT_KEY,
        VersionId="version-one",
        ExpectedBucketOwner="123456789012",
    )


@pytest.mark.parametrize(
    ("status", "missing"),
    # S3 also answers 403 for a missing object to a credential that may not list the bucket.
    [(404, True), (403, False), (500, False)],
)
async def test_only_a_404_says_that_a_checkpoint_is_gone(status: int, missing: bool):
    archives, client = store()
    client.head_object.side_effect = ClientError(
        {
            "Error": {"Code": str(status), "Message": "provider-sensitive-detail"},
            "ResponseMetadata": {"HTTPStatusCode": status},
        },
        "HeadObject",
    )
    with pytest.raises(SandboxArchiveError) as error:
        await archives.verify_checkpoint(CHECKPOINT_KEY, "version-one", SIZE)
    assert isinstance(error.value, SandboxArchiveMissing) is missing
    assert "provider-sensitive-detail" not in str(error.value)


async def test_a_checkpoint_of_another_size_is_not_the_reported_one():
    archives, _ = store()
    with pytest.raises(SandboxArchiveVerificationError):
        await archives.verify_checkpoint(CHECKPOINT_KEY, "version-one", SIZE + 1)


async def test_no_checkpoint_is_looked_up_without_a_bucket():
    archives = S3SandboxArchiveStore(SandboxArchiveConfiguration(), client=MagicMock())
    with pytest.raises(SandboxArchiveUnavailable):
        await archives.verify_checkpoint(CHECKPOINT_KEY, "version-one", SIZE)
