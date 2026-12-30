"""Restorable checkpoints: export filtering, receipt storage, and capture."""

from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import subprocess
import tarfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from cloud_agent_host.archive import sandbox_archives
from cloud_agent_host.archive.sandbox_archive_bundle import BoundedDigestWriter
from cloud_agent_host.archive.sandbox_archive_s3 import SandboxArchiveReceipt
from cloud_agent_host.archive.sandbox_archives import SCRATCH_DISK_RESERVE_BYTES, ArchiveNoSpace
from cloud_agent_host.archive.sandbox_checkpoint_oci import (
    CheckpointContentUnavailable,
    _image_names,
    export_checkpoint_archive,
    export_from_content_store,
    prepare_restore_archive,
    read_base_layers,
)
from cloud_agent_host.archive.sandbox_checkpoints import (
    ContainerdContentStore,
    SandboxCheckpointCapture,
    SandboxCheckpointError,
    SandboxCheckpointReceipt,
    SandboxCheckpointStore,
)
from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_NAMESPACE_LABEL,
    CHECKPOINT_IMAGE_REPOSITORY,
    ArchiveExportTooLarge,
)
from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key

_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
_INDEX = "application/vnd.oci.image.index.v1+json"


def _digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def _descriptor(body: bytes, media_type: str = "application/octet-stream") -> dict[str, Any]:
    return {"mediaType": media_type, "digest": f"sha256:{_digest(body)}", "size": len(body)}


@dataclass
class _Image:
    """An OCI ``docker save`` stream built from layer bodies."""

    layers: list[bytes]
    extra_entries: list[tuple[tarfile.TarInfo, bytes | None]] | None = None
    nested_index: bool = False

    def manifest(self) -> bytes:
        return json.dumps(
            {
                "schemaVersion": 2,
                "mediaType": _MANIFEST,
                "config": _descriptor(self.config(), "application/vnd.oci.image.config.v1+json"),
                "layers": [_descriptor(layer) for layer in self.layers],
            },
            sort_keys=True,
        ).encode()

    def config(self) -> bytes:
        return json.dumps(
            {"rootfs": {"type": "layers", "diff_ids": [_digest(x) for x in self.layers]}}
        ).encode()

    def stream(self, *, blobs: list[bytes] | None = None) -> io.BytesIO:
        manifest = self.manifest()
        index_target = manifest
        documents: list[bytes] = [manifest, self.config(), *self.layers]
        if self.nested_index:
            nested = json.dumps(
                {
                    "schemaVersion": 2,
                    "mediaType": _INDEX,
                    "manifests": [_descriptor(manifest, _MANIFEST)],
                }
            ).encode()
            documents.append(nested)
            index_target = nested
        index = json.dumps(
            {
                "schemaVersion": 2,
                "mediaType": _INDEX,
                "manifests": [
                    _descriptor(index_target, _INDEX if self.nested_index else _MANIFEST)
                ],
            }
        ).encode()
        output = io.BytesIO()
        with tarfile.open(fileobj=output, mode="w") as archive:
            for directory in ("blobs", "blobs/sha256"):
                entry = tarfile.TarInfo(directory)
                entry.type = tarfile.DIRTYPE
                archive.addfile(entry)
            # docker save orders blobs by digest, so index.json comes last.
            for body in sorted(blobs if blobs is not None else documents, key=_digest):
                entry = tarfile.TarInfo(f"blobs/sha256/{_digest(body)}")
                entry.size = len(body)
                archive.addfile(entry, io.BytesIO(body))
            for name, body in (
                ("index.json", index),
                ("oci-layout", b'{"imageLayoutVersion":"1.0.0"}'),
            ):
                entry = tarfile.TarInfo(name)
                entry.size = len(body)
                archive.addfile(entry, io.BytesIO(body))
            for entry, body in self.extra_entries or []:
                archive.addfile(entry, None if body is None else io.BytesIO(body))
        output.seek(0)
        return output


BASE = [b"base-layer-one" * 50, b"base-layer-two" * 50]
NEW = b"the sandbox's own changes" * 200


def _names(archive: bytes) -> set[str]:
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        return {member.name for member in tar.getmembers()}


def _restorable(exported: bytes) -> None:
    """The export passes the checks a restoring host applies before loading."""
    prepare_restore_archive(
        io.BytesIO(exported),
        io.BytesIO(),
        reference="freeinference-checkpoint/test:" + "0" * 32,
        base_layers=frozenset(_digest(layer) for layer in BASE),
        max_bytes=10**7,
    )


@pytest.mark.parametrize("nested_index", [False, True])
def test_export_leaves_out_blobs_its_image_does_not_use(nested_index: bool) -> None:
    """A classic image store's `docker save` adds metadata blobs no manifest names."""
    image = _Image([*BASE, NEW], nested_index=nested_index)
    unused = b'{"legacy": "layer metadata"}'
    documents = [image.manifest(), image.config(), *BASE, NEW, unused]
    if nested_index:
        documents.append(
            json.dumps(
                {
                    "schemaVersion": 2,
                    "mediaType": _INDEX,
                    "manifests": [_descriptor(image.manifest(), _MANIFEST)],
                }
            ).encode()
        )
    output = io.BytesIO()

    archive = export_checkpoint_archive(
        image.stream(blobs=documents),
        output,
        base_layers=frozenset(_digest(layer) for layer in BASE),
        max_bytes=10**6,
    )

    blobs = {name for name in _names(output.getvalue()) if name.startswith("blobs/sha256/")}
    assert blobs == {
        f"blobs/sha256/{_digest(body)}" for body in (image.manifest(), image.config(), NEW)
    }
    assert archive.new_layers == (_digest(NEW),)
    _restorable(output.getvalue())


