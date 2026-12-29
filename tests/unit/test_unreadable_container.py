"""One container Docker cannot inspect costs its server nothing but itself.

``docker container inspect`` fails for a container whose layer was damaged, while ``ls`` still
names it. Every reader of the host's listing has to keep serving the other chats, and none of them
may take the damaged container for gone: its chat would lose its residency, its network or its
files.
"""

from __future__ import annotations

import contextlib
import logging
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.archive_policy import hooked_supervisor
from tests.support.docker_listing import damaged, failing_inspects
from tests.support.process_backend import ProcessBackend
from tests.unit.test_chat_group_network import _NAMESPACE, _group_bridge, _spec, _world

from cloud_agent_host.archive.sandbox_deletion_backup import (
    ArchiveIdentity,
    SandboxDeletionBackupService,
)
from cloud_agent_host.container import chat_sandbox_listing as listing
from cloud_agent_host.container.chat_sandbox import CHAT_NAMESPACE_LABEL, RetainedChatLost
from cloud_agent_host.container.chat_sandbox_inspect import says_missing
from cloud_agent_host.container.chat_sandbox_models import ENVIRONMENT_TEST_LABEL
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.sandbox_manager_client import HostObservation
from cloud_agent_host.service import host_service
from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

#: The damaged container, and the two that are fine.
DAMAGED, *HEALTHY = SPECS = [_spec(thread=f"athr_{i}", sandbox=f"asbx_{i}") for i in range(3)]


class _Host:
    """A server with three retained containers on their bridges, the first of which may break."""

    def __init__(self, monkeypatch, *, running: bool = True) -> None:
        self.manager, self.docker, _guard = _world(monkeypatch)
        self.errors: dict[str, str] = {}
        self.now = 1000.0
        self.manager._lister._clock = lambda: self.now
        monkeypatch.setattr(self.manager.exact, "run", failing_inspects(self.docker, self.errors))
        # No container here has a final archive's marker: none was stopped by the control plane.
        for reader in (
            "read_running_final_archive_marker",
            "read_stopped_final_archive_marker_optional",
        ):
            monkeypatch.setattr(self.manager.markers, reader, lambda *_args, **_kwargs: None)
        self.bridges = []
        for index, spec in enumerate(SPECS):
            self.docker.add_container(
                f"container-{index}",
                name=spec.container_name,
                labels={**spec.docker_labels(), CHAT_NAMESPACE_LABEL: _NAMESPACE},
                image=spec.sandbox_image_digest or "img",
                running=running,
            )
            name, network = _group_bridge(
                self.manager, self.docker, spec, age_s=3600, subnet=f"10.240.{index}.0/29"
            )
            self.docker.connect(network["Id"], f"container-{index}", [])
            if not running:
                # Docker's network inspection leaves out a stopped container's endpoint.
                network["endpoints"].clear()
            self.bridges.append(name)

    def supervisor(self, *, clock=None) -> SharedChatSessionSupervisor:
        return hooked_supervisor(
            self.manager, **({"clock": clock} if clock else {}), idle_timeout_s=60
        )

    def adopted(self, **kwargs) -> SharedChatSessionSupervisor:
        """A supervisor that has all three as groups, each with one live member."""
        supervisor = self.supervisor(**kwargs)
        for index, spec in enumerate(SPECS):
            supervisor.register_manifest(
                spec,
                [
                    SharedMemberManifest(
                        thread_id=spec.thread_id,
                        native_session_id=f"native-{index}",
                        context_status="live",
                        activation_generation=2,
                        residency_generation=4,
                        resident_slot_id=0,
                    )
                ],
                expected_container_id=f"container-{index}",
            )
            member = supervisor.state.groups[spec.sandbox_id].members[spec.thread_id]
            member.transport = SimpleNamespace(alive=True, close=lambda: None)
            member.resident_state = "live"
        return supervisor

    def damage(self, reason: str | None = None) -> None:
        for ref in ("container-0", DAMAGED.container_name):
            self.errors[ref] = reason or damaged("container-0")

    def repair(self) -> None:
        self.errors.clear()
        self.now += listing.LAST_RETRY_S


