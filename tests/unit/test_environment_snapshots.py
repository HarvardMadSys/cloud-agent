"""Installation snapshots: the shared contract, and each host step that builds or uses one."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from dataclasses import replace
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from tests.support.archive_policy import archive_hooks
from tests.unit.test_chat_group_network import _world
from tests.unit.test_repository_environments import _Backend
from tests.unit.test_sandbox_restore import _inspection
from tests.unit.test_shared_session_supervisor import _Manager, _members, _spec

from cloud_agent_host.archive.sandbox_checkpoints import CheckpointArchiveInvalid
from cloud_agent_host.container.chat_sandbox import (
    ENVIRONMENT_TEST_LABEL,
    ChatSandboxManager,
    ChatSandboxSpec,
)
from cloud_agent_host.container.chat_sandbox_models import CHAT_ENVIRONMENT_SNAPSHOT_LABEL
from cloud_agent_host.container.sandbox import (
    SANDBOX_GID,
    SANDBOX_UID,
    ContainerBackend,
    SandboxError,
)
from cloud_agent_host.environment.environment_preparation import EnvironmentPreparation
from cloud_agent_host.environment.environment_run import environment_run_spec
from cloud_agent_host.manager_api.snapshots import SnapshotRoutes
from cloud_agent_host.service.environment_tests import _remove_orphans
from cloud_agent_host.source_preparation import SANDBOX_GIT_ENV
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor
from cloud_agent_shared.contract.manager_snapshots import EnvironmentSnapshotCaptureRequest
from cloud_agent_shared.environment import (
    BoundEnvironment,
    EnvironmentVariable,
)
from cloud_agent_shared.environment_snapshots import (
    EnvironmentSnapshotRef,
    is_lockfile,
    owner_hash,
    snapshot_image_reference,
    snapshot_object_key,
)

OWNER = owner_hash("alice")
SNAPSHOT = "5" * 32
IMAGE = "ghcr.io/harvardmadsys/cloud-agent-sandbox@sha256:" + "a" * 64
FINGERPRINT = "f" * 64


def _ref(**overrides: Any) -> EnvironmentSnapshotRef:
    fields: dict[str, Any] = {
        "snapshot_id": SNAPSHOT,
        "owner": OWNER,
        "object_key": snapshot_object_key(OWNER, SNAPSHOT),
        "sha256": "e" * 64,
        "size_bytes": 10,
        "base_image": IMAGE,
        "source_sha": "c" * 40,
        "lockfiles": {"package-lock.json": "d" * 40},
        "built_at": "2026-10-15T00:00:00Z",
        **overrides,
    }
    return EnvironmentSnapshotRef.model_validate(fields)


# -- the shared contract ---------------------------------------------------------


def test_a_snapshot_reference_names_only_its_owners_key_and_a_pullable_image():
    assert _ref().object_key.startswith("cloud-agent/sandbox/env/v1/")
    with pytest.raises(ValueError, match="belong"):
        _ref(object_key=snapshot_object_key(owner_hash("bob"), SNAPSHOT))
    with pytest.raises(ValueError, match="pullable"):
        _ref(base_image="cloud-agent-sandbox@sha256:" + "a" * 64)
    with pytest.raises(ValueError, match="manifests"):
        _ref(lockfiles={"README.md": "d" * 40})
    assert snapshot_image_reference(OWNER, SNAPSHOT) == (
        f"freeinference-environment/{OWNER[:32]}:{SNAPSHOT}"
    )


@pytest.mark.parametrize(
    ("path", "manifest"),
    [
        ("web/pnpm-lock.yaml", True),
        ("requirements-dev.txt", True),
        ("package.json", False),
    ],
)
def test_lockfiles_are_recognised_by_name_in_any_directory(path, manifest):
    assert is_lockfile(path) is manifest


def test_the_setup_fingerprint_follows_only_what_installation_sees(monkeypatch):
    from cloud_agent.storage.repositories.environments.installations import (
        optional_setup_fingerprint,
        setup_fingerprint,
    )

    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "fingerprint-test-key")
    build = EnvironmentVariable(name="NPM_TOKEN", value="build-secret-1", phase="setup")
    runtime = EnvironmentVariable(name="API_KEY", value="runtime-secret-1", phase="runtime")
    first = setup_fingerprint("npm ci", [build, runtime])
    assert first == setup_fingerprint("npm ci", [runtime, build])
    assert first == setup_fingerprint(
        "npm ci", [build, runtime.model_copy(update={"value": "runtime-secret-2"})]
    )
    assert first != setup_fingerprint(
        "npm ci", [build.model_copy(update={"value": "build-secret-2"}), runtime]
    )
    assert first != setup_fingerprint("npm ci --force", [build, runtime])
    assert "build-secret-1" not in first
    monkeypatch.delenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY")
    monkeypatch.setattr(
        "cloud_agent.settings.setting_env", lambda name, default=None: default, raising=False
    )
    assert optional_setup_fingerprint("npm ci", [build]) is None


# -- creating a container from a snapshot ---------------------------------------


def test_a_snapshot_container_runs_its_image_and_is_never_taken_for_a_test():
    spec = replace(_spec(), sandbox_image_digest=IMAGE)
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    reference = snapshot_image_reference(OWNER, SNAPSHOT)

    command = manager.build_create_command(
        spec, image=reference, environment_snapshot=(OWNER, SNAPSHOT)
    )

    assert f"{CHAT_ENVIRONMENT_SNAPSHOT_LABEL}={OWNER}:{SNAPSHOT}" in command
    # The image inherits the test run's label; an empty one is never a test.
    assert f"{ENVIRONMENT_TEST_LABEL}=" in command
    with pytest.raises(SandboxError, match="does not match its environment snapshot"):
        manager.build_create_command(spec, image=IMAGE, environment_snapshot=(OWNER, SNAPSHOT))
    with pytest.raises(SandboxError, match="not both"):
        manager.build_create_command(
            spec, image=reference, checkpoint_id="c" * 32, environment_snapshot=(OWNER, SNAPSHOT)
        )
    labelled = {**spec.docker_labels(), CHAT_ENVIRONMENT_SNAPSHOT_LABEL: f"{OWNER}:{SNAPSHOT}"}
    manager.exact.verify_identity(_inspection(spec, image=reference, labels=labelled), spec)
    with pytest.raises(SandboxError, match="outside this chat/generation"):
        manager.exact.verify_identity(
            _inspection(spec, image=reference, labels=spec.docker_labels()), spec
        )
    with pytest.raises(SandboxError, match="outside this chat/generation"):
        other = snapshot_image_reference(OWNER, "6" * 32)
        manager.exact.verify_identity(_inspection(spec, image=other, labels=labelled), spec)


class _SnapshotManager(_Manager):
    def __init__(self) -> None:
        super().__init__()
        self.created: list[dict[str, Any]] = []

    def create(self, spec, *, image=None, environment_snapshot=None, facts=None, observer=None):
        self.created.append({"image": image, "environment_snapshot": environment_snapshot})
        return super().create(spec, facts=facts, observer=observer)


@pytest.mark.parametrize(
    ("hook", "failure", "image"),
    [
        (lambda snapshot: "loaded-image", None, "loaded-image"),
        (lambda snapshot: (_ for _ in ()).throw(CheckpointArchiveInvalid("bad")), "invalid", None),
        (lambda snapshot: (_ for _ in ()).throw(SandboxError("offline")), "unavailable", None),
        (None, "unavailable", None),
    ],
)
def test_a_new_group_falls_back_to_the_image_whatever_the_snapshot_does(hook, failure, image):
    manager = _SnapshotManager()
    supervisor = SharedChatSessionSupervisor(
        manager, archive_policy=archive_hooks(environment_snapshot=hook)
    )

    supervisor.register_manifest(_spec(), _members(), environment_snapshot=_ref())

    assert manager.created[-1]["image"] == image
    assert (manager.created[-1]["environment_snapshot"] is not None) == (failure is None)
    assert supervisor.state.groups[_spec().sandbox_id].environment_snapshot_failure == failure


# -- preparation in a container from a snapshot -----------------------------------


class _MarkedBackend(_Backend):
    def __init__(self, marker: dict[str, Any] | None):
        super().__init__()
        self.written: list[dict[str, Any]] = []
        raw = json.dumps(marker).encode() if marker is not None else None
        self.manager.markers.read_environment_setup_marker = lambda spec, **_: raw
        self.manager.markers.write_environment_setup_marker = lambda spec, payload, **_: (
            self.written.append(json.loads(payload))
        )


def _bound(**overrides: Any) -> BoundEnvironment:
    fields: dict[str, Any] = {
        "binding_id": "task-binding",
        "setup_script": "install",
        "update_script": "generate",
        "start_script": "start",
        "setup_fingerprint": FINGERPRINT,
        **overrides,
    }
    return BoundEnvironment(**fields)


def test_a_snapshot_installation_is_used_and_its_update_script_runs_once(tmp_path):
    backend = _MarkedBackend(
        {
            "v": 1,
            "setup_fingerprint": FINGERPRINT,
            "binding_id": "prebuild",
            "snapshot_id": SNAPSHOT,
        }
    )
    prepare = EnvironmentPreparation(tmp_path)

    result = prepare.prepare(backend, _bound())

    assert [call.argv[-1] for call in backend.calls] == ["generate", "start"]
    setup = next(step for step in result["steps"] if step["phase"] == "setup")
    assert setup["ran"] is False and setup["snapshot_id"] == SNAPSHOT
    # The layer now says this workspace's installation is complete.
    assert backend.written[-1]["binding_id"] == "task-binding"
    prepare.prepare(backend, _bound())
    assert len(backend.calls) == 2


def test_a_restored_workspace_neither_reinstalls_nor_updates(tmp_path):
    backend = _MarkedBackend(
        {"v": 1, "setup_fingerprint": FINGERPRINT, "binding_id": "task-binding"}
    )
    EnvironmentPreparation(tmp_path).prepare(backend, _bound())
    assert [call.argv[-1] for call in backend.calls] == ["start"]


@pytest.mark.parametrize(
    "marker",
    [
        None,
        {"v": 1, "setup_fingerprint": "0" * 64, "binding_id": "prebuild"},
    ],
)
def test_without_a_matching_marker_the_installation_runs_and_is_marked(tmp_path, marker):
    backend = _MarkedBackend(marker)
    EnvironmentPreparation(tmp_path).prepare(backend, _bound())
    assert [call.argv[-1] for call in backend.calls] == ["install", "start"]
    assert backend.written == [
        {"v": 1, "setup_fingerprint": FINGERPRINT, "binding_id": "task-binding"}
    ]


@pytest.mark.parametrize(
    ("fingerprint", "container"),
    [(FINGERPRINT, "restored-container"), ("", "exact-container")],
    ids=["saved-and-restored", "direct"],
)
def test_an_installation_outlives_the_hosts_receipt(tmp_path, fingerprint, container):
    """An update loses the receipts; a restored or moved sandbox is another container."""
    bound = _bound(setup_fingerprint=fingerprint)
    installed = _MarkedBackend(None)
    EnvironmentPreparation(tmp_path / "before").prepare(installed, bound)
    [marker] = installed.written
    kept = _MarkedBackend(marker)
    kept.manager.inspect = lambda _name: SimpleNamespace(
        container_id=container, running=True, started_at="boot-two"
    )

    result = EnvironmentPreparation(tmp_path / "after").prepare(kept, bound)

    assert [call.argv[-1] for call in kept.calls] == ["start"]
    setup = next(step for step in result["steps"] if step["phase"] == "setup")
    assert (setup["state"], setup["ran"]) == ("succeeded", False)


@pytest.mark.parametrize("fingerprint", [FINGERPRINT, ""])
def test_a_binding_without_a_fingerprint_trusts_only_its_own_marker(tmp_path, fingerprint):
    """Nothing says that another workspace ran the same script."""
    backend = _MarkedBackend(
        {
            "v": 1,
            "setup_fingerprint": fingerprint,
            "binding_id": "prebuild",
            "snapshot_id": SNAPSHOT,
        }
    )
    EnvironmentPreparation(tmp_path).prepare(backend, _bound(setup_fingerprint=""))
    assert [call.argv[-1] for call in backend.calls] == ["install", "start"]
    assert backend.written == [{"v": 1, "setup_fingerprint": "", "binding_id": "task-binding"}]


def test_a_marker_that_cannot_be_used_costs_no_turn(tmp_path, caplog):
    """The script succeeded: a failed turn would run it again in the next one."""

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise SandboxError("marker directory cannot be trusted")

    backend = _MarkedBackend(None)
    backend.manager.markers.read_environment_setup_marker = refuse
    backend.manager.markers.write_environment_setup_marker = refuse
    prepare = EnvironmentPreparation(tmp_path)

    prepare.prepare(backend, _bound())
    prepare.prepare(backend, _bound())

    assert [call.argv[-1] for call in backend.calls] == ["install", "start"]
    assert "environment_setup_marker_not_written" in caplog.text


# -- the runner's choice for a new workspace --------------------------------------


def _source(lockfiles):
    return SimpleNamespace(lockfiles=lambda **_kwargs: lockfiles)


def _job(snapshot=None):
    return SimpleNamespace(environment=_bound(), environment_snapshot=snapshot)


@pytest.mark.parametrize(
    ("snapshot", "image", "lockfiles", "new_group", "expected"),
    [
        (_ref(), IMAGE, {"package-lock.json": "d" * 40}, True, ("use", None)),
        (None, IMAGE, {"package-lock.json": "d" * 40}, True, (None, "absent")),
        (_ref(), "other", {"package-lock.json": "d" * 40}, True, (None, "image_changed")),
        (_ref(), IMAGE, {"package-lock.json": "0" * 40}, True, (None, "lockfiles_changed")),
        (_ref(), IMAGE, None, True, (None, None)),
        (_ref(), IMAGE, {"package-lock.json": "d" * 40}, False, (None, None)),
    ],
)
def test_a_new_workspace_starts_from_a_snapshot_only_when_everything_matches(
    snapshot, image, lockfiles, new_group, expected
):
    from cloud_agent_host.source_preparation import _choose_environment_snapshot

    chosen, outcome = _choose_environment_snapshot(
        _job(snapshot),
        replace(_spec(), sandbox_image_digest=image),
        _source(lockfiles),
        new_group=new_group,
        stopped=lambda: False,
    )
    assert (("use" if chosen is snapshot and chosen else None), outcome) == expected


def test_lockfiles_are_fingerprinted_by_git_object(tmp_path):
    from cloud_agent_host.source_preparation import tracked_lockfiles

    git = ["git", "-C", str(tmp_path), "-c", "user.email=a@b", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], check=True)
    (tmp_path / "web").mkdir()
    (tmp_path / "web" / "package-lock.json").write_text("{}\n")
    (tmp_path / "uv.lock").write_text("version = 1\n")
    (tmp_path / "app.py").write_text("print()\n")
    (tmp_path / "requirements.txt").write_text("")
    subprocess.run([*git, "add", "web/package-lock.json", "uv.lock", "app.py"], check=True)
    blob = subprocess.run(
        [*git, "hash-object", "uv.lock"], capture_output=True, text=True, check=True
    ).stdout.strip()

    found = tracked_lockfiles(str(tmp_path))

    # Untracked manifests do not count: the checkout is what the task uses.
    assert set(found or {}) == {"web/package-lock.json", "uv.lock"}
    assert found["uv.lock"] == blob


@pytest.mark.skipif(sys.platform != "linux", reason="other filesystems refuse non-UTF-8 names")
def test_lockfiles_are_found_beside_names_that_are_not_utf8(tmp_path):
    from cloud_agent_host.source_preparation import tracked_lockfiles

    git = ["git", "-C", str(tmp_path), "-c", "user.email=a@b", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], check=True)
    (tmp_path / "uv.lock").write_text("version = 1\n")
    # Git keeps a name as the bytes it was committed with, here Latin-1.
    root = os.fsencode(tmp_path)
    with open(os.path.join(root, b"r\xe9sum\xe9.txt"), "wb") as handle:
        handle.write(b"cv\n")
    subprocess.run([*git, "add", "-A"], check=True)
    blob = subprocess.run(
        [*git, "hash-object", "uv.lock"], capture_output=True, text=True, check=True
    ).stdout.strip()

    assert tracked_lockfiles(str(tmp_path)) == {"uv.lock": blob}

    # A manifest in a directory so named cannot be recorded: never matched.
    os.mkdir(os.path.join(root, b"caf\xe9"))
    with open(os.path.join(root, b"caf\xe9", b"package-lock.json"), "wb") as handle:
        handle.write(b"{}\n")
    subprocess.run([*git, "add", "-A"], check=True)

    assert tracked_lockfiles(str(tmp_path)) is None


# -- saving a snapshot from an environment run ------------------------------------


def test_a_snapshot_is_marked_emptied_of_the_repository_stopped_then_uploaded(monkeypatch):
    from cloud_agent_host.service import environment_tests

    events: list[Any] = []
    manager = SimpleNamespace(
        backend=SimpleNamespace(uid=1000, gid=1000),
        markers=SimpleNamespace(
            write_environment_setup_marker=lambda spec, payload, **kw: events.append(
                ("marker", json.loads(payload), kw["expected_container_id"])
            )
        ),
        exec_capture=lambda spec, argv, **kw: (
            events.append(("exec", argv[-1], kw["user_uid"], kw["user_gid"], kw["env"]))
            or subprocess.CompletedProcess(argv, 0, b"", b"")
        ),
        stop=lambda spec, **kw: events.append(("stop", kw["expected_container_id"])),
    )
    captured: dict[str, Any] = {}

    class _Supervisor:
        def capture_environment_snapshot(self, **kwargs):
            events.append(("capture",))
            captured.update(kwargs)
            return {"snapshot_id": SNAPSHOT, "object_key": "key", "base_image": IMAGE}

    monkeypatch.setattr(
        "cloud_agent_host.service.environment_tests.sandbox_manager_from_env",
        lambda **_: _Supervisor(),
    )
    receipt = environment_tests._save_snapshot(
        manager,
        _spec(),
        _bound(),
        {"id": "run-1", "lease_generation": 3},
        {"snapshot_id": SNAPSHOT, "owner": OWNER},
        container_id="container-1",
        source_sha="c" * 40,
        lockfiles={"uv.lock": "d" * 40},
    )

    assert [event[0] for event in events] == ["marker", "exec", "stop", "capture"]
    assert events[0][1]["snapshot_id"] == SNAPSHOT and events[0][2] == "container-1"
    assert "git ls-files" in events[1][1] and "rm -rf .git" in events[1][1]
    # As the installer the setup script ran as, in the sandbox group: never as
    # the sandbox user, and under the overrides of the repository's own config.
    assert events[1][2:4] == (30000, 1000)
    assert events[1][4] == SANDBOX_GIT_ENV
    assert captured["run_id"] == "run-1" and captured["owner"] == OWNER
    assert receipt["lockfiles"] == {"uv.lock": "d" * 40} and receipt["source_sha"] == "c" * 40
    with pytest.raises(RuntimeError, match="manifests"):
        environment_tests._save_snapshot(
            manager,
            _spec(),
            _bound(),
            {"id": "run-1", "lease_generation": 3},
            {"snapshot_id": SNAPSHOT, "owner": OWNER},
            container_id="container-1",
            source_sha="c" * 40,
            lockfiles=None,
        )


def _git_here(workspace, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(workspace), "-c", "user.email=a@b", "-c", "user.name=t", *args],
        check=True,
        capture_output=True,
        env={
            "PATH": os.environ["PATH"],
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
        },
    )


def _set_up_checkout(workspace) -> None:
    """A checkout as its setup script left it: tracked files, and what it installed."""
    workspace.mkdir()
    _git_here(workspace, "init", "-q")
    for name in ("app.py", "dotfiles/.bashrc", "src/lib/util.py"):
        (workspace / name).parent.mkdir(parents=True, exist_ok=True)
        (workspace / name).write_text(f"{name}\n")
    _git_here(workspace, "add", "-A")
    _git_here(workspace, "commit", "-q", "-m", "base")
    (workspace / "node_modules" / "pkg").mkdir(parents=True)
    (workspace / "node_modules" / "pkg" / "index.js").write_text("installed\n")


def _files(root) -> list[str]:
    return sorted(
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file() or path.is_symlink()
    )


class _SnapshotContainer:
    """An environment run's container for ``_save_snapshot``, over a directory here."""

    def __init__(self, workspace, *, as_user: bool = False) -> None:
        self.workspace = workspace
        self.as_user = as_user
        self.backend = SimpleNamespace(uid=SANDBOX_UID, gid=SANDBOX_GID)
        self.markers = self

    def write_environment_setup_marker(self, spec, payload, **kw):
        pass

    def exec_capture(self, spec, argv, *, env, workdir, user_uid, user_gid, **kw):
        assert workdir == "/workspace"
        user = ["setpriv", f"--reuid={user_uid}", f"--regid={user_gid}", "--clear-groups", "--"]
        return subprocess.run(
            [*(user if self.as_user else []), *argv],
            cwd=self.workspace,
            env={
                "PATH": os.environ["PATH"],
                "HOME": "/",
                "GIT_CONFIG_GLOBAL": "/dev/null",
                "GIT_CONFIG_NOSYSTEM": "1",
                **env,
            },
            capture_output=True,
            check=False,
        )

    def stop(self, spec, **kw):
        pass