def test_export_refuses_a_large_blob_its_image_does_not_use() -> None:
    image = _Image([*BASE, NEW])
    stray = b"x" * (2 * 1024 * 1024)
    with pytest.raises(SandboxCheckpointError, match="does not use"):
        export_checkpoint_archive(
            image.stream(blobs=[image.manifest(), image.config(), *BASE, NEW, stray]),
            io.BytesIO(),
            base_layers=frozenset(_digest(layer) for layer in BASE),
            max_bytes=10**7,
        )


def test_export_refuses_a_blob_that_does_not_match_its_digest() -> None:
    image = _Image([*BASE, NEW])
    forged = io.BytesIO()
    with (
        tarfile.open(fileobj=image.stream(), mode="r") as source,
        tarfile.open(fileobj=forged, mode="w") as target,
    ):
        for member in source.getmembers():
            handle = source.extractfile(member)
            body = handle.read() if handle is not None else None
            if member.name == f"blobs/sha256/{_digest(NEW)}":
                assert body is not None
                body = b"X" + body[1:]
            target.addfile(member, None if body is None else io.BytesIO(body))
    forged.seek(0)

    with pytest.raises(SandboxCheckpointError, match="does not match its digest"):
        export_checkpoint_archive(
            forged,
            io.BytesIO(),
            base_layers=frozenset(_digest(layer) for layer in BASE),
            max_bytes=10**6,
        )


@pytest.mark.parametrize(
    ("entry_type", "name", "message"),
    [
        (tarfile.SYMTYPE, "blobs/sha256/" + "a" * 64, "non-regular"),
        (tarfile.REGTYPE, "etc/passwd", "unexpected file"),
        (tarfile.DIRTYPE, "blobs/other", "unexpected directory"),
    ],
)
def test_export_refuses_entries_an_image_archive_never_holds(
    entry_type: bytes, name: str, message: str
) -> None:
    entry = tarfile.TarInfo(name)
    entry.type = entry_type
    body: bytes | None = None
    if entry_type == tarfile.SYMTYPE:
        entry.linkname = "/etc/shadow"
    elif entry_type == tarfile.REGTYPE:
        body = b"root"
        entry.size = len(body)
    image = _Image([*BASE, NEW], extra_entries=[(entry, body)])

    with pytest.raises(SandboxCheckpointError, match=message):
        export_checkpoint_archive(
            image.stream(),
            io.BytesIO(),
            base_layers=frozenset(_digest(layer) for layer in BASE),
            max_bytes=10**6,
        )


def test_export_requires_new_layers_on_top_of_the_base_image() -> None:
    base = frozenset(_digest(layer) for layer in BASE)
    with pytest.raises(SandboxCheckpointError, match="adds no layer"):
        export_checkpoint_archive(
            _Image(list(BASE)).stream(), io.BytesIO(), base_layers=base, max_bytes=10**6
        )
    with pytest.raises(SandboxCheckpointError, match="does not extend"):
        export_checkpoint_archive(
            _Image([NEW]).stream(), io.BytesIO(), base_layers=base, max_bytes=10**6
        )
    with pytest.raises(SandboxCheckpointError, match="interleave"):
        export_checkpoint_archive(
            _Image([BASE[0], NEW, BASE[1]]).stream(),
            io.BytesIO(),
            base_layers=base,
            max_bytes=10**6,
        )


def test_export_refuses_a_manifest_naming_a_missing_new_layer() -> None:
    image = _Image([*BASE, NEW])
    documents = [image.manifest(), image.config()]

    with pytest.raises(SandboxCheckpointError, match="missing a new layer"):
        export_checkpoint_archive(
            image.stream(blobs=documents),
            io.BytesIO(),
            base_layers=frozenset(_digest(layer) for layer in BASE),
            max_bytes=10**6,
        )


def test_export_enforces_the_archive_size_limit() -> None:
    with pytest.raises(SandboxCheckpointError, match="size limit"):
        export_checkpoint_archive(
            _Image([*BASE, NEW]).stream(),
            io.BytesIO(),
            base_layers=frozenset(_digest(layer) for layer in BASE),
            max_bytes=1024,
        )


def test_base_layers_skip_platform_manifests_that_were_never_pulled() -> None:
    image = _Image(list(BASE))
    manifest = image.manifest()
    absent = json.dumps({"schemaVersion": 2, "mediaType": _MANIFEST, "layers": []}).encode()
    nested = json.dumps(
        {
            "schemaVersion": 2,
            "mediaType": _INDEX,
            "manifests": [_descriptor(manifest, _MANIFEST), _descriptor(absent, _MANIFEST)],
        }
    ).encode()
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for body in (manifest, image.config(), nested, *BASE):
            entry = tarfile.TarInfo(f"blobs/sha256/{_digest(body)}")
            entry.size = len(body)
            archive.addfile(entry, io.BytesIO(body))
        index = json.dumps({"manifests": [_descriptor(nested, _INDEX)]}).encode()
        entry = tarfile.TarInfo("index.json")
        entry.size = len(index)
        archive.addfile(entry, io.BytesIO(index))
    output.seek(0)

    assert read_base_layers(output) == frozenset(_digest(layer) for layer in BASE)


