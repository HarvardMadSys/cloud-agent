"""Recreating a moved group from its checkpoint on another host."""

from __future__ import annotations

import hashlib
import io
import json
import subprocess
import tarfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.unit.test_sandbox_checkpoints import BASE, NEW, _digest, _Image
from tests.unit.test_shared_session_supervisor import (
    _launch,
    _Manager,
    _members,
    _spec,
    _TransportFactory,
)

from cloud_agent_host.archive import sandbox_archives
from cloud_agent_host.archive.sandbox_archive_s3 import (
    SandboxArchiveDownloadCut,
    SandboxArchiveDownloadError,
    SandboxArchiveS3Uploader,
    archive_destination,
)
from cloud_agent_host.archive.sandbox_archives import (
    SCRATCH_DISK_RESERVE_BYTES,
    SandboxArchiveService,
)
from cloud_agent_host.archive.sandbox_capture_gate import CaptureGate, CaptureWaiter
from cloud_agent_host.archive.sandbox_checkpoints import (
    CheckpointArchiveInvalid,
    CheckpointNotLoaded,
    CheckpointRestore,
    SandboxCheckpointCapture,
    SandboxCheckpointError,
    SandboxCheckpointStore,
    export_checkpoint_archive,
    prepare_restore_archive,
)
from cloud_agent_host.container.chat_sandbox import (
    CHAT_CHECKPOINT_LABEL,
    CHAT_GENERATION_LABEL,
    CHAT_NAMESPACE_LABEL,
    ChatSandboxInspection,
    ChatSandboxManager,
    ChatSandboxSpec,
    ChatSandboxStatus,
)
from cloud_agent_host.container.chat_sandbox_models import (
    SandboxRestoreFailed,
    checkpoint_image_reference,
)
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError
from cloud_agent_host.network.chat_sandbox_network import ChatSandboxNetwork
from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost
from cloud_agent_host.supervisor.group_lifecycle_state import ExclusiveHolder
from cloud_agent_shared.environment_snapshots import (
    EnvironmentSnapshotRef,
    owner_hash,
    snapshot_image_reference,
    snapshot_object_key,
)
from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

_BASE_IMAGE = "ghcr.io/harvardmadsys/cloud-agent-sandbox@sha256:" + "a" * 64
_CHECKPOINT = "c" * 32
_REFERENCE = checkpoint_image_reference("asbx_shared", _CHECKPOINT)
_BASE_LAYERS = frozenset(_digest(layer) for layer in BASE)


def _checkpoint_archive(image: _Image | None = None) -> bytes:
    """A checkpoint exactly as a capture uploads it."""
    output = io.BytesIO()
    export_checkpoint_archive(
        (image or _Image([*BASE, NEW])).stream(),
        output,
        base_layers=_BASE_LAYERS,
        max_bytes=10**6,
    )
    return output.getvalue()


def _entries(archive: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        return {
            member.name: tar.extractfile(member).read()  # type: ignore[union-attr]
            for member in tar
            if member.isreg()
        }


def _rewrite(archive: bytes, change: Any) -> bytes:
    """Rebuild ``archive`` after ``change`` edits its {name: body} entries."""
    entries = _entries(archive)
    change(entries)
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as tar:
        for name, body in entries.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(body)
            tar.addfile(entry, io.BytesIO(body))
    return output.getvalue()


def _prepare(archive: bytes, **overrides: Any) -> bytes:
    output = io.BytesIO()
    arguments: dict[str, Any] = {
        "reference": _REFERENCE,
        "base_layers": _BASE_LAYERS,
        "max_bytes": 10**6,
    }
    arguments.update(overrides)
    prepare_restore_archive(io.BytesIO(archive), output, **arguments)
    return output.getvalue()


# -- the archive a restoring host loads --------------------------------------


def test_a_checkpoint_is_rewritten_under_its_own_name_only():
    forged = _rewrite(
        _checkpoint_archive(),
        lambda entries: entries.update(
            {
                "manifest.json": json.dumps(
                    [{"Config": "x", "RepoTags": ["ghcr.io/harvardmadsys/cloud-agent:runner"]}]
                ).encode(),
                "repositories": b'{"ghcr.io/harvardmadsys/cloud-agent": {"runner": "x"}}',
            }
        ),
    )

    entries = _entries(_prepare(forged))

    assert f"blobs/sha256/{_digest(NEW)}" in entries
    assert "repositories" not in entries
    assert json.loads(entries["manifest.json"])[0]["RepoTags"] == [_REFERENCE]
    index = json.loads(entries["index.json"])
    assert index["manifests"][0]["annotations"]["io.containerd.image.name"] == (
        f"docker.io/{_REFERENCE}"
    )
    # The rewritten archive is still exactly the checkpoint's image.
    assert {f"blobs/sha256/{_digest(NEW)}"} <= set(entries)


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        ("foreign_layer", "missing a new layer"),
        ("foreign_base", "does not extend the sandbox image"),
        ("extra_blob", "blobs its image does not use"),
        ("corrupt_layer", "does not match its digest"),
        ("two_images", "exactly one image"),
    ],
)
def test_a_forged_or_damaged_checkpoint_is_refused(damage: str, message: str):
    archive = _checkpoint_archive()
    foreign = b"a layer of someone else's image on the restoring host" * 20
    if damage in {"foreign_layer", "foreign_base"}:
        # The manifest names a layer the archive does not carry and the base
        # image does not have, hoping to borrow it from the restoring host.
        layers = [*BASE, foreign, NEW] if damage == "foreign_layer" else [foreign, *BASE[1:], NEW]
        output = io.BytesIO()
        export_checkpoint_archive(
            _Image(layers).stream(),
            output,
            base_layers=_BASE_LAYERS | {_digest(foreign)},
            max_bytes=10**6,
        )
        archive = output.getvalue()
    elif damage == "extra_blob":
        stray = b"a blob no manifest names"
        archive = _rewrite(archive, lambda e: e.update({f"blobs/sha256/{_digest(stray)}": stray}))
    elif damage == "corrupt_layer":
        archive = _rewrite(
            archive, lambda e: e.update({f"blobs/sha256/{_digest(NEW)}": b"X" + NEW[1:]})
        )
    elif damage == "two_images":
        other = _Image([*BASE, b"second image layer" * 30])

        def add_second(entries: dict[str, bytes]) -> None:
            index = json.loads(entries["index.json"])
            index["manifests"].append(
                {
                    "mediaType": "application/vnd.oci.image.manifest.v1+json",
                    "digest": f"sha256:{_digest(other.manifest())}",
                    "size": len(other.manifest()),
                }
            )
            entries["index.json"] = json.dumps(index).encode()
            entries[f"blobs/sha256/{_digest(other.manifest())}"] = other.manifest()

        archive = _rewrite(archive, add_second)

    with pytest.raises(SandboxCheckpointError, match=message):
        _prepare(archive)