def _save_snapshot_of(container: _SnapshotContainer, monkeypatch) -> dict[str, Any]:
    from cloud_agent_host.service import environment_tests

    monkeypatch.setattr(
        "cloud_agent_host.service.environment_tests.sandbox_manager_from_env",
        lambda **_: SimpleNamespace(
            capture_environment_snapshot=lambda **kw: {"snapshot_id": kw["snapshot_id"]}
        ),
    )
    return environment_tests._save_snapshot(
        container,
        _spec(),
        _bound(),
        {"id": "run-1", "lease_generation": 3},
        {"snapshot_id": SNAPSHOT, "owner": OWNER},
        container_id="container-1",
        source_sha="c" * 40,
        lockfiles={},
    )


def test_removing_the_repository_runs_nothing_its_setup_configured(monkeypatch, tmp_path):
    """The setup script can write ``.git``; the removal reads it, and runs none of it."""
    workspace = tmp_path / "workspace"
    _set_up_checkout(workspace)
    marker = tmp_path / "fsmonitor-ran"
    _git_here(workspace, "config", "core.fsmonitor", f"touch {marker}; false")

    _save_snapshot_of(_SnapshotContainer(workspace), monkeypatch)

    assert not marker.exists(), "the setup script's fsmonitor ran"
    # What setup installed stays; the repository's files and history go.
    assert _files(workspace) == ["node_modules/pkg/index.js"]
    assert not (workspace / ".git").exists()