def _receipt(sandbox_id: str = "asbx_one") -> SandboxCheckpointReceipt:
    return SandboxCheckpointReceipt(
        checkpoint_id="c" * 32,
        sandbox_id=sandbox_id,
        generation=3,
        container_id="container-1234567890",
        base_image="sha256:" + "b" * 64,
        runtime_id="claude-code",
        runtime_version="2.1.0",
        object_key=checkpoint_object_key(
            sandbox_id=sandbox_id, generation=3, checkpoint_id="c" * 32
        ),
        version_id="v1",
        sha256="e" * 64,
        size_bytes=4096,
        new_layer_bytes=2048,
        layer_count=3,
        created_at="2026-10-13T12:00:00+00:00",
        members=({"thread_id": "athr_one", "native_session_id": "n", "last_settled_job_id": "j"},),
        durations_ms={"commit": 10},
    )


def test_store_keeps_the_latest_receipt_per_sandbox(tmp_path) -> None:
    store = SandboxCheckpointStore(tmp_path / "checkpoints")

    assert store.latest("asbx_one") is None
    store.save(_receipt())

    assert store.latest("asbx_one") == _receipt()
    assert store.latest("asbx_two") is None
    assert (tmp_path / "checkpoints").stat().st_mode & 0o777 == 0o700


def test_store_reports_an_unreadable_or_unversioned_receipt_as_absent(tmp_path) -> None:
    store = SandboxCheckpointStore(tmp_path)
    store.save(_receipt())
    path = next(tmp_path.glob("*.json"))
    payload = json.loads(path.read_bytes())
    del payload["format_version"]

    for damaged in ("{not json", json.dumps(payload)):
        path.write_text(damaged)
        assert store.latest("asbx_one") is None