def _app(supervisor):
    return create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="secret",
        shared_session_supervisor=supervisor,
    )


async def _inventory(supervisor) -> dict:
    async with AsyncClient(
        transport=ASGITransport(app=_app(supervisor)), base_url="http://sandbox-manager"
    ) as client:
        response = await client.get("/sandboxes", headers={"X-Agent-Workspace-Token": "secret"})
    assert response.status_code == 200, response.text
    return response.json()


def _beat(inventory: dict) -> dict[str, dict]:
    """The rows a heartbeat makes of a listing, by sandbox."""
    client = SimpleNamespace(
        observe=lambda: HostObservation(inventory["sandboxes"], {}),
        confirm_incidents=lambda _: None,
    )
    rows = host_service._retained_sandbox_heartbeat_rows(
        SimpleNamespace(client=lambda: contextlib.nullcontext(client))
    )
    assert rows is not None
    return {row["sandbox_id"]: row for row in rows}


# ── heartbeat and residency renewal ───────────────────────────────────


@pytest.mark.asyncio
async def test_a_heartbeat_reports_the_running_chat_whose_container_became_unreadable(monkeypatch):
    """The control plane renews the residency of each live member of a running row, and no other."""
    host = _Host(monkeypatch)
    supervisor = host.adopted()
    before = _beat(await _inventory(supervisor))
    host.damage()

    answer = await _inventory(supervisor)

    beat = _beat(answer)
    assert set(beat) == {spec.sandbox_id for spec in SPECS}
    for spec in SPECS:
        row = beat[spec.sandbox_id]
        assert row["running"] is True
        assert row["container_id"] == before[spec.sandbox_id]["container_id"]
        [member] = row["members"]
        assert (member["residency_generation"], member["resident_state"]) == (4, "live")
    [unreadable] = answer["unreadable"]
    assert unreadable["container_id"] == "container-0"
    assert unreadable["sandbox_id"] == DAMAGED.sandbox_id


@pytest.mark.asyncio
async def test_an_unreadable_container_nobody_knows_is_named_and_not_reported_as_a_chat(
    monkeypatch,
):
    """After a restart the manager has no last observation of it to report."""
    host = _Host(monkeypatch, running=False)
    host.damage()

    answer = await _inventory(host.supervisor())

    assert set(_beat(answer)) == {spec.sandbox_id for spec in HEALTHY}
    assert [item["sandbox_id"] for item in answer["unreadable"]] == [DAMAGED.sandbox_id]
    assert "unexpectedly nil" in answer["unreadable"][0]["reason"]


# ── idle stop ─────────────────────────────────────────────────────────


def test_the_idle_sweep_stops_the_others_and_leaves_the_unreadable_group_as_it_was(monkeypatch):
    host = _Host(monkeypatch)
    clock = {"now": 0.0}
    supervisor = host.adopted(clock=lambda: clock["now"])
    host.damage()
    supervisor.list()
    for group in supervisor.state.groups.values():
        supervisor.state.arm_idle_if_quiescent(group)
    clock["now"] = 61.0

    stopped = supervisor.sweep()

    assert {item.sandbox_id for item in stopped} == {spec.sandbox_id for spec in HEALTHY}
    group = supervisor.state.groups[DAMAGED.sandbox_id]
    assert group.inspection.running and not group.life.container_lost
    assert group.members[DAMAGED.thread_id].context_status == "live"
    assert host.docker.containers["container-0"]["running"]


def test_a_final_archive_that_waits_for_disk_space_keeps_waiting_while_unreadable(monkeypatch):
    """The archive drops what it keeps for a container that a listing no longer holds."""
    host = _Host(monkeypatch, running=False)
    supervisor = host.supervisor()
    host.damage()
    listed = []

    def recording(_policy, container_ids):
        listed.append(set(container_ids))
        return frozenset()

    policy = type(supervisor._reconciler._archive)
    monkeypatch.setattr(policy, "finals_waiting_for_space", recording)
    supervisor.list()

    assert listed == [{"container-0", "container-1", "container-2"}]