def test_an_uninitialised_submodule_goes_with_the_repository_and_an_initialised_one_refuses(
    monkeypatch, tmp_path
):
    workspace = tmp_path / "workspace"
    _set_up_checkout(workspace)
    commit = "c" * 40
    _git_here(workspace, "update-index", "--add", "--cacheinfo", f"160000,{commit},vendor/lib")
    _git_here(workspace, "commit", "-q", "-m", "submodule")
    submodule = workspace / "vendor" / "lib"
    submodule.mkdir(parents=True)
    initialised = tmp_path / "initialised"
    shutil.copytree(workspace, initialised)
    (initialised / "vendor" / "lib" / "built.o").write_text("built by setup\n")

    _save_snapshot_of(_SnapshotContainer(workspace), monkeypatch)

    assert not submodule.exists()
    assert _files(workspace) == ["node_modules/pkg/index.js"]
    with pytest.raises(RuntimeError, match="submodule the install script initialised"):
        _save_snapshot_of(_SnapshotContainer(initialised), monkeypatch)
    assert (initialised / "vendor" / "lib" / "built.o").exists()


@pytest.fixture
def imported_checkout():
    """A set-up checkout owned as in the container, and the sandbox user's home beside it."""
    if os.geteuid() != 0 or shutil.which("setpriv") is None:
        pytest.skip("switching to the sandbox user and the installer needs root and setpriv")
    base = Path(tempfile.mkdtemp(prefix="snapshot-removal-"))
    try:
        base.chmod(0o755)
        workspace = base / "workspace"
        _set_up_checkout(workspace)
        for path in (workspace, *workspace.rglob("*")):
            os.chown(path, SANDBOX_UID, SANDBOX_GID)
            path.chmod(path.stat().st_mode | (0o2070 if path.is_dir() else 0o060))
        home = base / "agent"
        home.mkdir(mode=0o755)
        (home / ".bashrc").write_text("# the sandbox user's\n")
        for path in (home, home / ".bashrc"):
            os.chown(path, SANDBOX_UID, SANDBOX_GID)
        yield workspace, home
    finally:
        shutil.rmtree(base)