class _FakeDocker:
    """Answer the Docker commands of a capture, and keep the images it commits until removed."""

    def __init__(self, base: _Image, committed: _Image, *, namespace: str = "pool-east") -> None:
        self.base = base
        self.committed = committed
        self.commands: list[list[str]] = []
        #: ``None`` is a commit that goes on until its client is killed.
        self.commit_returncode: int | None = 0
        self.commit_killed = False
        self.list_returncode = 0
        #: What the container's own files take, and the layer that a commit makes of them.
        self.own_bytes = self.layer_bytes = str(len(NEW))
        self.now = 100.0
        self.namespace = namespace
        #: The namespace label of each checkpoint image, by its name.
        self.images: dict[str, str] = {}
        #: The image of each container.
        self.container_images: list[str] = []

    def run(self, argv: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.commands.append(argv)
        returncode, lines = 0, []
        match argv[1:3]:
            case ["container", "inspect"]:
                lines = [self.own_bytes]
            case ["image", "history"]:
                lines = [self.layer_bytes, *(str(len(layer)) for layer in reversed(BASE))]
            case ["image", "rm"]:
                returncode = 0 if self.images.pop(argv[-1], None) else 1
            case ["image", "ls"]:
                returncode = self.list_returncode
                lines = [
                    image
                    for image, namespace in self.images.items()
                    if f"label={CHAT_NAMESPACE_LABEL}={namespace}" in argv
                ]
            case ["container", "ls"]:
                returncode, lines = self.list_returncode, self.container_images
        return subprocess.CompletedProcess(argv, returncode, "\n".join(lines), "")

    def popen(self, argv: list[str], **_kwargs: Any) -> Any:
        self.commands.append(argv)
        if argv[1:3] == ["container", "commit"]:
            return self._commit(argv)
        if argv[1:3] in (["container", "inspect"], ["image", "history"]):
            self.commands.pop()
            answer = self.run(argv)
            return SimpleNamespace(
                communicate=lambda timeout=None: (answer.stdout.encode(), None),
                poll=lambda: answer.returncode,
                wait=lambda timeout=None: answer.returncode,
                stdout=None,
            )
        stream = self.base.stream() if argv[-1] == "sha256:base" else self.committed.stream()
        return SimpleNamespace(
            stdout=stream,
            wait=lambda timeout=None: 0,
            poll=lambda: 0,
            kill=lambda: None,
        )

    def _commit(self, argv: list[str]) -> Any:
        if self.commit_returncode == 0:
            self.images[argv[-1]] = self.namespace

        def wait(timeout: float) -> int:
            if self.commit_returncode is None:
                self.now += 60
                raise subprocess.TimeoutExpired(argv, timeout)
            return self.commit_returncode

        def kill() -> None:
            self.commit_killed, self.commit_returncode = True, -9

        return SimpleNamespace(
            stdout=None, wait=wait, poll=lambda: self.commit_returncode, kill=kill
        )


def _spec(**overrides: Any) -> Any:
    values = {
        "sandbox_id": "asbx_one",
        "generation": 3,
        "runtime_id": "claude-code",
        "runtime_version": "2.1.0",
        "sandbox_image_digest": "sha256:base",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _member() -> Any:
    return SimpleNamespace(
        thread_id="athr_one",
        native_session_id="native-1",
        last_settled_job_id="ajob_1",
        context_status="live",
    )


def _capture(tmp_path, docker: _FakeDocker) -> SandboxCheckpointCapture:
    return SandboxCheckpointCapture(
        docker_binary="docker",
        spool_dir=tmp_path / "spool",
        store=SandboxCheckpointStore(tmp_path / "checkpoints"),
        run=docker.run,
        popen=docker.popen,
        clock=lambda: docker.now,
        now=lambda: datetime(2026, 10, 13, 12, tzinfo=UTC),
    )


def test_capture_commits_exports_uploads_and_records_the_receipt(tmp_path) -> None:
    docker = _FakeDocker(_Image(list(BASE)), _Image([*BASE, NEW]))
    # The most that an archive of 1 MB may hold.
    docker.own_bytes = docker.layer_bytes = "4000000"
    capture = _capture(tmp_path, docker)
    uploads: list[dict[str, Any]] = []

    def upload(**kwargs: Any) -> SandboxArchiveReceipt:
        body = kwargs["body"].read()
        assert len(body) == kwargs["size"]
        assert _digest(body) == kwargs["sha256"]
        uploads.append(kwargs | {"bytes": body})
        return SandboxArchiveReceipt(
            phase="checkpoint",
            bucket="freeinference",
            key=checkpoint_object_key(
                sandbox_id=kwargs["sandbox_id"],
                generation=kwargs["generation"],
                checkpoint_id=kwargs["checkpoint_id"],
            ),
            size=kwargs["size"],
            sha256=kwargs["sha256"],
            version_id="version-1",
        )

    receipt = capture.capture(
        _spec(),
        SimpleNamespace(container_id="container-1234567890", running=False, image="sha256:base"),
        [_member()],
        upload=upload,
        max_bytes=10**6,
        deadline=1_000.0,
    )

    commit = docker.commands[1]
    assert commit[:5] == ["docker", "container", "commit", "--pause=false", "container-1234567890"]
    reference = commit[5]
    assert reference.startswith(f"{CHECKPOINT_IMAGE_REPOSITORY}/")
    assert ["docker", "image", "save", "sha256:base"] in docker.commands
    assert ["docker", "image", "save", reference] in docker.commands
    assert docker.commands[-1] == ["docker", "image", "rm", reference]
    assert len(uploads) == 1
    assert uploads[0]["sandbox_id"] == "asbx_one"
    assert uploads[0]["generation"] == 3
    assert uploads[0]["checkpoint_id"] == receipt.checkpoint_id == reference.rsplit(":", 1)[1]
    assert f"blobs/sha256/{_digest(NEW)}" in _names(uploads[0]["bytes"])
    assert receipt.new_layer_bytes == len(NEW)
    assert receipt.layer_count == 3
    assert receipt.version_id == "version-1"
    assert receipt.as_dict()["members"] == [
        {
            "thread_id": "athr_one",
            "native_session_id": "native-1",
            "last_settled_job_id": "ajob_1",
            "context_status": "live",
        }
    ]
    assert capture.store.latest("asbx_one") == receipt

    # A second capture reuses the base image's layers instead of saving it again.
    capture.capture(
        _spec(),
        SimpleNamespace(container_id="container-1234567890", running=False, image="sha256:base"),
        [],
        upload=upload,
        max_bytes=10**6,
        deadline=1_000.0,
    )
    assert docker.commands.count(["docker", "image", "save", "sha256:base"]) == 1


def test_capture_removes_the_commit_image_when_upload_fails(tmp_path) -> None:
    docker = _FakeDocker(_Image(list(BASE)), _Image([*BASE, NEW]))
    capture = _capture(tmp_path, docker)

    def upload(**_kwargs: Any) -> SandboxArchiveReceipt:
        raise RuntimeError("S3 unavailable")

    with pytest.raises(RuntimeError, match="S3 unavailable"):
        capture.capture(
            _spec(),
            SimpleNamespace(container_id="container-1234567890", running=False, image="i"),
            [],
            upload=upload,
            max_bytes=10**6,
            deadline=1e3,
        )

    assert docker.commands[-1][:3] == ["docker", "image", "rm"]
    assert capture.store.latest("asbx_one") is None


def test_capture_refuses_a_running_container_and_a_failed_commit(tmp_path) -> None:
    docker = _FakeDocker(_Image(list(BASE)), _Image([*BASE, NEW]))
    capture = _capture(tmp_path, docker)

    with pytest.raises(SandboxCheckpointError, match="running"):
        capture.capture(
            _spec(),
            SimpleNamespace(container_id="c" * 12, running=True, image="i"),
            [],
            upload=lambda **_: None,  # type: ignore[arg-type,return-value]
            max_bytes=10**6,
            deadline=1e3,
        )
    assert docker.commands == []

    docker.commit_returncode = 1
    with pytest.raises(SandboxCheckpointError, match="commit failed"):
        capture.capture(
            _spec(),
            SimpleNamespace(container_id="c" * 12, running=False, image="i"),
            [],
            upload=lambda **_: None,  # type: ignore[arg-type,return-value]
            max_bytes=10**6,
            deadline=1e3,
        )
    assert [command[1:3] for command in docker.commands] == [
        ["container", "inspect"],
        ["container", "commit"],
    ]


def test_capture_removes_an_image_a_timed_out_commit_may_still_create(tmp_path) -> None:
    """Killing the Docker client does not stop the daemon finishing the commit."""
    docker = _FakeDocker(_Image(list(BASE)), _Image([*BASE, NEW]))
    docker.commit_returncode = None
    capture = _capture(tmp_path, docker)

    with pytest.raises(subprocess.TimeoutExpired):
        capture.capture(
            _spec(),
            SimpleNamespace(container_id="c" * 12, running=False, image="i"),
            [],
            upload=lambda **_: None,  # type: ignore[arg-type,return-value]
            max_bytes=10**6,
            deadline=1e3,
        )

    assert docker.commit_killed
    reference = docker.commands[1][-1]
    assert docker.commands[-1] == ["docker", "image", "rm", reference]


def _refuses(tmp_path, docker: _FakeDocker, error: type[Exception]) -> list[list[str]]:
    """The Docker commands of a capture that ends with ``error`` and leaves nothing."""
    with pytest.raises(error):
        _capture(tmp_path, docker).capture(
            _spec(),
            SimpleNamespace(container_id="c" * 12, running=False, image="i"),
            [],
            upload=lambda **_: pytest.fail("nothing to upload"),  # type: ignore[arg-type,return-value]
            max_bytes=10**6,
            deadline=1e3,
        )
    assert docker.images == {}
    return [command[1:3] for command in docker.commands]


_COMMITTED = [["container", "inspect"], ["container", "commit"], ["image", "history"]]


@pytest.mark.parametrize(
    ("own", "layer", "error", "commands"),
    [
        ("4000001", "10", ArchiveExportTooLarge, _COMMITTED[:1]),
        ("10", "4000001", ArchiveExportTooLarge, [*_COMMITTED, ["image", "rm"]]),
        ("-1", "10", SandboxCheckpointError, _COMMITTED[:1]),
        ("10", "", SandboxCheckpointError, [*_COMMITTED, ["image", "rm"]]),
    ],
    ids=["container", "image", "container-unknown", "image-unknown"],
)
def test_a_sandbox_that_no_archive_could_hold_gets_no_checkpoint(
    tmp_path, own, layer, error, commands
) -> None:
    docker = _FakeDocker(_Image(list(BASE)), _Image([*BASE, NEW]))
    docker.own_bytes, docker.layer_bytes = own, layer
    assert _refuses(tmp_path, docker, error) == commands


@pytest.mark.parametrize(
    ("free", "commit", "commands"),
    [
        ([len(NEW) - 1], 0, _COMMITTED[:1]),
        ([len(NEW), 1, 0], None, [*_COMMITTED[:2], ["image", "rm"]]),
        ([len(NEW), 1, 0], 0, [*_COMMITTED, ["image", "save"], ["image", "save"], ["image", "rm"]]),
    ],
    ids=["before", "commit", "export"],
)
def test_a_checkpoint_leaves_free_what_every_archive_leaves(
    tmp_path, monkeypatch, free, commit, commands
) -> None:
    docker = _FakeDocker(_Image(list(BASE)), _Image([*BASE, NEW]))
    docker.commit_returncode = commit
    room = iter(free)
    monkeypatch.setattr(
        sandbox_archives.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=SCRATCH_DISK_RESERVE_BYTES + next(room, 0)),
    )
    assert _refuses(tmp_path, docker, ArchiveNoSpace) == commands
    assert docker.commit_killed is (commit is None)


def test_a_checkpoints_copy_leaves_room_on_its_own_disk(tmp_path, monkeypatch) -> None:
    """The host's state, which the copy is written to, can be on another disk than Docker's data."""
    docker = _FakeDocker(_Image(list(BASE)), _Image([*BASE, NEW]))
    monkeypatch.setattr(
        sandbox_archives.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(
            free=0 if tmp_path in [Path(path), *Path(path).parents] else 1 << 40
        ),
    )
    assert _refuses(tmp_path, docker, ArchiveNoSpace)[:2] == _COMMITTED[:2]


def _docker_with_images(images: dict[str, str], *, used: list[str]) -> _FakeDocker:
    docker = _FakeDocker(_Image(list(BASE)), _Image([*BASE, NEW]))
    docker.images = dict(images)
    docker.container_images = used
    return docker


def test_only_this_deployments_unused_checkpoint_images_are_removed(tmp_path) -> None:
    left, restored, foreign = (
        f"{CHECKPOINT_IMAGE_REPOSITORY}/{name * 32}:{'1' * 32}" for name in "abc"
    )
    docker = _docker_with_images(
        {left: "pool-east", restored: "pool-east", foreign: "pool-west"},
        used=["python:3.12-slim", restored],
    )

    _capture(tmp_path, docker).remove_unused_images("pool-east")

    assert set(docker.images) == {restored, foreign}
    listing = docker.commands[0]
    assert f"reference={CHECKPOINT_IMAGE_REPOSITORY}/*:*" in listing
    # Docker refuses to remove an image that a container uses, unless it is forced.
    assert docker.commands[-1] == ["docker", "image", "rm", left]


def test_no_checkpoint_image_is_removed_when_docker_cannot_say_which_are_used(tmp_path) -> None:
    images = {f"{CHECKPOINT_IMAGE_REPOSITORY}/{'a' * 32}:{'1' * 32}": "pool-east"}
    docker = _docker_with_images(images, used=[])
    run = docker.run

    def failing(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if argv[1:3] == ["container", "ls"]:
            raise subprocess.TimeoutExpired(argv, 30)
        return run(argv, **kwargs)

    docker.run = failing  # type: ignore[method-assign]
    _capture(tmp_path, docker).remove_unused_images("pool-east")
    assert docker.images == images

    docker.run = run  # type: ignore[method-assign]
    docker.list_returncode = 1
    _capture(tmp_path, docker).remove_unused_images("pool-east")
    assert docker.images == images


class _PeakBytes(io.BytesIO):
    """Remember the largest size the spool ever reached."""

    peak = 0

    def write(self, data: Any) -> int:
        written = super().write(data)
        self.peak = max(self.peak, self.tell())
        return written


def test_export_refuses_an_oversized_layer_before_writing_it() -> None:
    limit = 1024 * 1024
    large = b"x" * (8 * 1024 * 1024)
    output = _PeakBytes()

    with pytest.raises(SandboxCheckpointError, match="size limit"):
        export_checkpoint_archive(
            _Image([*BASE, large]).stream(),
            output,
            base_layers=frozenset(_digest(layer) for layer in BASE),
            max_bytes=limit,
        )

    # The 8 MiB layer is refused from its declared size; scratch stays bounded.
    assert output.peak <= limit


class _BlockingStream:
    """A docker save pipe that never produces data until its process dies."""

    def __init__(self) -> None:
        self.killed = threading.Event()

    def read(self, _amount: int = -1) -> bytes:
        self.killed.wait(timeout=10)
        return b""

    def close(self) -> None:
        return


def test_a_stalled_export_is_killed_at_the_deadline_and_cleaned_up(tmp_path) -> None:
    docker = _FakeDocker(_Image(list(BASE)), _Image([*BASE, NEW]))
    stalled = _BlockingStream()
    kills: list[str] = []

    def popen(argv: list[str], **_kwargs: Any) -> Any:
        if argv[2] != "save" or argv[-1] == "sha256:base":
            return docker.popen(argv)
        docker.commands.append(argv)

        def kill() -> None:
            kills.append(argv[-1])
            stalled.killed.set()

        return SimpleNamespace(
            stdout=stalled,
            wait=lambda timeout=None: -9 if stalled.killed.is_set() else 0,
            poll=lambda: -9 if stalled.killed.is_set() else None,
            kill=kill,
        )

    capture = SandboxCheckpointCapture(
        docker_binary="docker",
        spool_dir=tmp_path / "spool",
        store=SandboxCheckpointStore(tmp_path / "checkpoints"),
        run=docker.run,
        popen=popen,
    )
    started = time.monotonic()

    with pytest.raises(SandboxCheckpointError, match="deadline expired"):
        capture.capture(
            _spec(),
            SimpleNamespace(container_id="container-1234567890", running=False, image="i"),
            [],
            upload=lambda **_: pytest.fail("a stalled export must not upload"),  # type: ignore[arg-type,return-value]
            max_bytes=10**6,
            deadline=time.monotonic() + 0.5,
        )

    assert time.monotonic() - started < 3
    assert kills, "the stalled docker save was never killed"
    assert docker.commands[-1][:3] == ["docker", "image", "rm"]


def _content_store(root: Any, *images: _Image) -> Any:
    """Write images' blobs into a containerd-style content store directory."""
    blobs = root / "blobs" / "sha256"
    blobs.mkdir(parents=True, exist_ok=True)
    for image in images:
        for body in (image.manifest(), image.config(), *image.layers):
            (blobs / _digest(body)).write_bytes(body)
    return root


def _descriptor_json(image: _Image) -> str:
    return json.dumps(_descriptor(image.manifest(), _MANIFEST))


def test_content_store_export_copies_only_the_new_layer_in_docker_save_layout(tmp_path) -> None:
    base, committed = _Image(list(BASE)), _Image([*BASE, NEW])
    store = ContainerdContentStore(_content_store(tmp_path, base, committed))
    output = io.BytesIO()

    archive = export_from_content_store(
        store,
        output,
        image=_descriptor(committed.manifest(), _MANIFEST),
        base=_descriptor(base.manifest(), _MANIFEST),
        reference="freeinference-checkpoint/abc:def",
        max_bytes=10**6,
    )

    assert archive.new_layers == (_digest(NEW),)
    assert archive.new_layer_bytes == len(NEW)
    with tarfile.open(fileobj=io.BytesIO(output.getvalue())) as tar:
        names = set(tar.getnames())
        index = json.loads(tar.extractfile("index.json").read())  # type: ignore[union-attr]
        legacy = json.loads(tar.extractfile("manifest.json").read())  # type: ignore[union-attr]
    assert {f"blobs/sha256/{_digest(layer)}" for layer in BASE}.isdisjoint(names)
    assert {
        f"blobs/sha256/{_digest(NEW)}",
        f"blobs/sha256/{_digest(committed.manifest())}",
        f"blobs/sha256/{_digest(committed.config())}",
        "index.json",
        "manifest.json",
        "oci-layout",
    } <= names
    assert index["manifests"][0]["digest"] == f"sha256:{_digest(committed.manifest())}"
    assert index["manifests"][0]["annotations"] == {
        "io.containerd.image.name": "docker.io/freeinference-checkpoint/abc:def",
        "org.opencontainers.image.ref.name": "def",
    }
    assert legacy[0]["RepoTags"] == ["freeinference-checkpoint/abc:def"]
    assert len(legacy[0]["Layers"]) == 3
    assert hashlib.sha256(output.getvalue()).hexdigest() == (
        "23d69bb303176b74c9cd27e6e2363ef2a650be23604acc58b71eb30f2117bd88"
    )
    # The same structural checks the save path applies hold for this archive.
    assert export_checkpoint_archive(
        io.BytesIO(output.getvalue()),
        io.BytesIO(),
        base_layers=frozenset(_digest(layer) for layer in BASE),
        max_bytes=10**6,
    ).new_layers == (_digest(NEW),)


@pytest.mark.parametrize("source", ["image save", "content store"])
def test_an_export_writes_large_blocks_and_the_same_archive(tmp_path, monkeypatch, source) -> None:
    large = bytes(range(256)) * (8 * 4096)
    base, committed = _Image(list(BASE)), _Image([*BASE, large])
    store = ContainerdContentStore(_content_store(tmp_path, base, committed))

    def exported() -> tuple[str, int]:
        """The archive's digest, and how often its writer looked for room."""
        checks: list[None] = []
        output = BoundedDigestWriter(
            io.BytesIO(),
            limits=(),
            what="a checkpoint",
            source="export",
            check=lambda: checks.append(None),
        )
        if source == "image save":
            export_checkpoint_archive(
                committed.stream(),
                output,  # type: ignore[arg-type]
                base_layers=frozenset(_digest(layer) for layer in BASE),
                max_bytes=10**8,
            )
        else:
            export_from_content_store(
                store,
                output,  # type: ignore[arg-type]
                image=_descriptor(committed.manifest(), _MANIFEST),
                base=_descriptor(base.manifest(), _MANIFEST),
                reference="checkpoint/abc:def",
                max_bytes=10**8,
            )
        return output.sha256, len(checks)

    digest, checks = exported()
    opened = tarfile.open

    def with_default_blocks(**options: Any) -> tarfile.TarFile:
        options.pop("bufsize", None)
        options.pop("copybufsize", None)
        return opened(**options)

    monkeypatch.setattr(tarfile, "open", with_default_blocks)
    default_digest, default_checks = exported()

    assert digest == default_digest
    # Two for each 256 KiB of the 8 MiB, and a few for the rest and the end.
    assert checks <= 2 * 32 + 8 < default_checks


def test_a_layer_the_image_lists_twice_is_stored_once_and_restores(tmp_path) -> None:
    """As ``docker image save`` writes it: a restore refuses an archive that repeats a blob."""
    base, committed = _Image(list(BASE)), _Image([*BASE, NEW, NEW])
    output, restored = io.BytesIO(), io.BytesIO()

    archive = export_from_content_store(
        ContainerdContentStore(_content_store(tmp_path, base, committed)),
        output,
        image=_descriptor(committed.manifest(), _MANIFEST),
        base=_descriptor(base.manifest(), _MANIFEST),
        reference="checkpoint/abc:def",
        max_bytes=10**6,
    )
    output.seek(0)
    prepare_restore_archive(
        output,
        restored,
        reference="checkpoint/abc:def",
        base_layers=frozenset(_digest(layer) for layer in BASE),
        max_bytes=10**6,
    )

    assert archive.new_layers == (_digest(NEW), _digest(NEW))
    with tarfile.open(fileobj=io.BytesIO(restored.getvalue())) as tar:
        assert tar.getnames().count(f"blobs/sha256/{_digest(NEW)}") == 1
        listed = json.loads(tar.extractfile("manifest.json").read())  # type: ignore[union-attr]
    assert listed[0]["Layers"][-2:] == [f"blobs/sha256/{_digest(NEW)}"] * 2


def test_content_store_export_reports_missing_blobs_as_unavailable(tmp_path) -> None:
    base, committed = _Image(list(BASE)), _Image([*BASE, NEW])
    root = _content_store(tmp_path, base, committed)
    store = ContainerdContentStore(root)
    (root / "blobs" / "sha256" / _digest(NEW)).unlink()

    with pytest.raises(CheckpointContentUnavailable):
        export_from_content_store(
            store,
            io.BytesIO(),
            image=_descriptor(committed.manifest(), _MANIFEST),
            base=_descriptor(base.manifest(), _MANIFEST),
            reference="freeinference-checkpoint/abc:def",
            max_bytes=10**6,
        )
    with pytest.raises(CheckpointContentUnavailable):
        export_from_content_store(
            store,
            io.BytesIO(),
            image=_descriptor(committed.manifest(), _MANIFEST),
            base=_descriptor(b"an image this daemon never pulled", _MANIFEST),
            reference="freeinference-checkpoint/abc:def",
            max_bytes=10**6,
        )


def test_content_store_export_refuses_a_damaged_layer_instead_of_falling_back(tmp_path) -> None:
    base, committed = _Image(list(BASE)), _Image([*BASE, NEW])
    root = _content_store(tmp_path, base, committed)
    (root / "blobs" / "sha256" / _digest(NEW)).write_bytes(b"X" + NEW[1:])

    with pytest.raises(SandboxCheckpointError, match="does not match its digest") as excinfo:
        export_from_content_store(
            ContainerdContentStore(root),
            io.BytesIO(),
            image=_descriptor(committed.manifest(), _MANIFEST),
            base=_descriptor(base.manifest(), _MANIFEST),
            reference="freeinference-checkpoint/abc:def",
            max_bytes=10**6,
        )
    assert not isinstance(excinfo.value, CheckpointContentUnavailable)


def test_content_store_export_is_sized_before_anything_is_written(tmp_path) -> None:
    large = b"y" * (2 * 1024 * 1024)
    base, committed = _Image(list(BASE)), _Image([*BASE, large])
    output = _PeakBytes()

    with pytest.raises(SandboxCheckpointError, match="size limit"):
        export_from_content_store(
            ContainerdContentStore(_content_store(tmp_path, base, committed)),
            output,
            image=_descriptor(committed.manifest(), _MANIFEST),
            base=_descriptor(base.manifest(), _MANIFEST),
            reference="freeinference-checkpoint/abc:def",
            max_bytes=1024 * 1024,
        )
    assert output.peak == 0


class _InspectingDocker(_FakeDocker):
    """Also answer `docker image inspect --format {{json .Descriptor}}`."""

    def run(self, argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if argv[1:3] == ["image", "inspect"]:
            self.commands.append(argv)
            image = self.base if argv[-1] == "sha256:base" else self.committed
            return subprocess.CompletedProcess(argv, 0, _descriptor_json(image), "")
        return super().run(argv, **kwargs)


def _direct_capture(tmp_path, docker: _FakeDocker, content_dir: Any) -> SandboxCheckpointCapture:
    return SandboxCheckpointCapture(
        docker_binary="docker",
        spool_dir=tmp_path / "spool",
        store=SandboxCheckpointStore(tmp_path / "checkpoints"),
        run=docker.run,
        popen=docker.popen,
        clock=lambda: 100.0,
        now=lambda: datetime(2026, 10, 13, 12, tzinfo=UTC),
        content_dir=content_dir,
    )


def _recording_upload(uploads: list[bytes]) -> Any:
    def upload(**kwargs: Any) -> SandboxArchiveReceipt:
        uploads.append(kwargs["body"].read())
        return SandboxArchiveReceipt(
            phase="checkpoint",
            bucket="freeinference",
            key=checkpoint_object_key(
                sandbox_id=kwargs["sandbox_id"],
                generation=kwargs["generation"],
                checkpoint_id=kwargs["checkpoint_id"],
            ),
            size=kwargs["size"],
            sha256=kwargs["sha256"],
            version_id="v",
        )

    return upload


def test_capture_reads_the_new_layer_from_the_content_store_without_saving(tmp_path) -> None:
    base, committed = _Image(list(BASE)), _Image([*BASE, NEW])
    docker = _InspectingDocker(base, committed)
    content = _content_store(tmp_path / "content", base, committed)
    uploads: list[bytes] = []

    receipt = _direct_capture(tmp_path, docker, content).capture(
        _spec(),
        SimpleNamespace(container_id="container-1234567890", running=False, image="i"),
        [],
        upload=_recording_upload(uploads),
        max_bytes=10**6,
        deadline=1e3,
    )

    assert not any(command[1:3] == ["image", "save"] for command in docker.commands)
    assert "base_scan" not in receipt.durations_ms
    assert receipt.new_layer_bytes == len(NEW)
    assert f"blobs/sha256/{_digest(NEW)}" in _names(uploads[0])
    assert docker.commands[-1][:3] == ["docker", "image", "rm"]


def test_capture_reports_no_receipt_for_an_upload_without_a_version(tmp_path) -> None:
    """A restore is signed a read of exactly the committed version, so it must have one."""
    base, committed = _Image(list(BASE)), _Image([*BASE, NEW])
    docker = _InspectingDocker(base, committed)
    content = _content_store(tmp_path / "content", base, committed)
    upload = _recording_upload([])

    with pytest.raises(SandboxCheckpointError, match="no object version"):
        _direct_capture(tmp_path, docker, content).capture(
            _spec(),
            SimpleNamespace(container_id="container-1234567890", running=False, image="i"),
            [],
            upload=lambda **kwargs: dataclasses.replace(upload(**kwargs), version_id=None),
            max_bytes=10**6,
            deadline=1e3,
        )


@pytest.mark.parametrize("prepare", ["no-mount", "empty-mount", "other-daemon"])
def test_capture_falls_back_to_image_save_without_a_usable_content_store(
    tmp_path, prepare: str
) -> None:
    base, committed = _Image(list(BASE)), _Image([*BASE, NEW])
    docker = _InspectingDocker(base, committed)
    content = tmp_path / "content"
    if prepare == "empty-mount":
        content.mkdir()
    elif prepare == "other-daemon":
        _content_store(content, _Image([b"unrelated"]))
    uploads: list[bytes] = []

    receipt = _direct_capture(tmp_path, docker, content).capture(
        _spec(),
        SimpleNamespace(container_id="container-1234567890", running=False, image="i"),
        [],
        upload=_recording_upload(uploads),
        max_bytes=10**6,
        deadline=1e3,
    )

    assert any(command[1:3] == ["image", "save"] for command in docker.commands)
    assert receipt.new_layer_bytes == len(NEW)
    # A partial content-store attempt never leaks into the uploaded archive.
    assert export_checkpoint_archive(
        io.BytesIO(uploads[0]),
        io.BytesIO(),
        base_layers=frozenset(_digest(layer) for layer in BASE),
        max_bytes=10**6,
    ).new_layers == (_digest(NEW),)


@pytest.mark.parametrize("prepare", ["no-mount", "empty-mount"])
def test_a_missing_content_store_is_reported_once(
    tmp_path, prepare: str, caplog: pytest.LogCaptureFixture
) -> None:
    base, committed = _Image(list(BASE)), _Image([*BASE, NEW])
    content = tmp_path / "content"
    if prepare == "empty-mount":
        content.mkdir()
    capture = _direct_capture(tmp_path, _InspectingDocker(base, committed), content)

    for _ in range(2):
        capture.capture(
            _spec(),
            SimpleNamespace(container_id="container-1234567890", running=False, image="i"),
            [],
            upload=_recording_upload([]),
            max_bytes=10**6,
            deadline=1e3,
        )

    events = [getattr(record, "event", None) for record in caplog.records]
    assert events.count("sandbox_checkpoint_content_unavailable") == 1


@pytest.mark.parametrize(
    ("reference", "expected"),
    [
        ("freeinference-checkpoint/abc:def", "docker.io/freeinference-checkpoint/abc:def"),
        ("ubuntu:24.04", "docker.io/library/ubuntu:24.04"),
        ("ghcr.io/org/image:tag", "ghcr.io/org/image:tag"),
        ("localhost/image:tag", "localhost/image:tag"),
    ],
)
def test_image_names_match_dockers_normalisation(reference: str, expected: str) -> None:
    assert _image_names(reference) == (expected, expected.rsplit(":", 1)[1])