# ── orphan network pruning ────────────────────────────────────────────


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("running", [True, False])
def test_the_prune_keeps_the_bridge_of_an_unreadable_container(monkeypatch, known, running):
    host = _Host(monkeypatch, running=running)
    supervisor = host.adopted() if known else host.supervisor()
    orphan, _network = _group_bridge(
        host.manager,
        host.docker,
        _spec(thread="athr_gone", sandbox="asbx_gone"),
        age_s=3600,
        subnet="10.240.40.0/29",
    )
    host.manager._network_lifecycle._attach_relays(orphan)
    host.damage()

    supervisor.list()

    assert host.docker.network(host.bridges[0]) is not None
    assert host.docker.network(orphan) is None, "a real orphan still goes"


# ── supervisor start ──────────────────────────────────────────────────


def test_the_supervisor_starts_and_adopts_the_container_once_docker_reads_it(monkeypatch, caplog):
    host = _Host(monkeypatch, running=False)
    host.damage()
    supervisor = host.supervisor()
    try:
        with caplog.at_level(logging.ERROR):
            supervisor.start()
        assert set(supervisor.state.groups) == {spec.sandbox_id for spec in HEALTHY}

        host.repair()
        assert {item.sandbox_id for item in supervisor.list()} == {
            spec.sandbox_id for spec in SPECS
        }
        assert supervisor.inventory()[1] == ()
    finally:
        supervisor.close()

    [record] = [item for item in caplog.records if hasattr(item, "container_name")]
    assert record.event == "chat_sandbox_unreadable"
    assert record.container_id == "container-0"
    assert record.container_name == DAMAGED.container_name
    assert record.sandbox_id == DAMAGED.sandbox_id
    assert "unexpectedly nil" in record.detail


def test_a_message_to_an_unreadable_chat_neither_loses_nor_replaces_its_container(monkeypatch):
    """A lost container costs the chat its context, so this one must not be answered as lost."""
    host = _Host(monkeypatch, running=False)
    host.damage()
    supervisor = host.supervisor()
    supervisor.list()

    manifest = [SharedMemberManifest(thread_id=DAMAGED.thread_id, resident_slot_id=0)]
    with pytest.raises(SandboxError, match="unexpectedly nil") as refused:
        supervisor.register_manifest(DAMAGED, manifest, expected_container_id="container-0")
    assert not isinstance(refused.value, RetainedChatLost)
    with pytest.raises(SandboxError, match="unexpectedly nil"):
        host.manager.create(DAMAGED)

    assert [item for item in host.docker.containers if item.startswith("created-")] == []


# ── deletion ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("known", [True, False])
def test_a_deletion_never_proves_an_unreadable_container_absent(monkeypatch, tmp_path, known):
    host = _Host(monkeypatch, running=False)
    supervisor = host.adopted() if known else host.supervisor()
    if known:
        for group in supervisor.state.groups.values():
            for member in group.members.values():
                member.transport, member.resident_state = None, "stopped"
    host.damage()
    supervisor.list()
    service = SandboxDeletionBackupService(supervisor, state_dir=tmp_path)
    identity = ArchiveIdentity(DAMAGED.thread_id, "delete-1", DAMAGED.generation, "container-0", "")

    with pytest.raises(SandboxError) as refused:
        service.discard(identity, sandbox_id=DAMAGED.sandbox_id)

    assert not isinstance(refused.value, RetainedChatLost)
    assert "container-0" in host.docker.containers
    assert not list(tmp_path.glob("**/discarded.json"))


# ── the listing itself ────────────────────────────────────────────────