def test_the_installer_removes_an_imported_repository(monkeypatch, imported_checkout):
    workspace, _home = imported_checkout

    _save_snapshot_of(_SnapshotContainer(workspace, as_user=True), monkeypatch)

    assert _files(workspace) == ["node_modules/pkg/index.js"]
    assert not (workspace / ".git").exists()


def test_a_tracked_directory_swapped_for_a_link_reaches_nothing_beyond_the_installer(
    monkeypatch, imported_checkout
):
    """``rm`` follows a link among a tracked path's directories."""
    workspace, home = imported_checkout
    shutil.rmtree(workspace / "dotfiles")
    (workspace / "dotfiles").symlink_to("../agent")

    with pytest.raises(RuntimeError, match="could not be removed"):
        _save_snapshot_of(_SnapshotContainer(workspace, as_user=True), monkeypatch)

    assert (home / ".bashrc").read_text() == "# the sandbox user's\n"


# -- which environment runs save a snapshot ---------------------------------------


def _execute(
    monkeypatch,
    tmp_path,
    *,
    lost: str | None = None,
    settings: dict[str, float] | None = None,
    created: list[ChatSandboxSpec] | None = None,
    limits: list[int] | None = None,
    **run_fields: Any,
) -> tuple[list[str], dict[str, Any]]:
    """Run one environment run against stand-ins; return its steps and final report.

    The first report that carries a truthy ``lost`` gets a 503. ``created`` takes the container,
    and ``limits`` the size its repository may have.
    """
    from cloud_agent_host.service import environment_tests

    events: list[str] = []

    class _RunManager:
        def __init__(self, backend):
            self.backend, self.files = backend, self

        def create(self, spec):
            events.append("create")
            if created is not None:
                created.append(spec)

        def start(self, spec):
            return SimpleNamespace(container_id="container-1")

        def prepare_shared_workspace(self, spec):
            pass

        def inspect(self, name):
            return SimpleNamespace(container_id="container-1") if "create" in events else None

        def remove_environment_test(self, spec, *, container_id):
            events.append("remove")

    class _Source:
        def __init__(self, request, *, max_bytes, **kwargs):
            if limits is not None:
                limits.append(max_bytes)

        def import_into(self, files, spec):
            return "c" * 40

        def lockfiles(self):
            return {"uv.lock": "d" * 40}

        def discard(self):
            pass

    class _Preparation(EnvironmentPreparation):
        def __init__(self):
            super().__init__(tmp_path)

        def prepare(self, backend, environment, **kwargs):
            events.append("install, start" if environment.start_script else "install")

    def save(*args, **kwargs):
        events.append("save")
        return {"snapshot_id": SNAPSHOT}

    reports: list[dict[str, Any]] = []

    def post(path, json):
        if lost and json.get(lost) and lost not in events:
            events.append(lost)
            return httpx.Response(503, request=httpx.Request("POST", f"http://t{path}"))
        reports.append(json)
        return httpx.Response(200, request=httpx.Request("POST", f"http://t{path}"))

    monkeypatch.setattr(environment_tests, "ChatSandboxManager", _RunManager)
    monkeypatch.setattr(environment_tests, "RetainedChatBackend", lambda manager, spec: None)
    monkeypatch.setattr(environment_tests, "EnvironmentPreparation", _Preparation)
    monkeypatch.setattr(environment_tests, "_save_snapshot", save)
    monkeypatch.setattr(environment_tests, "GitSourcePrefetch", _Source)
    environment_tests.execute_test(
        client=SimpleNamespace(post=post),
        run={
            "id": "run-1",
            "lease_generation": 1,
            "repo": "org/repo",
            "base_sha": "c" * 40,
            "environment": _bound().model_dump(mode="json"),
            **run_fields,
        },
        backend=SimpleNamespace(
            uid=1000, gid=1000, version_stamp=lambda **_: {"sandbox_image_digest": IMAGE}
        ),
        stop=threading.Event(),
        settings=settings or {},
    )
    if run_fields.get("purpose") == "prebuild" and "save" in events:
        assert sum("snapshot" in report for report in reports) == 1
    return events, reports[-1]


