"""The control plane's archive-request route, for the tests on either side of it.

:func:`archive_request_app` serves only that route, over a store that answers
the host credential, the archive policy and the entitlement questions as a
test sets them. The signer is the real one, signing with the AWS
documentation key, so its requests can be sent to
:class:`tests.support.fake_s3.FakeS3`; only its bucket versioning answer is
stubbed, since that rule is tested with the signer itself.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from tests.support.fake_s3 import ACCESS_KEY_ID, SECRET_ACCESS_KEY
from tests.support.storage import AllCapabilities

from cloud_agent.api import host_archive_requests
from cloud_agent.api.deps import get_storage
from cloud_agent.api.host_archive_requests import get_archive_signer
from cloud_agent.domain.host_pool import HOST_DISABLED, HOST_ONLINE, hash_secret
from cloud_agent.sandbox_archive.archive_signer import (
    ArchiveSigner,
    ArchiveStorageUnavailable,
    ArchiveVersioningDisabled,
)
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

POLICY = SandboxArchivePolicy(
    enabled=True,
    bucket="archive-bucket",
    region="us-west-2",
    aws_access_key_id=ACCESS_KEY_ID,
    aws_secret_access_key=SECRET_ACCESS_KEY,
    revision=4,
)


class ArchiveHostStore(AllCapabilities):
    """A host row, the archive policy, and what the host is entitled to.

    Each entitlement is granted unless a test takes it away. The lifecycle
    namespace is pinned by the first write that names one, as the real store
    does. ``asked`` records each question, in order.
    """

    def __init__(self, credential: str, *, host: str = "runner-a") -> None:
        self.row: dict[str, Any] | None = {
            "host": host,
            "status": HOST_ONLINE,
            "credential_hash": hash_secret(credential),
        }
        self.policy: SandboxArchivePolicy | Exception = POLICY
        self.namespace: str | None = None
        self.holds = True
        self.restoring = True
        self.building = True
        self.usable = True
        self.deleting = True
        self.asked: list[str] = []

    async def authenticate_host(self, *, host: str, credential_hash: str) -> dict[str, Any] | None:
        if self.row is None or host != self.row["host"] or self.row["status"] == HOST_DISABLED:
            return None
        return dict(self.row) if credential_hash == self.row["credential_hash"] else None

    async def sandbox_archive_policy(self) -> SandboxArchivePolicy:
        if isinstance(self.policy, Exception):
            raise self.policy
        return self.policy

    async def pin_archive_namespace(self, *, host: str, namespace_sha256: str) -> bool:
        self.asked.append(f"pin_archive_namespace {host} {namespace_sha256[:8]}")
        if self.namespace is None:
            self.namespace = namespace_sha256
        return self.namespace == namespace_sha256

    async def holds_sandbox(self, *, host: str, sandbox_sha256: str, generation: int) -> bool:
        self.asked.append(f"holds_sandbox {host} {sandbox_sha256[:8]} g{generation}")
        return self.holds

    async def restoring_checkpoint(self, *, host: str, key: str, version_id: str | None) -> bool:
        self.asked.append(f"restoring_checkpoint {host} {version_id}")
        return self.restoring

    async def building_snapshot(self, *, host: str, owner_sha256: str, snapshot_id: str) -> bool:
        self.asked.append(f"building_snapshot {host} {snapshot_id}")
        return self.building

    async def usable_snapshot(
        self, *, host: str, snapshot_id: str, key: str, version_id: str | None
    ) -> bool:
        self.asked.append(f"usable_snapshot {host} {snapshot_id} {version_id}")
        return self.usable

    async def deleting_snapshot(
        self, *, host: str, snapshot_id: str, key: str, version_id: str | None
    ) -> bool:
        self.asked.append(f"deleting_snapshot {host} {snapshot_id} {version_id}")
        return self.deleting


class StubVersioning(ArchiveSigner):
    """The real signer, with the bucket's versioning answer set by the test."""

    def __init__(self) -> None:
        super().__init__()
        self.answer = "Enabled"
        self.asked = 0

    def require_versioning(self, policy: SandboxArchivePolicy) -> None:
        self.asked += 1
        if self.answer == "unreachable":
            raise ArchiveStorageUnavailable("S3 did not answer")
        if self.answer != "Enabled":
            raise ArchiveVersioningDisabled("archive bucket versioning is not enabled")


def archive_request_app(store: ArchiveHostStore, signer: ArchiveSigner) -> FastAPI:
    """The archive-request route alone, over ``store`` and ``signer``."""
    app = FastAPI()
    app.include_router(host_archive_requests.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[get_archive_signer] = lambda: signer
    return app