def test_a_checkpoint_over_the_size_limit_is_refused():
    with pytest.raises(SandboxCheckpointError, match="size limit"):
        _prepare(_checkpoint_archive(), max_bytes=4096)


# -- downloading the object the receipt names --------------------------------


class _S3:
    def __init__(self, body: bytes, *, length: int | None = None) -> None:
        self.body = body
        self.length = len(body) if length is None else length
        self.requests: list[dict[str, Any]] = []

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        self.requests.append(kwargs)
        return {"Body": io.BytesIO(self.body), "ContentLength": self.length}


def _policy() -> SandboxArchivePolicy:
    return SandboxArchivePolicy(
        enabled=True,
        region="us-east-1",
        aws_access_key_id="A" * 20,
        aws_secret_access_key="s" * 40,
        revision=1,
    )


def _uploader(client: _S3, policy: SandboxArchivePolicy | None = None) -> SandboxArchiveS3Uploader:
    config = archive_destination(policy or _policy())
    return SandboxArchiveS3Uploader(config, client=client)  # type: ignore[arg-type]


def _download(uploader: SandboxArchiveS3Uploader, body: bytes, **overrides: Any) -> bytes:
    output = io.BytesIO()
    arguments: dict[str, Any] = {
        "sandbox_id": "asbx_shared",
        "key": checkpoint_object_key(
            sandbox_id="asbx_shared", generation=1, checkpoint_id=_CHECKPOINT
        ),
        "version_id": "version-1",
        "size": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        "output": output,
    }
    arguments.update(overrides)
    uploader.download_checkpoint(**arguments)
    return output.getvalue()


def test_a_checkpoint_downloads_the_exact_version_its_receipt_names():
    body = b"checkpoint bytes" * 100
    client = _S3(body)

    assert _download(_uploader(client), body) == body
    assert client.requests[0]["VersionId"] == "version-1"


@pytest.mark.parametrize(
    ("case", "message"),
    [
        ("other_sandbox", "does not name this sandbox"),
        ("short", "shorter than its receipt"),
        ("long", "larger than its receipt"),
        ("replaced", "does not match its digest"),
    ],
)
def test_a_checkpoint_object_that_is_not_the_receipts_is_refused(case: str, message: str):
    body = b"checkpoint bytes" * 100
    overrides: dict[str, Any] = {}
    served = body
    if case == "other_sandbox":
        overrides["key"] = checkpoint_object_key(
            sandbox_id="asbx_other", generation=1, checkpoint_id=_CHECKPOINT
        )
    elif case == "short":
        served = body[:-1]
        overrides["sha256"] = hashlib.sha256(body).hexdigest()
    elif case == "long":
        served = body + b"!"
    elif case == "replaced":
        served = b"X" + body[1:]
    # The object's own size header agrees with the receipt; only the bytes differ.
    client = _S3(served, length=len(body))

    with pytest.raises(SandboxArchiveDownloadError, match=message):
        _download(_uploader(client), body, **overrides)


# -- turning the download into a local image ----------------------------------