@pytest.mark.parametrize(
    ("purpose", "steps"),
    [
        # A test's start script ran with runtime values: its container is never saved,
        # even when a control plane names a snapshot for it.
        ("test", ["create", "install, start", "remove"]),
        ("prebuild", ["create", "install", "save", "remove"]),
    ],
)
def test_only_a_prebuild_saves_its_container(monkeypatch, tmp_path, purpose, steps):
    events, final = _execute(
        monkeypatch, tmp_path, purpose=purpose, snapshot={"snapshot_id": SNAPSHOT, "owner": OWNER}
    )
    assert events == steps
    assert final["state"] == "succeeded" and final["cleanup_complete"] is True


@pytest.mark.parametrize("lost", ["snapshot", "cleanup_complete"])
def test_a_receipt_and_an_outcome_that_got_no_answer_are_sent_again(monkeypatch, tmp_path, lost):
    monkeypatch.setattr("cloud_agent_host.service.environment_tests._RETRY_S", 0.01)
    events, final = _execute(
        monkeypatch,
        tmp_path,
        lost=lost,
        purpose="prebuild",
        snapshot={"snapshot_id": SNAPSHOT, "owner": OWNER},
    )
    assert lost in events
    assert final["state"] == "succeeded" and final["cleanup_complete"] is True