@pytest.mark.parametrize("fault", ["mount", "labels"])
def test_a_container_that_must_not_be_used_does_not_hide_the_others(monkeypatch, fault):
    host = _Host(monkeypatch, running=False)
    docker_json = host.docker._container_json

    def with_fault(container):
        raw = docker_json(container)
        if container["Id"] == "container-0":
            if fault == "mount":
                raw["Mounts"] = [{"Type": "bind", "Destination": "/workspace"}]
            else:
                raw["Config"]["Labels"] = {
                    key: value
                    for key, value in raw["Config"]["Labels"].items()
                    if not key.endswith("memory-limit")
                }
        return raw

    monkeypatch.setattr(host.docker, "_container_json", with_fault)

    listed = host.manager.list()

    assert [item.container_id for item in listed.readable] == ["container-1", "container-2"]
    assert [item.container_id for item in listed.unreadable] == ["container-0"]


def _inspections(monkeypatch, host) -> Callable[[], list[list[str]]]:
    """What the host asks Docker to inspect, since the last time this was called."""
    calls: list[list[str]] = []
    run = host.manager.exact.run

    def recorded(argv, **kwargs):
        if argv[1:3] == ["container", "inspect"]:
            calls.append(argv[3:])
        return run(argv, **kwargs)

    def taken() -> list[list[str]]:
        asked, calls[:] = list(calls), []
        return asked

    monkeypatch.setattr(host.manager.exact, "run", recorded)
    return taken


def test_an_unreadable_container_is_asked_about_ever_more_seldom_and_logged_once_a_minute(
    monkeypatch, caplog
):
    host = _Host(monkeypatch)
    host.damage()
    inspections = _inspections(monkeypatch, host)
    everything = ["container-0", "container-1", "container-2"]

    with caplog.at_level(logging.ERROR):
        host.manager.list()
        assert inspections() == [everything, *([ref] for ref in everything)]
        asked_after = []
        for second in range(1, 241):
            host.now += 1
            assert [item.container_id for item in host.manager.list().unreadable] == ["container-0"]
            if ["container-0"] in inspections():
                asked_after.append(second)
    assert asked_after == [5, 15, 35, 75, 135, 195], "5, 10, 20, 40 and then every 60 seconds"
    assert len(caplog.records) == 1 + 240 // listing.REPORT_INTERVAL_S

    host.repair()
    assert host.manager.list().unreadable == ()


class _Slow:
    """A Docker whose inspections of the containers in ``hanging`` never answer."""

    def __init__(self, monkeypatch, host, hanging: set[str]) -> None:
        self.hanging = hanging
        run = host.manager.exact.run

        def hang(argv, *, timeout, **kwargs):
            if argv[1:3] == ["container", "inspect"] and self.hanging.intersection(argv[3:]):
                host.now += timeout
                raise SandboxError("Docker lifecycle command failed: the Engine API timed out")
            return run(argv, timeout=timeout, **kwargs)

        monkeypatch.setattr(host.manager.exact, "run", hang)


def _with_more(host, count: int) -> set[str]:
    """``count`` containers in all, and their ids."""
    for index in range(3, count):
        spec = _spec(thread=f"athr_{index}", sandbox=f"asbx_{index}")
        host.docker.add_container(
            f"container-{index}",
            name=spec.container_name,
            labels={**spec.docker_labels(), CHAT_NAMESPACE_LABEL: _NAMESPACE},
            image=spec.sandbox_image_digest or "img",
        )
    return {f"container-{index}" for index in range(count)}


def test_containers_that_hang_cost_a_listing_a_bounded_time(monkeypatch):
    """A shim that does not answer holds each inspection of its container to the timeout."""
    host = _Host(monkeypatch)
    _Slow(monkeypatch, host, {"container-0", "container-1"})
    first = host.manager.list()
    assert [item.container_id for item in first.unreadable] == ["container-0", "container-1"]
    assert [item.container_id for item in first.readable] == ["container-2"]

    # Both are due again: one is asked, so the heartbeat that waits ten seconds gets its answer.
    host.now += listing.LAST_RETRY_S
    started = host.now
    assert len(host.manager.list().unreadable) == 2
    assert host.now - started == listing.SINGLE_INSPECT_TIMEOUT_S