class _Docker:
    """Answer the Docker commands a restore issues."""

    def __init__(self, *, present: set[str], load_ok: bool = True, spool: Any = None) -> None:
        self.present = set(present)
        self.load_ok = load_ok
        #: Whether its disk has no room for an image now.
        self.full: Any = lambda: False
        self.commands: list[list[str]] = []
        self.loaded: list[bytes] = []
        self.spool = spool
        #: What the spool directory names while Docker reads the archive.
        self.spooled_at_load: list[list[str]] = []

    def run(self, argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.commands.append(argv)
        verb = argv[1:3]
        if verb == ["image", "inspect"]:
            image = argv[-1]
            if image == _BASE_IMAGE and "--format" in argv and "{{json .Descriptor}}" in argv:
                return subprocess.CompletedProcess(argv, 1, "", "no content store")
            return subprocess.CompletedProcess(argv, 0 if image in self.present else 1, "", "")
        if verb == ["image", "pull"]:
            self.present.add(argv[-1])
            return subprocess.CompletedProcess(argv, 0, "", "")
        if verb == ["image", "load"]:
            if self.spool is not None:
                self.spooled_at_load.append(sorted(path.name for path in self.spool.iterdir()))
            # The checked archive arrives on standard input, never by a name.
            assert "--input" not in argv
            self.loaded.append(_kwargs["stdin"].read())
            if self.full():
                error = (
                    "Error processing tar file(exit status 1): write /a: no space left on device"
                )
                return subprocess.CompletedProcess(argv, 1, "", error)
            if self.load_ok:
                manifest = json.loads(_entries(self.loaded[-1])["manifest.json"])
                self.present.update(manifest[0]["RepoTags"])
            return subprocess.CompletedProcess(argv, 0 if self.load_ok else 1, "", "")
        raise AssertionError(argv)

    def popen(self, argv: list[str], **_kwargs: Any) -> Any:
        self.commands.append(argv)
        assert argv[1:3] == ["image", "save"] and argv[-1] == _BASE_IMAGE
        return SimpleNamespace(
            stdout=_Image(list(BASE)).stream(),
            wait=lambda timeout=None: 0,
            poll=lambda: 0,
            kill=lambda: None,
        )


def _restore() -> CheckpointRestore:
    archive = _checkpoint_archive()
    return CheckpointRestore(
        checkpoint_id=_CHECKPOINT,
        object_key=checkpoint_object_key(
            sandbox_id="asbx_shared", generation=1, checkpoint_id=_CHECKPOINT
        ),
        version_id="version-1",
        sha256=hashlib.sha256(archive).hexdigest(),
        size_bytes=len(archive),
        base_image=_BASE_IMAGE,
        format_version=1,
    )


def _capture(tmp_path, docker: _Docker) -> SandboxCheckpointCapture:
    return SandboxCheckpointCapture(
        docker_binary="docker",
        spool_dir=tmp_path / "spool",
        store=SandboxCheckpointStore(tmp_path / "checkpoints"),
        run=docker.run,
        popen=docker.popen,
        clock=lambda: 100.0,
    )


def _serve(archive: bytes) -> Any:
    def download(*, output: Any, **_kwargs: Any) -> None:
        output.write(archive)

    return download


def test_a_restore_pulls_the_base_by_digest_and_loads_only_the_checked_archive(tmp_path):
    docker = _Docker(present=set())
    archive = _checkpoint_archive()

    reference = _capture(tmp_path, docker).restore(
        "asbx_shared", _restore(), download=_serve(archive), max_bytes=10**6, deadline=1e3
    )

    assert reference == _REFERENCE
    assert ["docker", "image", "pull", "--quiet", _BASE_IMAGE] in docker.commands
    assert len(docker.loaded) == 1
    assert json.loads(_entries(docker.loaded[0])["manifest.json"])[0]["RepoTags"] == [_REFERENCE]
    assert not list((tmp_path / "spool").iterdir())


class _RecordingGate(CaptureGate):
    def __init__(self) -> None:
        super().__init__(1)
        self.spooled: list[tuple[Any, int]] = []

    def acquire(
        self, *, spool_bytes: int = 0, spool_dir: Any = None, **kwargs: Any
    ) -> CaptureWaiter | None:
        self.spooled.append((spool_dir, spool_bytes))
        return super().acquire(spool_bytes=spool_bytes, spool_dir=spool_dir, **kwargs)


_OWNER, _SNAPSHOT = owner_hash("alice"), "5" * 32
#: What each kind of stored object is loaded as.
_LOADED_AS = {
    "checkpoint": _REFERENCE,
    "environment snapshot": snapshot_image_reference(_OWNER, _SNAPSHOT),
}


def _load_stored(service: SandboxArchiveService, stored: str) -> str:
    if stored == "checkpoint":
        return service.restore_checkpoint("asbx_shared", _restore())
    archive = _checkpoint_archive()
    return service.load_environment_snapshot(
        EnvironmentSnapshotRef(
            snapshot_id=_SNAPSHOT,
            owner=_OWNER,
            object_key=snapshot_object_key(_OWNER, _SNAPSHOT),
            sha256=hashlib.sha256(archive).hexdigest(),
            size_bytes=len(archive),
            base_image=_BASE_IMAGE,
            source_sha="c" * 40,
            lockfiles={},
            built_at="2026-10-15T00:00:00Z",
        )
    )


def _archive_service(tmp_path, docker: _Docker, gate: CaptureGate) -> SandboxArchiveService:
    """A service whose store holds nothing that a load could use."""
    return SandboxArchiveService(
        _Manager(),  # type: ignore[arg-type]
        namespace="host-a",
        uploader=_uploader(_S3(b"")),
        capture_slots=gate,
        checkpoint_capture=_capture(tmp_path, docker),
        operation_timeout_s=0.3,
    )


@pytest.mark.parametrize("stored", _LOADED_AS)
def test_an_image_already_here_takes_no_capture_slot(tmp_path, stored: str):
    gate = CaptureGate(1)
    given_way: list[str] = []
    assert gate.acquire(gives_way=lambda: given_way.append("told")) is not None
    docker = _Docker(present={_LOADED_AS[stored]})
    service = _archive_service(tmp_path, docker, gate)
    service.start()

    assert _load_stored(service, stored) == _LOADED_AS[stored]

    assert given_way == []
    assert docker.loaded == []


@pytest.mark.parametrize("stored", _LOADED_AS)
def test_an_image_that_arrives_during_the_wait_for_a_slot_is_reused(tmp_path, stored: str):
    docker = _Docker(present={_BASE_IMAGE})

    class Gate(CaptureGate):
        def acquire(self, **kwargs: Any) -> CaptureWaiter | None:
            docker.present.add(_LOADED_AS[stored])
            return super().acquire(**kwargs)

    service = _archive_service(tmp_path, docker, Gate(1))
    service.start()

    assert _load_stored(service, stored) == _LOADED_AS[stored]
    assert docker.loaded == []


@pytest.mark.parametrize("stored", _LOADED_AS)
def test_a_service_that_does_not_run_loads_nothing(tmp_path, stored: str):
    docker = _Docker(present={_LOADED_AS[stored]})
    service = _archive_service(tmp_path, docker, CaptureGate(1))

    with pytest.raises(SandboxError, match="not running"):
        _load_stored(service, stored)
    service.start()
    service.close()
    with pytest.raises(SandboxError, match="not running"):
        _load_stored(service, stored)

    assert docker.commands == []


def test_an_unsupported_checkpoint_is_refused_though_its_image_is_here(tmp_path):
    docker = _Docker(present={_REFERENCE})
    service = _archive_service(tmp_path, docker, CaptureGate(1))
    service.start()
    unsupported = _restore().model_copy(update={"base_image": "local@sha256:" + "a" * 64})

    with pytest.raises(SandboxCheckpointError, match="pullable"):
        service.restore_checkpoint("asbx_shared", unsupported)

    assert docker.commands == []


@pytest.mark.parametrize("stored", _LOADED_AS)
def test_an_object_stored_before_the_size_limit_was_lowered_still_loads(tmp_path, stored: str):
    docker = _Docker(present={_BASE_IMAGE})
    archive = _checkpoint_archive()
    policy = replace(_policy(), max_archive_bytes=1024, multipart_threshold_bytes=1024)
    assert len(archive) > policy.max_archive_bytes
    gate = _RecordingGate()
    service = SandboxArchiveService(
        _Manager(),  # type: ignore[arg-type]
        namespace="host-a",
        uploader=_uploader(_S3(archive), policy),
        capture_slots=gate,
        checkpoint_capture=_capture(tmp_path, docker),
    )
    service.start()

    _load_stored(service, stored)

    assert len(docker.loaded) == 1
    # The object as downloaded and as checked, not what the policy lets a capture write.
    assert gate.spooled == [(tmp_path / "spool", 2 * len(archive))]


def test_a_restore_spools_nothing_a_killed_sandbox_manager_could_leave_behind(tmp_path):
    spool = tmp_path / "spool"
    docker = _Docker(present={_BASE_IMAGE}, spool=spool)
    archive = _checkpoint_archive()
    downloading: list[list[str]] = []

    def download(*, output: Any, **_kwargs: Any) -> None:
        output.write(archive)
        downloading.append(sorted(path.name for path in spool.iterdir()))

    _capture(tmp_path, docker).restore(
        "asbx_shared", _restore(), download=download, max_bytes=10**6, deadline=1e3
    )

    # A reboot, a forced stop or the OOM killer runs no cleanup, and the spool
    # sits in the durable state directory: a named file there stays for good.
    assert downloading == [[]]
    assert docker.spooled_at_load == [[]]
    assert len(docker.loaded) == 1


def test_a_restore_reuses_an_image_already_loaded_here(tmp_path):
    docker = _Docker(present={_REFERENCE})

    def unreachable(**_kwargs: Any) -> None:
        raise AssertionError("downloaded again")

    reference = _capture(tmp_path, docker).restore(
        "asbx_shared", _restore(), download=unreachable, max_bytes=10**6, deadline=1e3
    )

    assert reference == _REFERENCE


def test_a_load_that_runs_out_of_time_does_not_blame_the_checkpoint(tmp_path):
    """The archive was read whole and checked before it."""
    docker = _Docker(present={_BASE_IMAGE})
    answer = docker.run

    def run(command: list[str], **options: Any) -> Any:
        if command[1:3] == ["image", "load"]:
            raise subprocess.TimeoutExpired(command, options["timeout"])
        return answer(command, **options)

    docker.run = run
    with pytest.raises(CheckpointNotLoaded, match="in time"):
        _capture(tmp_path, docker).restore(
            "asbx_shared",
            _restore(),
            download=_serve(_checkpoint_archive()),
            max_bytes=10**6,
            deadline=1e3,
        )


def test_a_failed_load_is_a_failed_restore(tmp_path):
    docker = _Docker(present={_BASE_IMAGE}, load_ok=False)

    with pytest.raises(CheckpointNotLoaded, match="could not be loaded"):
        _capture(tmp_path, docker).restore(
            "asbx_shared",
            _restore(),
            download=_serve(_checkpoint_archive()),
            max_bytes=10**6,
            deadline=1e3,
        )


@pytest.mark.parametrize(
    ("fault", "invalid"),
    [
        ("connection cut", False),
        ("no base layers", False),
        ("another object", True),
        ("damaged archive", True),
    ],
)
def test_only_a_bad_archive_is_called_invalid(tmp_path, monkeypatch, fault: str, invalid: bool):
    """The others are this host's or its network's fault, and the next try may work."""

    def download(*, output: Any, **_kwargs: Any) -> None:
        if fault == "connection cut":
            raise SandboxArchiveDownloadCut("range ended early")
        if fault == "another object":
            raise SandboxArchiveDownloadError("object does not match its digest")
        output.write(b"not an archive" if fault == "damaged archive" else _checkpoint_archive())

    capture = _capture(tmp_path, _Docker(present={_BASE_IMAGE}))
    if fault == "no base layers":
        monkeypatch.setattr(capture, "base_layers", lambda *_args: frozenset())
    with pytest.raises(SandboxCheckpointError) as failed:
        capture.restore("asbx_shared", _restore(), download=download, max_bytes=10**6, deadline=1e3)
    assert isinstance(failed.value, CheckpointArchiveInvalid) is invalid


def test_a_restore_needs_a_pullable_base_image(tmp_path):
    invalid = _restore().model_copy(update={"base_image": "cloud-agent-sandbox@sha256:" + "a" * 64})

    with pytest.raises(SandboxCheckpointError, match="pullable"):
        _capture(tmp_path, _Docker(present=set())).restore(
            "asbx_shared",
            invalid,
            download=_serve(_checkpoint_archive()),
            max_bytes=10**6,
            deadline=1e3,
        )


# -- the container a restore creates ------------------------------------------


def _moved_spec() -> ChatSandboxSpec:
    return replace(_spec(), generation=2, sandbox_image_digest=_BASE_IMAGE)


def _inspection(spec: ChatSandboxSpec, *, image: str, labels: dict[str, str]):
    return ChatSandboxInspection(
        container_id="container-restored",
        name=spec.container_name,
        status=ChatSandboxStatus.STOPPED,
        running=False,
        image=image,
        labels=labels,
        mounts=(),
        networks=(),
    )


def test_a_restored_container_runs_its_checkpoint_image_and_says_so():
    spec = _moved_spec()
    manager = ChatSandboxManager(ContainerBackend(image="img"))

    command = manager.build_create_command(spec, image=_REFERENCE, checkpoint_id=_CHECKPOINT)

    assert f"{CHAT_CHECKPOINT_LABEL}={_CHECKPOINT}" in command
    assert _REFERENCE in command
    with pytest.raises(SandboxError, match="does not match its checkpoint"):
        manager.build_create_command(spec, image=_BASE_IMAGE, checkpoint_id=_CHECKPOINT)


def test_identity_accepts_a_checkpoint_image_only_for_the_checkpoint_it_names():
    spec = _moved_spec()
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    labelled = {**spec.docker_labels(), CHAT_CHECKPOINT_LABEL: _CHECKPOINT}

    manager.exact.verify_identity(_inspection(spec, image=_REFERENCE, labels=labelled), spec)
    for image, labels in (
        # A checkpoint image without the label that says which checkpoint.
        (_REFERENCE, spec.docker_labels()),
        # Another checkpoint's image under this one's label.
        (checkpoint_image_reference("asbx_shared", "d" * 32), labelled),
    ):
        with pytest.raises(SandboxError, match="outside this chat/generation"):
            manager.exact.verify_identity(_inspection(spec, image=image, labels=labels), spec)


def _stopped_container(
    spec: ChatSandboxSpec,
    *,
    checkpoint_id: str | None,
    generation: int | None = None,
    status: str = "exited",
    mounts: list[dict[str, str]] | None = None,
) -> str:
    """``docker container inspect`` of a stopped group container on this host."""
    labels = {**spec.docker_labels(), CHAT_NAMESPACE_LABEL: "default"}
    image = spec.sandbox_image_digest
    if checkpoint_id is not None:
        labels[CHAT_CHECKPOINT_LABEL] = checkpoint_id
        image = checkpoint_image_reference(spec.sandbox_id, checkpoint_id)
    if generation is not None:
        labels[CHAT_GENERATION_LABEL] = str(generation)
    return json.dumps(
        [
            {
                "Id": "container-restored",
                "Name": f"/{spec.container_name}",
                "Image": "sha256:local-image-id",
                "Config": {"Image": image, "Labels": labels},
                "State": {"Status": status, "Running": False, "Paused": False},
                "HostConfig": {"Runtime": ""},
                "Mounts": mounts or [],
                "NetworkSettings": {"Networks": {}},
            }
        ]
    )


class _Daemon:
    """Answer the commands that create or remove one group container and its image."""

    def __init__(self, container: str | None, *, created: str | None = None) -> None:
        self.container = container
        self.created = created
        self.commands: list[list[str]] = []

    def run(self, argv: list[str], *, timeout: float) -> SimpleNamespace:
        self.commands.append(list(argv))
        if argv[1:3] == ["container", "inspect"]:
            if self.container is None:
                return SimpleNamespace(
                    returncode=1, stdout="", stderr=f"Error: No such container: {argv[-1]}"
                )
            return SimpleNamespace(returncode=0, stdout=self.container, stderr="")
        if argv[1] == "create":
            assert self.created is not None
            self.container = self.created
            return SimpleNamespace(returncode=0, stdout="container-restored\n", stderr="")
        if argv[1] == "rm" or argv[1:3] == ["container", "rm"]:
            self.container = None
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if argv[1:3] == ["image", "rm"]:
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(argv)

    def removed_images(self) -> list[str]:
        return [argv[-1] for argv in self.commands if argv[1:3] == ["image", "rm"]]


@pytest.mark.parametrize("checkpoint_id", [_CHECKPOINT, None])
def test_deleting_a_restored_group_removes_the_checkpoint_image_it_ran(monkeypatch, checkpoint_id):
    spec = _moved_spec()
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    daemon = _Daemon(_stopped_container(spec, checkpoint_id=checkpoint_id))
    monkeypatch.setattr(manager.exact, "run", daemon.run)

    manager.remove_stopped_archived(spec, container_id="container-restored")

    # Only that container ran the checkpoint's image, so its layers go with it.
    # A group created from its sandbox image leaves that image alone.
    assert daemon.removed_images() == ([_REFERENCE] if checkpoint_id else [])


def test_a_superseded_restored_container_takes_its_checkpoint_image_with_it(monkeypatch):
    spec = _moved_spec()
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    older = "d" * 32
    daemon = _Daemon(_stopped_container(spec, checkpoint_id=older, generation=1))
    monkeypatch.setattr(manager.exact, "run", daemon.run)

    assert manager.remove_superseded(spec)
    assert daemon.removed_images() == [checkpoint_image_reference(spec.sandbox_id, older)]

    # The checkpoint about to be loaded again stays, so it is not downloaded twice.
    daemon = _Daemon(_stopped_container(spec, checkpoint_id=_CHECKPOINT, generation=1))
    monkeypatch.setattr(manager.exact, "run", daemon.run)

    assert manager.remove_superseded(spec, keep_checkpoint=_CHECKPOINT)
    assert daemon.removed_images() == []


def test_a_container_that_fails_its_checks_once_created_is_removed_with_its_volumes(
    monkeypatch,
):
    """Docker made the container, then it failed its checks: a volume its image declares."""
    spec = _moved_spec()
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    monkeypatch.setattr(ChatSandboxNetwork, "require_host_rules", lambda _self: None)
    volume = [{"Type": "volume", "Name": "anonymous", "Destination": "/data"}]
    built = _stopped_container(spec, checkpoint_id=_CHECKPOINT, status="created", mounts=volume)
    daemon = _Daemon(None, created=built)
    monkeypatch.setattr(manager.exact, "run", daemon.run)

    with pytest.raises(SandboxError, match="forbidden volume mount"):
        manager.create(spec, image=_REFERENCE, checkpoint_id=_CHECKPOINT)
    assert ["docker", "rm", "--force", "--volumes", "container-restored"] in daemon.commands
    assert daemon.container is None

    daemon = _Daemon(built)
    monkeypatch.setattr(manager.exact, "run", daemon.run)

    with pytest.raises(SandboxError, match="forbidden volume mount"):
        manager.create(spec, image=_REFERENCE, checkpoint_id=_CHECKPOINT)
    assert not any("rm" in argv for argv in daemon.commands)


# -- the supervisor's restore path ----------------------------------------------


class _RestoringManager(_Manager):
    """Docker under one container name: every generation is a container of its own."""

    def __init__(self, *, create_fails: bool = False) -> None:
        super().__init__()
        self.created: list[dict[str, Any]] = []
        self.superseded: list[str] = []
        self.kept: list[str | None] = []
        self.removed_images: list[str] = []
        self.create_fails = create_fails

    @staticmethod
    def _inspection(spec: ChatSandboxSpec, *, running: bool = False) -> ChatSandboxInspection:
        """A container of ``spec``'s generation, stopped as Docker creates it."""
        return replace(
            _Manager._inspection(spec, running=running),
            container_id=f"container-{spec.generation}",
        )

    def _require_generation(self, spec: ChatSandboxSpec) -> None:
        """Refuse a missing container or another generation's, as the real identity gate does."""
        current = self.items.get(spec.container_name)
        if current is None:
            raise SandboxError("chat sandbox is missing")
        if current.labels[CHAT_GENERATION_LABEL] != str(spec.generation):
            raise SandboxError(
                "Docker name is occupied by a container outside this chat/generation"
            )

    def create(self, spec, *, image=None, checkpoint_id=None, facts=None, observer=None):
        self.created.append({"image": image, "checkpoint_id": checkpoint_id})
        if self.create_fails:
            raise SandboxError("retained chat sandbox has forbidden volume mount at /data")
        inspection = super().create(spec, facts=facts, observer=observer)
        self._require_generation(spec)
        return inspection

    def start(self, spec, **kwargs):
        self._require_generation(spec)
        return super().start(spec, **kwargs)

    def remove_superseded(self, spec, *, keep_checkpoint=None):
        self.superseded.append(spec.container_name)
        self.kept.append(keep_checkpoint)
        current = self.items.get(spec.container_name)
        if current is None or int(current.labels[CHAT_GENERATION_LABEL]) >= spec.generation:
            return False
        del self.items[spec.container_name]
        return True

    def remove_checkpoint_image(self, spec, checkpoint_id):
        self.removed_images.append(checkpoint_id)


def test_a_moved_group_is_created_only_from_its_checkpoint():
    manager = _RestoringManager()
    supervisor = hooked_supervisor(manager)

    with pytest.raises(SandboxError, match="only be recreated from its checkpoint"):
        supervisor.register_manifest(_moved_spec(), _members())

    assert manager.created == []


def test_a_restore_without_room_downloads_nothing_and_blames_no_checkpoint(tmp_path, monkeypatch):
    """The copies go to the host's state, which can be on another disk than Docker's data."""
    spool, restore = tmp_path / "spool", _restore()
    room = 2 * restore.size_bytes
    monkeypatch.setattr(
        sandbox_archives.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(
            free=SCRATCH_DISK_RESERVE_BYTES + room if path == spool else 1 << 40
        ),
    )
    downloads: list[int] = []

    def download(*, size: int, output: Any, **_kwargs: Any) -> None:
        downloads.append(size)
        output.write(_checkpoint_archive())

    capture = _capture(tmp_path, _Docker(present={_BASE_IMAGE}))
    supervisor = hooked_supervisor(
        _RestoringManager(),
        restore_checkpoint=lambda sandbox_id, checkpoint: capture.restore(
            sandbox_id, checkpoint, download=download, max_bytes=10**6, deadline=1e3
        ),
    )
    room -= 1
    with pytest.raises(SandboxRestoreFailed, match="too little free space") as failed:
        supervisor.register_manifest(_moved_spec(), _members(), restore=restore)
    assert (failed.value.checkpoint_valid, downloads) == (None, [])
    room += 1
    supervisor.register_manifest(_moved_spec(), _members(), restore=restore)
    assert downloads == [restore.size_bytes]


def test_a_moved_group_is_recreated_from_the_image_its_checkpoint_loads():
    manager = _RestoringManager()
    hooked: list[tuple[str, str]] = []

    def restore(sandbox_id: str, checkpoint: CheckpointRestore) -> str:
        hooked.append((sandbox_id, checkpoint.checkpoint_id))
        return _REFERENCE

    supervisor = hooked_supervisor(manager, restore_checkpoint=restore)

    supervisor.register_manifest(_moved_spec(), _members(), restore=_restore())

    assert hooked == [("asbx_shared", _CHECKPOINT)]
    assert manager.created == [{"image": _REFERENCE, "checkpoint_id": _CHECKPOINT}]
    assert manager.superseded == [_moved_spec().container_name]
    # An older container's image goes, unless it is the checkpoint loaded now,
    # and a restore that worked keeps the image its container runs.
    assert manager.kept == [_CHECKPOINT]
    assert manager.removed_images == []


@pytest.mark.parametrize(
    ("error", "valid"),
    [
        (SandboxCheckpointError, None),
        (CheckpointArchiveInvalid, False),
        (CheckpointNotLoaded, True),
    ],
)
def test_a_failed_restore_says_so_without_losing_the_chat(error, valid):
    manager = _RestoringManager()

    def broken(_sandbox_id: str, _checkpoint: CheckpointRestore) -> str:
        raise error("checkpoint blob does not match its digest")

    supervisor = hooked_supervisor(manager, restore_checkpoint=broken)

    with pytest.raises(SandboxRestoreFailed, match="does not match its digest") as failed:
        supervisor.register_manifest(_moved_spec(), _members(), restore=_restore())
    assert failed.value.checkpoint_valid is valid
    assert manager.created == []
    # The group can restore on any host next; this one would keep the image for
    # good: a failed restore keeps no image.
    assert manager.removed_images == [_CHECKPOINT]
    assert manager.kept == []
    # Nothing is left registered: the next attempt starts from the checkpoint again.
    assert "asbx_shared" not in supervisor.state.groups
    with pytest.raises(SandboxRestoreFailed, match="archives are disabled"):
        hooked_supervisor(_RestoringManager()).register_manifest(
            _moved_spec(), _members(), restore=_restore()
        )


class _HostWithTheOlderContainer:
    """A host that still has the chat's container, and whose own disks and Docker can be full."""

    def __init__(self, tmp_path, monkeypatch) -> None:
        self.spec = _moved_spec()
        self.manager = _RestoringManager()
        self.older = self.manager._inspection(replace(self.spec, generation=1))
        self.manager.items[self.spec.container_name] = self.older
        self.docker = _Docker(present={_BASE_IMAGE})
        self.spool_room = 1 << 40
        #: What each download raises, the first one first.
        self.faults: list[Exception | None] = []
        self.downloads = 0
        spool, capture = tmp_path / "spool", _capture(tmp_path, self.docker)
        monkeypatch.setattr(
            sandbox_archives.shutil,
            "disk_usage",
            lambda path: SimpleNamespace(free=self.spool_room if path == spool else 1 << 40),
        )
        self.supervisor = hooked_supervisor(
            self.manager,
            restore_checkpoint=lambda sandbox_id, checkpoint: capture.restore(
                sandbox_id, checkpoint, download=self._download, max_bytes=10**6, deadline=1e3
            ),
        )

    def _download(self, *, output: Any, **_kwargs: Any) -> None:
        self.downloads += 1
        fault = self.faults.pop(0) if self.faults else None
        if fault is not None:
            raise fault
        output.write(_checkpoint_archive())

    def restore(self) -> None:
        self.supervisor.register_manifest(self.spec, _members(), restore=_restore())

    def holds(self) -> str:
        return self.manager.items[self.spec.container_name].container_id


@pytest.mark.parametrize(
    ("fault", "downloads"),
    [("no room", 0), ("cut download", 1), ("object gone", 1), ("Docker refuses", 1)],
)
def test_a_failed_restore_keeps_the_older_container(
    tmp_path, monkeypatch, fault: str, downloads: int
) -> None:
    """It can hold the only good copy, and a later restore still takes its place."""
    host = _HostWithTheOlderContainer(tmp_path, monkeypatch)
    if fault == "no room":
        host.spool_room = SCRATCH_DISK_RESERVE_BYTES
    elif fault == "cut download":
        host.faults = [SandboxArchiveDownloadCut("the connection was cut")]
    elif fault == "object gone":
        host.faults = [SandboxArchiveDownloadError("no such version")]
    else:
        host.docker.load_ok = False

    with pytest.raises(SandboxRestoreFailed):
        host.restore()
    assert host.manager.items == {host.spec.container_name: host.older}
    assert host.downloads == downloads

    host.spool_room, host.docker.load_ok = 1 << 40, True
    host.restore()
    assert host.holds() == f"container-{host.spec.generation}"


@pytest.mark.parametrize("second", ["loads", "is cut", "has no room either"])
def test_an_older_container_makes_room_in_docker_for_a_checked_checkpoint(
    tmp_path, monkeypatch, second: str
) -> None:
    """The checkpoint was read whole by then, so the container is no longer the only good copy."""
    host = _HostWithTheOlderContainer(tmp_path, monkeypatch)
    host.docker.full = lambda: (
        second == "has no room either" or host.spec.container_name in host.manager.items
    )
    if second == "is cut":
        host.faults = [None, SandboxArchiveDownloadCut("the connection was cut")]

    if second == "loads":
        host.restore()
        assert host.holds() == f"container-{host.spec.generation}"
    else:
        with pytest.raises(SandboxRestoreFailed) as failed:
            host.restore()
        assert failed.value.checkpoint_valid is (None if second == "is cut" else True)
        assert host.manager.items == {}
    assert host.downloads == 2


def test_a_failed_restore_leaves_no_checkpoint_image_behind():
    """A container that cannot be created leaves no loaded image behind, as a failed load does."""
    manager = _RestoringManager(create_fails=True)
    supervisor = hooked_supervisor(
        manager, restore_checkpoint=lambda _sandbox_id, _checkpoint: _REFERENCE
    )

    with pytest.raises(SandboxRestoreFailed):
        supervisor.register_manifest(_moved_spec(), _members(), restore=_restore())
    assert manager.removed_images == [_CHECKPOINT]
    assert manager.kept == [_CHECKPOINT, None]


def test_a_restore_refused_once_created_leaves_neither_container_nor_image(monkeypatch):
    """The container goes first, so Docker lets the image it ran go after it."""
    spec = _moved_spec()
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    monkeypatch.setattr(ChatSandboxNetwork, "require_host_rules", lambda _self: None)
    volume = [{"Type": "volume", "Name": "anonymous", "Destination": "/data"}]
    built = _stopped_container(spec, checkpoint_id=_CHECKPOINT, status="created", mounts=volume)
    daemon = _Daemon(None, created=built)
    monkeypatch.setattr(manager.exact, "run", daemon.run)
    supervisor = hooked_supervisor(
        manager, restore_checkpoint=lambda _sandbox_id, _checkpoint: _REFERENCE
    )

    with pytest.raises(SandboxRestoreFailed, match="forbidden volume mount"):
        supervisor.register_manifest(spec, _members(), restore=_restore())

    assert [argv for argv in daemon.commands if "rm" in argv] == [
        ["docker", "rm", "--force", "--volumes", "container-restored"],
        ["docker", "image", "rm", _REFERENCE],
    ]


def _restoring_supervisor(manager: _RestoringManager, **options: Any):
    options.setdefault("restore_checkpoint", lambda _sandbox_id, _checkpoint: _REFERENCE)
    return hooked_supervisor(manager, transport_factory=_TransportFactory(), **options)


def _acquire_restored(
    supervisor, generation: int, *, thread_id: str = "athr_source", wait_until: float | None = None
):
    """The acquire of the claim that restores the group as ``generation``."""
    return supervisor.acquire(
        replace(_moved_spec(), generation=generation),
        thread_id=thread_id,
        owner=f"attempt:{generation}",
        activation_generation=generation,
        has_settled_context=True,
        manifest=_members(),
        restore=_restore(),
        wait_until=wait_until,
    )


def _assert_restored_as(supervisor, manager: _RestoringManager, lease, generation: int) -> None:
    """``lease`` holds the group's one registration and its one, running container."""
    group = supervisor.state.groups["asbx_shared"]
    assert group.spec.generation == generation
    assert lease.container_id == f"container-{generation}"
    assert [(item.container_id, item.running) for item in manager.list().readable] == [
        (lease.container_id, True)
    ]
    assert supervisor.state.leased_member(lease.thread_id, lease.token)[0] is group


def test_a_restore_nobody_waited_for_does_not_block_the_next_one():
    """Its caller has gone without the lease it was granted, so nothing else releases it."""
    manager = _RestoringManager()
    supervisor = _restoring_supervisor(manager)
    unanswered = _acquire_restored(supervisor, 2)

    lease = _acquire_restored(supervisor, 3)

    _assert_restored_as(supervisor, manager, lease, 3)
    # Should the first caller still come back, its lease reaches nothing of the new group.
    with pytest.raises(SessionLeaseLost):
        supervisor.abandon("athr_source", unanswered.token, lost=True)
    _assert_restored_as(supervisor, manager, lease, 3)


def _start_turn(supervisor, lease) -> None:
    _open_process(supervisor, lease)
    supervisor.start_turn(
        "athr_source", lease.token, prompt="continue", model="glm-5.1", reasoning_effort=None
    )


def _open_process(supervisor, lease) -> None:
    supervisor.ensure_resident(
        "athr_source",
        lease.token,
        _launch("athr_source", native_session_id="native-source", slot=0),
    )


def _open_terminal(supervisor, lease) -> None:
    supervisor.terminal_opened("athr_peer", start_seq=1)
    supervisor.abandon("athr_source", lease.token, lost=False)


def _open_operation(supervisor, lease) -> None:
    supervisor.operation_opened("athr_peer", start_seq=1)
    supervisor.abandon("athr_source", lease.token, lost=False)


@pytest.mark.parametrize("use", [_open_process, _start_turn, _open_terminal, _open_operation])
def test_a_restore_never_removes_an_older_generation_something_can_write_to(use):
    """The control plane moves no such group, so its container is kept, whatever it asks."""
    manager = _RestoringManager()
    supervisor = _restoring_supervisor(manager)
    use(supervisor, _acquire_restored(supervisor, 2))
    held = supervisor.state.groups["asbx_shared"]

    with pytest.raises(SessionBusy, match="older generation"):
        _acquire_restored(supervisor, 3)

    assert supervisor.state.groups["asbx_shared"] is held
    assert [item.container_id for item in manager.list().readable] == ["container-2"]


def test_a_restore_waits_for_an_older_generations_environment_preparation(monkeypatch):
    """Its container is kept until the preparation has let go of the workspace."""
    manager = _RestoringManager()
    supervisor = _restoring_supervisor(manager)
    _acquire_restored(supervisor, 2)
    life = supervisor.state.groups["asbx_shared"].life
    with supervisor.state.lock:
        hold = life.begin_exclusive_locked(ExclusiveHolder.ENVIRONMENT)

    with pytest.raises(SessionBusy, match="older generation"):
        _acquire_restored(supervisor, 3, wait_until=time.monotonic())
    assert [item.container_id for item in manager.list().readable] == ["container-2"]

    # The next claim is already waiting when the preparation ends.
    monkeypatch.setattr(
        supervisor.state.condition, "wait", lambda timeout=None: life.end_exclusive_locked(hold)
    )
    lease = _acquire_restored(supervisor, 3)
    _assert_restored_as(supervisor, manager, lease, 3)


def test_a_restore_waits_for_an_older_one_still_loading_and_replaces_it(monkeypatch):
    """The older request has ended, but the manager still loads the image it asked for."""
    manager = _RestoringManager()
    loading, waiting = threading.Event(), threading.Event()

    def load(_sandbox_id: str, _checkpoint: CheckpointRestore) -> str:
        if not loading.is_set():
            loading.set()
            assert waiting.wait(timeout=10)
        return _REFERENCE

    supervisor = _restoring_supervisor(manager, restore_checkpoint=load)
    condition = supervisor.state.condition
    wait = condition.wait

    def waited(timeout: float | None = None) -> bool:
        waiting.set()
        return wait(timeout)

    monkeypatch.setattr(condition, "wait", waited)
    with ThreadPoolExecutor() as pool:
        older = pool.submit(_acquire_restored, supervisor, 2)
        assert loading.wait(timeout=10)
        lease = pool.submit(_acquire_restored, supervisor, 3).result(timeout=20)
        # Granted just before it was replaced, or refused: nobody waits for it either way.
        error = older.exception(timeout=20)

    assert error is None or isinstance(error, SandboxError)
    _assert_restored_as(supervisor, manager, lease, 3)


def test_an_older_acquire_still_starting_leaves_the_restore_that_replaced_it_alone():
    class _SlowStart(_RestoringManager):
        def __init__(self) -> None:
            super().__init__()
            self.starting, self.replaced = threading.Event(), threading.Event()

        def start(self, spec, **kwargs):
            if spec.generation == 2:
                self.starting.set()
                assert self.replaced.wait(timeout=10)
            return super().start(spec, **kwargs)

    manager = _SlowStart()
    supervisor = _restoring_supervisor(manager)
    with ThreadPoolExecutor() as pool:
        older = pool.submit(_acquire_restored, supervisor, 2)
        assert manager.starting.wait(timeout=10)
        lease = _acquire_restored(supervisor, 3)
        manager.replaced.set()
        with pytest.raises(SandboxError, match="outside this chat/generation"):
            older.result(timeout=20)

    _assert_restored_as(supervisor, manager, lease, 3)


def test_an_older_acquire_takes_no_lease_on_the_generation_that_replaced_it(monkeypatch):
    """A sibling's claim replaces the group before the older acquire goes on.

    The newer manifest still names the older acquire's activation of its own chat.
    """
    manager = _RestoringManager()
    supervisor = _restoring_supervisor(manager)
    registration = supervisor._registration
    register = registration.register_manifest
    leases = []

    def replaced_once_registered(spec, *args, **kwargs):
        registered = register(spec, *args, **kwargs)
        if spec.generation == 2:
            leases.append(_acquire_restored(supervisor, 3, thread_id="athr_peer"))
        return registered

    monkeypatch.setattr(registration, "register_manifest", replaced_once_registered)

    with pytest.raises(SessionLeaseLost, match="newer generation"):
        _acquire_restored(supervisor, 2)

    _assert_restored_as(supervisor, manager, leases[0], 3)
    assert supervisor.state.member("athr_source")[1].lease_token is None


def test_a_checkpoint_names_the_start_that_actually_ran():
    manager = _Manager()
    supervisor = hooked_supervisor(manager)
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        start_seq=4,
    )
    assert lease is not None
    assert supervisor.state.groups["asbx_shared"].life.run.start_seq == 4

    # A later request registers the group, but nothing of it has run yet: a
    # checkpoint of a stop before then still belongs to the earlier run.
    supervisor.register_manifest(_spec(), _members(), expected_container_id="container-shared")
    assert supervisor.state.groups["asbx_shared"].life.run.start_seq == 4
    # Admitted, it counts in the run it joins.
    token, _ = supervisor.operation_opened("athr_source", start_seq=5)
    assert supervisor.state.groups["asbx_shared"].life.run.start_seq == 5
    supervisor.operation_closed("athr_source", token)