def test_a_prebuild_whose_snapshot_is_gone_installs_nothing(monkeypatch, tmp_path):
    events, final = _execute(monkeypatch, tmp_path, purpose="prebuild", snapshot=None)
    assert events == []
    assert final["state"] == "failed" and "no installation snapshot" in final["detail"]


# -- the size of a run's container ------------------------------------------------

_SIZE = {"sandbox_memory_mib": 2048, "sandbox_cpu_millicores": 1500, "sandbox_disk_mib": 20480}
_SIZED = replace(
    environment_run_spec("run-1", 1, IMAGE),
    memory_limit="2048m",
    cpu_limit="1.5",
    disk_limit_mib=20480,
)


@pytest.mark.parametrize("purpose", ["test", "prebuild"])
def test_a_run_gets_a_container_of_the_size_set_for_sandboxes(monkeypatch, tmp_path, purpose):
    created: list[ChatSandboxSpec] = []
    _execute(
        monkeypatch,
        tmp_path,
        settings=_SIZE,
        created=created,
        purpose=purpose,
        snapshot={"snapshot_id": SNAPSHOT, "owner": OWNER},
    )
    assert created == [_SIZED]


@pytest.mark.parametrize("purpose", ["test", "prebuild"])
def test_a_run_imports_as_large_a_repository_as_a_chat_may(monkeypatch, tmp_path, purpose):
    """The administrator's limit, not the server's own."""
    monkeypatch.setenv("AGENT_SOURCE_IMPORT_MAX_MIB", "1024")
    limits: list[int] = []
    _execute(
        monkeypatch,
        tmp_path,
        settings={"source_import_max_mib": 4096},
        limits=limits,
        purpose=purpose,
        snapshot={"snapshot_id": SNAPSHOT, "owner": OWNER},
    )
    assert limits == [4096 * 1024 * 1024]