def test_after_a_stall_of_docker_every_healthy_container_returns_in_one_listing(monkeypatch):
    host = _Host(monkeypatch, running=False)
    everything = _with_more(host, 40)
    docker = _Slow(monkeypatch, host, set(everything) - {"container-2"})
    stalled = host.manager.list()
    assert stalled.container_ids == everything

    docker.hanging = {"container-0"}
    host.now += listing.FIRST_RETRY_S
    first = host.manager.list()
    assert first.container_ids == everything
    # Those there was no time for go first. Of the others, the one that still hangs ended the asking.
    assert len(first.readable) > 30
    host.now += listing.FIRST_RETRY_S
    second = host.manager.list()

    assert [item.container_id for item in second.unreadable] == ["container-0"]
    assert len(second.readable) == 39


def test_containers_there_was_no_time_to_ask_about_are_named_and_the_supervisor_starts(
    monkeypatch,
):
    host = _Host(monkeypatch, running=False)
    everything = _with_more(host, 20)
    _Slow(monkeypatch, host, set(everything) - {"container-0"})
    supervisor = host.supervisor()
    try:
        supervisor.start()
        assert set(supervisor.state.groups) == {DAMAGED.sandbox_id}
        unreadable = supervisor.inventory()[1]
    finally:
        supervisor.close()

    assert {item.container_id for item in unreadable} == everything - {"container-0"}
    assert any("too slow to be asked" in item.reason for item in unreadable)


@pytest.mark.parametrize("count", [6, 7])
def test_healthy_containers_behind_many_that_hang_return(monkeypatch, count):
    """Those that hang come first in the listing and use up all the time there is to ask."""
    host = _Host(monkeypatch, running=False)
    everything = _with_more(host, 12)
    hanging = {f"container-{index}" for index in range(count)}
    _Slow(monkeypatch, host, hanging)

    first = host.manager.list()
    assert first.container_ids == everything
    assert [item.container_id for item in first.readable] == ["container-11"]
    # The first listing asked six. A seventh that hangs holds the healthy ones up once more.
    for _ in range(count - 6):
        host.now += 1
        assert host.manager.list().container_ids == everything
    for _ in range(3):
        host.now += 1
        listed = host.manager.list()
        assert {item.container_id for item in listed.readable} == everything - hanging
        assert {item.container_id for item in listed.unreadable} == hanging


def test_a_listing_that_fails_remembers_what_it_asked(monkeypatch, caplog):
    """No listing gets to a healthy container at once, but each one gets further."""
    host = _Host(monkeypatch, running=False)
    everything = _with_more(host, 12)
    healthy = {"container-9", "container-10"}
    _Slow(monkeypatch, host, everything - healthy)

    with (
        caplog.at_level(logging.ERROR),
        pytest.raises(SandboxError, match="answers for none"),
    ):
        host.manager.list()
    logged = [record for record in caplog.records if record.event == "chat_sandbox_unreadable"]
    assert {record.container_id for record in logged} == everything

    # Three that hang were not asked yet, and each listing asks one more of them.
    for _ in range(3):
        host.now += 1
        with contextlib.suppress(SandboxError):
            host.manager.list()
    host.now += 1
    listed = host.manager.list()
    assert {item.container_id for item in listed.readable} == healthy
    assert listed.container_ids == everything


def test_a_docker_that_answers_for_no_container_fails_the_listing(monkeypatch):
    host = _Host(monkeypatch, running=False)
    _Slow(monkeypatch, host, _with_more(host, 20))

    for _ in range(3):
        with pytest.raises(SandboxError, match="answers for none"):
            host.manager.list()
        host.now += 1


def test_a_listing_beside_another_never_loses_a_container_the_other_one_read(monkeypatch):
    """Both share what failed before, and either may be the one that finds it readable again."""
    host = _Host(monkeypatch)
    host.damage()
    host.manager.list()
    run = host.manager.exact.run
    nested = []

    def beside(argv, **kwargs):
        answer = run(argv, **kwargs)
        if argv[1:3] == ["container", "inspect"] and not nested:
            nested.append(True)
            host.repair()
            assert host.manager.list().unreadable == ()
        return answer

    monkeypatch.setattr(host.manager.exact, "run", beside)

    assert host.manager.list().container_ids == {"container-0", "container-1", "container-2"}