def test_a_run_left_behind_is_removed_after_the_size_changed(monkeypatch):
    manager, docker, _guard = _world(monkeypatch)
    container = docker.add_sandbox(_SIZED, running=False)
    removed: list[str] = []
    acknowledged: list[bool] = []

    def run(argv, **kwargs):
        if argv[1] != "rm":
            return docker(argv, **kwargs)
        removed.append(argv[2])
        return subprocess.CompletedProcess(argv, 0, "", "")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            left = {"id": "run-1", "lease_generation": 1, "image_digest": IMAGE, "state": "failed"}
            return httpx.Response(200, json={"runs": [left]})
        acknowledged.append(json.loads(request.content)["cleanup_complete"])
        return httpx.Response(200)

    monkeypatch.setattr(manager.exact, "run", run)
    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://t") as client:
        _remove_orphans(client, manager)
    assert removed == [container["Id"]]
    assert acknowledged == [True]


def test_a_snapshot_is_saved_after_the_size_changed():
    inspection = _inspection(_SIZED, image=IMAGE, labels=_SIZED.docker_labels())
    captured: list[ChatSandboxSpec] = []

    def capture(spec, *_args, **_kwargs):
        captured.append(spec)
        return {}

    async def run(function, *args):
        return function(*args)

    async def run_on(_pool, function, *args, **kwargs):
        return function(*args, **kwargs)

    routes = SnapshotRoutes(
        SimpleNamespace(  # type: ignore[arg-type]
            archive_controller=SimpleNamespace(capture_environment_snapshot=capture),
            retained_manager=SimpleNamespace(inspect=lambda _name: inspection),
            archive_pool=None,
            container_pool=None,
            endpoint_calls=SimpleNamespace(run=run, run_on=run_on),
        )
    )
    request = EnvironmentSnapshotCaptureRequest(
        run_id="run-1",
        lease_generation=1,
        container_id=inspection.container_id,
        sandbox_image_digest=IMAGE,
        owner=OWNER,
        snapshot_id=SNAPSHOT,
    )
    asyncio.run(routes.capture_installation_snapshot(request))
    assert captured == [_SIZED]


@pytest.mark.parametrize("disk_limit_mib", [0, 1024])
def test_a_container_from_a_snapshot_has_its_own_disk_limit(disk_limit_mib):
    spec = replace(_spec(), sandbox_image_digest=IMAGE, disk_limit_mib=disk_limit_mib)
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    image = snapshot_image_reference(OWNER, SNAPSHOT)
    command = manager.build_create_command(
        spec, image=image, environment_snapshot=(OWNER, SNAPSHOT)
    )
    given = [value for option, value in pairwise(command) if option == "--label"]
    # Docker adds the image's labels, which are those of the run that built it.
    labels = {**_SIZED.docker_labels(), **dict(label.split("=", 1) for label in given)}

    manager.exact.verify_identity(_inspection(spec, image=image, labels=labels), spec)
    assert ChatSandboxSpec.from_labels(labels).disk_limit_mib == disk_limit_mib