#: Errors that name a container and are not Docker's word that it does not exist.
NOT_MISSING = [
    "Error response from daemon: snapshot {ref} does not exist: not found",
    "Error response from daemon: container {ref} metadata: not found",
    "Error response from daemon: No such container: {ref}-other",
    "Error response from daemon: No such container",
]


@pytest.mark.parametrize("error", NOT_MISSING)
def test_only_dockers_own_words_for_a_missing_container_prove_it_absent(
    monkeypatch, tmp_path, error
):
    host = _Host(monkeypatch, running=False)
    for ref in ("container-0", DAMAGED.container_name):
        host.errors[ref] = error.format(ref=ref)

    assert [item.container_id for item in host.manager.list().unreadable] == ["container-0"]
    with pytest.raises(SandboxError, match="inspect failed"):
        host.manager.inspect(DAMAGED.container_name)
    service = SandboxDeletionBackupService(host.supervisor(), state_dir=tmp_path)
    identity = ArchiveIdentity(DAMAGED.thread_id, "delete-1", DAMAGED.generation, "container-0", "")
    with pytest.raises(SandboxError):
        service.discard(identity, sandbox_id=DAMAGED.sandbox_id)
    assert not list(tmp_path.glob("**/discarded.json"))


@pytest.mark.parametrize(
    ("kind", "stderr", "missing"),
    [
        ("container", "Error: No such container: abc\n", True),
        ("container", "Error response from daemon: No such container: abc", True),
        ("container", "Error: No such object: abc", True),
        ("container", "Error: No such container: abcd", False),
        ("container", "Error response from daemon: network abc not found", False),
        ("network", "Error response from daemon: network abc not found", True),
        ("network", "Error: No such network: abc", True),
        ("network", "Error response from daemon: endpoint of abc not found", False),
    ],
)
def test_what_counts_as_missing(kind, stderr, missing):
    assert says_missing(stderr, kind, "abc") is missing


def test_a_container_that_was_read_and_must_not_be_used_is_lost(monkeypatch):
    """Its chat can go on in a new sandbox. Only one that could not be read is worth waiting for."""
    host = _Host(monkeypatch, running=False)
    docker_json = host.docker._container_json
    monkeypatch.setattr(
        host.docker,
        "_container_json",
        lambda container: (
            docker_json(container) | {"Mounts": [{"Type": "bind", "Destination": "/workspace"}]}
        ),
    )

    with pytest.raises(RetainedChatLost):
        host.manager.require_existing(DAMAGED, container_id="container-0")


def test_an_unreadable_leftover_of_an_environment_test_is_nobodys_sandbox(monkeypatch):
    """Named, it would keep its server from being released."""
    host = _Host(monkeypatch, running=False)
    host.docker.containers["container-0"]["labels"][ENVIRONMENT_TEST_LABEL] = "run-1"
    host.damage()

    listed = host.manager.list()

    assert listed.unreadable == ()
    assert [item.container_id for item in listed.readable] == ["container-1", "container-2"]


def test_a_container_removed_while_unreadable_is_gone(monkeypatch):
    host = _Host(monkeypatch)
    host.damage()
    assert len(host.manager.list().unreadable) == 1

    del host.docker.containers["container-0"]

    listed = host.manager.list()
    assert listed.unreadable == ()
    assert listed.container_ids == {"container-1", "container-2"}


def test_docker_leaving_a_container_out_of_its_answer_does_not_make_it_gone(monkeypatch):
    host = _Host(monkeypatch)
    readable = host.docker._container_json
    host.docker.containers["container-0"]["status"] = "running"
    monkeypatch.setattr(
        host.docker,
        "_container_json",
        lambda raw: {} if raw["Id"] == "container-0" else readable(raw),
    )

    listed = host.manager.list()

    assert [item.container_id for item in listed.unreadable] == ["container-0"]
    assert [item.container_id for item in listed.readable] == ["container-1", "container-2"]