def test_a_finished_run_forgets_its_containers_preparation(monkeypatch, tmp_path):
    backend = _Backend()
    backend.manager.inspect = lambda _: SimpleNamespace(
        container_id="container-1", running=True, started_at="1"
    )
    EnvironmentPreparation(tmp_path).prepare(backend, BoundEnvironment(binding_id="b"))
    assert list(tmp_path.iterdir())

    _, final = _execute(monkeypatch, tmp_path, purpose="test")

    assert final["state"] == "succeeded" and final["cleanup_complete"] is True
    assert list(tmp_path.iterdir()) == []


# -- dropping retired snapshots ---------------------------------------------------


class _RetiringSupervisor:
    def __init__(self, held: list[str] | None) -> None:
        self.held = held
        self.deletes: list[list[dict[str, Any]]] = []

    def delete_environment_snapshots(self, items):
        self.deletes.append([dict(item) for item in items])
        return [item["snapshot_id"] for item in items if item["object_key"]]

    def environment_snapshot_images(self):
        from cloud_agent_host.sandbox_manager_client import SandboxManagerError

        if self.held is None:
            raise SandboxManagerError(404, "sandbox manager refused")
        return self.held


def _retire(monkeypatch, supervisor, confirmed: int = 204) -> list[list[str]]:
    from cloud_agent_host.service import environment_tests

    monkeypatch.setattr(
        "cloud_agent_host.service.environment_tests.sandbox_manager_from_env",
        lambda **_: supervisor,
    )
    asked: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/deletions"):
            deletion = {
                "snapshot_id": SNAPSHOT,
                "owner": OWNER,
                "object_key": "k",
                "version_id": "v",
            }
            return httpx.Response(200, json={"snapshots": [deletion]})
        if request.url.path.endswith("/retired"):
            ids = json.loads(request.content)["snapshot_ids"]
            asked.append(ids)
            return httpx.Response(
                200, json={"snapshots": [{"snapshot_id": ids[0], "owner": OWNER}]}
            )
        return httpx.Response(confirmed)

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://t") as client:
        environment_tests._delete_retired_snapshots(client)
    return asked


def test_a_host_drops_every_retired_image_it_holds(monkeypatch):
    held = [f"{index:032x}" for index in range(150)]
    supervisor = _RetiringSupervisor(held)
    asked = _retire(monkeypatch, supervisor)
    # Stored objects first, then the host's own images, a batch at a time.
    assert supervisor.deletes[0][0]["object_key"] == "k"
    assert [len(batch) for batch in asked] == [100, 50]
    assert [batch[0]["snapshot_id"] for batch in supervisor.deletes[1:]] == [held[0], held[100]]
    assert all(item["object_key"] is None for batch in supervisor.deletes[1:] for item in batch)


def test_a_deletion_handed_on_is_logged_and_the_pass_goes_on(monkeypatch, caplog):
    """A 409 means the lease ended and another host holds it; nothing to retry here."""
    supervisor = _RetiringSupervisor([SNAPSHOT])
    with caplog.at_level("INFO", logger="cloud_agent_host.service.environment_tests"):
        asked = _retire(monkeypatch, supervisor, confirmed=409)
    assert asked == [[SNAPSHOT]]
    (record,) = [r for r in caplog.records if r.msg == "environment_snapshot_deletion_not_held"]
    assert record.snapshot_id == SNAPSHOT


def test_a_sandbox_manager_that_cannot_list_images_still_deletes_stored_objects(monkeypatch):
    supervisor = _RetiringSupervisor(None)
    _retire(monkeypatch, supervisor)
    assert len(supervisor.deletes) == 1 and supervisor.deletes[0][0]["object_key"] == "k"


def test_a_host_without_a_sandbox_manager_has_no_snapshots_to_drop(monkeypatch):
    from cloud_agent_host.service import environment_tests

    def missing(**_):
        raise SandboxError("restartable chat execution needs AGENT_SANDBOX_MANAGER_URL")

    monkeypatch.setattr(
        "cloud_agent_host.service.environment_tests.sandbox_manager_from_env", missing
    )
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"snapshots": []})

    with httpx.Client(transport=httpx.MockTransport(handler), base_url="http://t") as client:
        environment_tests._delete_retired_snapshots(client)
    assert requests == []


def test_snapshot_images_are_named_by_their_ids(tmp_path):
    from cloud_agent_host.archive.sandbox_checkpoints import (
        SandboxCheckpointCapture,
        SandboxCheckpointStore,
    )

    seen: list[list[str]] = []

    def run(argv, **kwargs):
        seen.append(argv)
        return subprocess.CompletedProcess(argv, 0, f"{SNAPSHOT}\nlatest\n{SNAPSHOT}\n", "")

    capture = SandboxCheckpointCapture(
        docker_binary="docker",
        spool_dir=tmp_path / "spool",
        store=SandboxCheckpointStore(tmp_path / "checkpoints"),
        run=run,
    )
    assert capture.environment_images() == [SNAPSHOT]
    assert "reference=freeinference-environment/*:*" in seen[0]
