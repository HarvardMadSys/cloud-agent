"""A virtual-time world for the server pool: a stand-in Portal, nodes, Hosts and chats.

The control plane's own code runs unchanged: scheduler, autoscaler, worker, stores and the
CloudLab adapter, against the real database. Time is virtual in both: ``simclock.now()`` shadows
the database's ``now()`` through the search path, and the modules' ``datetime`` is replaced.
"""

from __future__ import annotations

import asyncio
import contextvars
import heapq
import itertools
import json
import random
import sys
from collections import Counter
from datetime import UTC, datetime as real_datetime, timedelta
from unittest.mock import AsyncMock
from uuid import uuid4

import asyncpg
import httpx
from tests.support.agent_jobs import SHARED_HOST_CAPABILITIES, shared_claim_attestation
from tests.support.audit import BY_ADMIN
from tests.support.db import db_config
from tests.support.deletions import OwningHost
from tests.support.saved_settings import adopt_settings
from tests.support.ssh_keys import host_key, private_key
from tests.support.storage import partial_storage

from cloud_agent.application.compute.compute_autoscale import CloudLabAutoscaler
from cloud_agent.application.compute.compute_reconcile import ComputeReconciler
from cloud_agent.application.compute.compute_resources import ComputeCommands
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.ports.external.host_bootstrap import (
    BootstrapResult,
    DeploymentProfile,
    HostInventory,
)
from cloud_agent.providers.compute.cloudlab import CloudLabProvider
from cloud_agent.providers.compute.compute_registry import (
    ComputeProviderRegistration,
    ComputeProviderRegistry,
)
from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore
from cloud_agent.storage.assembly import Storage
from cloud_agent.workers.compute_resources import SHORT_KINDS, ComputeResourceWorker

_PORTAL = "https://portal.example.org/v1"
GIB = 1024**3
RUN = contextvars.ContextVar("compute_world_run", default=None)


class Clock:
    """Real time plus an offset that only the driver moves."""

    def __init__(self) -> None:
        self.offset = timedelta(0)
        self.heap: list = []
        self.sleeping: Counter = Counter()
        self.serial = itertools.count()
        self.start = real_datetime.now(UTC)
        self.pool = None

    def now(self) -> real_datetime:
        return real_datetime.now(UTC) + self.offset

    @property
    def t(self) -> float:
        return (self.now() - self.start).total_seconds()

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            return
        run = RUN.get()
        done = asyncio.get_running_loop().create_future()
        self.sleeping[run] += 1
        # Counted as awake from the moment it is woken, not once its task runs again.
        done.add_done_callback(lambda _: self.sleeping.update({run: -1}))
        heapq.heappush(self.heap, (self.t + seconds, next(self.serial), done))
        await done

    async def advance(self, seconds: float) -> None:
        self.offset += timedelta(seconds=seconds)
        async with self.pool.acquire() as conn:
            await conn.execute("UPDATE simclock.state SET shift=$1", self.offset)
        while self.heap and self.heap[0][0] <= self.t:
            _, _, done = heapq.heappop(self.heap)
            if not done.done():
                done.set_result(None)
        await asyncio.sleep(0)


def install_python_clock(monkeypatch, clock: Clock) -> None:
    class Meta(type):
        def __instancecheck__(cls, value):
            return isinstance(value, real_datetime)

        def __call__(cls, *args, **kwargs):
            return real_datetime(*args, **kwargs)

    class SimDatetime(real_datetime, metaclass=Meta):
        @classmethod
        def now(cls, tz=None):
            value = clock.now()
            return value if tz is None else value.astimezone(tz)

        fromisoformat = staticmethod(real_datetime.fromisoformat)
        fromtimestamp = staticmethod(real_datetime.fromtimestamp)
        combine = staticmethod(real_datetime.combine)

    for name, module in list(sys.modules.items()):
        if name.startswith("cloud_agent.") and vars(module).get("datetime") is real_datetime:
            monkeypatch.setattr(module, "datetime", SimDatetime)


async def install_database_clock(admin: asyncpg.Connection) -> None:
    await admin.execute(
        """CREATE SCHEMA IF NOT EXISTS simclock;
           CREATE TABLE IF NOT EXISTS simclock.state (shift interval NOT NULL);
           DELETE FROM simclock.state;
           INSERT INTO simclock.state VALUES ('0');
           CREATE OR REPLACE FUNCTION simclock.now() RETURNS timestamptz LANGUAGE sql STABLE AS
             'SELECT pg_catalog.now() + (SELECT shift FROM simclock.state)';
           CREATE OR REPLACE FUNCTION simclock.clock_timestamp() RETURNS timestamptz LANGUAGE sql
             VOLATILE AS
             'SELECT pg_catalog.clock_timestamp() + (SELECT shift FROM simclock.state)';"""
    )
    rows = await admin.fetch(
        """SELECT c.oid::regclass::text AS tab, a.attname AS col
           FROM pg_attrdef d JOIN pg_class c ON c.oid=d.adrelid
           JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=d.adnum
           JOIN pg_namespace n ON n.oid=c.relnamespace
           WHERE n.nspname='public' AND pg_get_expr(d.adbin,d.adrelid) IN ('now()')"""
    )
    for row in rows:
        await admin.execute(
            f'ALTER TABLE {row["tab"]} ALTER COLUMN "{row["col"]}" SET DEFAULT simclock.now()'
        )
    return [(row["tab"], row["col"]) for row in rows]


async def remove_database_clock(admin: asyncpg.Connection, columns) -> None:
    for tab, col in columns:
        await admin.execute(f'ALTER TABLE {tab} ALTER COLUMN "{col}" SET DEFAULT pg_catalog.now()')
    await admin.execute("DROP SCHEMA simclock CASCADE")


class Experiment:
    def __init__(self, world, name, payload):
        self.id = str(uuid4())
        self.name = name
        self.payload = payload
        self.created_at = world.clock.now()
        self.expires_at = self.created_at + timedelta(hours=payload["duration"])
        self.ready_at = world.clock.t + world.rng.uniform(180, 900)
        self.failed = False
        self.ends: str | None = None  # why it no longer exists
        self.registered = False
        self.never_boots = False
        #: CloudLab accepts an experiment it cannot place, fails it, then removes it.
        self.unplaced_until: float | None = None
        self.incomplete_until = -1.0
        #: Until then its reads may answer 404 although it exists, and it refuses to be deleted.
        self.misread_until = -1.0
        #: A node is in it from here on.
        self.placed_at = world.clock.t

    @property
    def token(self):
        return self.payload["bindings"].get("registrationToken")


class Portal:
    """CloudLab's Portal API as docs and the adapter describe it, with faults.

    A create may commit although its answer is lost. A deleted or expired experiment answers 404.
    """

    def __init__(self, world) -> None:
        self.world = world
        self.experiments: dict[str, Experiment] = {}
        self.outage: str | None = None  # a mode for every call while an outage lasts
        self.delete_refused = False
        self.last_was_bad = False
        self.fault_rate = 0.0
        self.capacity = True
        self.misreads = 0.0  # how many new experiments answer 404 at times although they exist
        self.calls: Counter = Counter()

    def alive(self):
        return [e for e in self.experiments.values() if e.ends is None]

    async def tick(self) -> None:
        clock = self.world.clock
        for e in self.alive():
            if e.unplaced_until is not None:
                e.failed = clock.t > e.unplaced_until
                if clock.t > e.unplaced_until + e.removed_after:
                    e.ends = "removed by CloudLab"
                    self.world.ended(e, e.ends)
                continue
            if e.expires_at <= clock.now():
                e.ends = "expired"
                self.world.ended(e, "lease expired")
            elif clock.t >= e.ready_at and not e.failed and not e.never_boots and not e.registered:
                try:
                    await self.world.commands.register_node(e.token, [self.world.host_key])
                    e.registered = True
                except Exception as exc:  # the node tries again at its next boot only
                    e.registered = True
                    self.world.note("registration_refused", e.name, getattr(exc, "code", str(exc)))

    def shown(self, e: Experiment) -> dict:
        clock = self.world.clock
        if e.failed:
            status = "failed"
        elif clock.t < e.ready_at or e.never_boots:
            left = e.ready_at - clock.t
            status = "provisioning" if left > 120 else "booting"
        else:
            status = "ready"
        return {
            "id": e.id,
            "name": e.name,
            "project": "lab",
            "profile_name": "cloud-agent-node",
            "profile_project": "lab",
            "status": status,
            "created_at": e.created_at.isoformat(),
            "expires_at": e.expires_at.isoformat(),
            "sshpubkey": e.payload.get("sshpubkey"),
            "bindings": {k: v for k, v in e.payload["bindings"].items() if "regist" not in k},
            "aggregates": {}
            if clock.t < max(e.incomplete_until, e.placed_at) or e.unplaced_until is not None
            else {
                "agg": {
                    "nodes": [
                        {
                            "client_id": "node0",
                            "urn": f"urn:publicid:IDN+lab+sliver+{e.id}",
                            "hostname": f"{e.name}.example.org",
                        }
                    ]
                }
            },
        }

    def _fault(self, method: str) -> str | None:
        if self.outage:
            return self.outage
        if self.world.rng.random() < self.fault_rate:
            modes = ["500", "500_done", "timeout", "timeout_done", "refused", "html", "429"]
            weights = [3, 2, 2, 2, 2, 1, 2]
            return self.world.rng.choices(modes, weights)[0]
        return None

    async def respond(self, request: httpx.Request) -> httpx.Response:
        world, rng = self.world, self.world.rng
        method, path = request.method, request.url.path.removeprefix("/v1")
        self.calls[method] += 1
        fault = self._fault(method)
        await world.clock.sleep(rng.choice([0, 0, 0, 5, 20]) if world.slow else 0)
        if fault == "refused":
            raise httpx.ConnectError("refused", request=request)
        if fault == "500":
            return httpx.Response(500, json={"error": "Internal server error"})
        if fault == "429":
            return httpx.Response(429, json={"error": "Too many requests"})
        if fault == "timeout":
            await world.clock.sleep(60)
            raise httpx.ReadTimeout("silent", request=request)
        if fault == "html" and method == "GET":
            return httpx.Response(200, text="<html>maintenance</html>")
        answer = self.handle(method, path, request)
        if fault in {"500_done", "html"}:
            return httpx.Response(500, json={"error": "Internal server error"})
        if fault == "timeout_done":
            await world.clock.sleep(60)
            raise httpx.ReadTimeout("silent", request=request)
        return answer

    def handle(self, method, path, request) -> httpx.Response:
        world, rng = self.world, self.world.rng
        if path == "/profiles/":
            return httpx.Response(
                200, json={"profiles": [{"name": "cloud-agent-node", "project": "lab"}]}
            )
        if path == "/experiments/" and method == "GET":
            wanted = request.url.params.get("experiment_id")
            listed = [e for e in self.alive() if wanted in {None, e.id}]
            return httpx.Response(200, json={"experiments": [self.shown(e) for e in listed]})
        if path == "/experiments/" and method == "POST":
            payload = json.loads(request.content)
            if any(e.name == payload["name"] for e in self.alive()):
                return httpx.Response(400, json={"error": "Experiment name already in use"})
            e = Experiment(world, payload["name"], payload)
            if not self.capacity:
                if rng.random() < 0.3:
                    return httpx.Response(429, json={"error": "Not enough free nodes"})
                e.unplaced_until = world.clock.t + rng.uniform(20, 70)
                e.removed_after = rng.uniform(5, 120)
            if world.faulty and e.unplaced_until is None:
                # Never two in a row: after three the pool stops for an administrator.
                bad = rng.random() if not self.last_was_bad else 1.0
                e.failed = bad < 0.08
                e.never_boots = 0.08 <= bad < 0.12
                self.last_was_bad = e.failed or e.never_boots
            if rng.random() < self.misreads:
                e.placed_at = world.clock.t + rng.uniform(0, 300)
                e.misread_until = world.clock.t + rng.uniform(60, 900)
            self.experiments[e.id] = e
            world.note("created", e.name, e.payload["bindings"].get("phystype"))
            return httpx.Response(201, json=self.shown(e))
        experiment_id = path.split("/")[2]
        e = self.experiments.get(experiment_id)
        if e is None or e.ends is not None:
            return httpx.Response(404, json={"error": "No such experiment"})
        if world.clock.t < e.misread_until:
            if method == "GET" and rng.random() < 0.5:
                return httpx.Response(404, json={"error": "No such experiment"})
            if method == "DELETE":
                return httpx.Response(400, json={"error": "Experiment is being changed"})
        if path.endswith("/manifests"):
            xml = (
                '<rspec xmlns="http://www.geni.net/resources/rspec/3"><node client_id="node0">'
                '<services><login authentication="ssh-keys" username="agent" '
                f'hostname="{e.name}.example.org" port="22"/></services></node></rspec>'
            )
            return httpx.Response(200, json={"agg": xml})
        if method == "GET":
            return httpx.Response(200, json=self.shown(e))
        if method == "PUT":
            target = real_datetime.fromisoformat(json.loads(request.content)["expires_at"])
            if world.faulty and rng.random() < 0.15:
                return httpx.Response(403, json={"error": "Extension refused"})
            e.expires_at = max(e.expires_at, target)
            world.note("extended", e.name, target.isoformat())
            return httpx.Response(200, json=self.shown(e))
        if method == "DELETE" and e.unplaced_until is not None and self.delete_refused:
            return httpx.Response(400, json={"error": "Experiment is being cleaned up"})
        if method == "DELETE":
            e.ends = "deleted"
            world.ended(e, "deleted by the control plane")
            return httpx.Response(204)
        raise AssertionError(path)


class SimHost:
    """A runner on one experiment's node."""

    def __init__(self, world, name, experiment):
        self.world = world
        self.name = name
        self.experiment = experiment
        self.credential = f"cred-{name}-{experiment.id}"
        self.slots = 2
        self.silent_until = -1.0
        self.next_beat = 0.0
        self.turns: dict[str, dict] = {}

    @property
    def up(self) -> bool:
        return self.experiment.ends is None and self.world.clock.t >= self.silent_until

    async def beat(self) -> None:
        world = self.world
        if not self.up or world.clock.t < self.next_beat:
            return
        self.next_beat = world.clock.t + 30
        sample = str(uuid4())
        row = await world.hosts.record_host_heartbeat(
            host=self.name,
            credential_hash=hash_secret(self.credential),
            capabilities=SHARED_HOST_CAPABILITIES,
            sandbox_image_digest="sha256:shared-image",
            slots_total=self.slots,
            launch_error="",
            capacity={**world.capacity, "sample_id": sample},
            capacity_sample_age_ms=100,
        )
        if row is None:
            world.note("heartbeat_refused", self.name, "")
            return
        if row.get("slots_desired"):
            self.slots = row["slots_desired"]


class World:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.host_key = "ssh-ed25519 " + host_key()
        self.seed = seed
        self.clock = Clock()
        self.portal = Portal(self)
        self.sim_hosts: dict[str, SimHost] = {}
        self.events: list[tuple[float, str, str, str]] = []
        self.violations: list[str] = []
        self.runs: dict[str, asyncio.Task] = {}
        self.faulty = False
        self.slow = False
        self.ssh_fault_rate = 0.0
        self.waits: dict[str, float] = {}
        self.started: dict[str, float] = {}
        self.alerts: Counter = Counter()

    def note(self, kind, what, detail="") -> None:
        self.events.append((round(self.clock.t), kind, what, str(detail)))

    def ended(self, experiment, why) -> None:
        self.note("ended", experiment.name, why)
        for host in self.sim_hosts.values():
            if host.experiment is experiment and host.turns:
                self.violations.append(
                    f"t={self.clock.t:.0f}: {experiment.name} {why} with "
                    f"{len(host.turns)} running turns on {host.name}"
                )
                host.turns.clear()

    async def set_up(self, db_pool, monkeypatch, policy: dict) -> None:
        self.admin = await asyncpg.connect(**db_config())
        self.columns = await install_database_clock(self.admin)
        self.pool = await asyncpg.create_pool(
            **db_config(),
            min_size=2,
            max_size=12,
            server_settings={"search_path": "simclock, public, pg_catalog"},
        )
        self.clock.pool = self.pool
        policy = dict(policy)
        configuration = policy.pop("configuration", {})
        install_python_clock(monkeypatch, self.clock)
        self.store = Storage(self.pool)
        self.hosts = self.store.host_pool
        repo = self.repo = self.store.compute_resources
        self.capacity = {
            "schema_version": 1,
            "linux_boot_id": "00000000-0000-4000-8000-000000000002",
            "source": "linux_host_proc_and_docker_list",
            "cpu_percent": 10.0,
            "cpu_logical_count": 16,
            "cpu_window_seconds": 30.0,
            "memory_total_bytes": 64 * GIB,
            "memory_available_bytes": 40 * GIB,
            "inventory": {
                "namespace": "n",
                "status": "available",
                "running": 0,
                "stopped": 0,
                "other_states": {},
                "reason": None,
            },
            "missing": {"cpu": None, "memory": None},
        }
        adopt_settings(
            monkeypatch,
            {
                "compute.registration_url": "https://control.example.org/register",
                "compute.cloudlab_api_url": _PORTAL,
            },
        )
        await self.store.settings.seed_settings({"compute.cloudlab_api_url": _PORTAL})
        secrets = ComputeSecretStore(repo, key="x" * 32)
        self.provider = CloudLabProvider(
            api_url=lambda: _PORTAL,
            resolver=secrets,
            client=httpx.AsyncClient(transport=httpx.MockTransport(self.portal.respond)),
        )
        self.registry = ComputeProviderRegistry(
            [
                ComputeProviderRegistration(
                    id="cloudlab", label="CloudLab", provider=self.provider, fields=()
                )
            ]
        )
        for connection_id, provider_id, secret in (
            ("lab", "cloudlab", "token"),
            ("key", "existing_ssh", private_key()),
        ):
            await repo.save_connection(
                connection_id=connection_id,
                name=connection_id,
                provider_id=provider_id,
                configuration={},
                secret_ciphertext=secrets.encrypt(connection_id, provider_id, secret),
                masked_summary="configured",
                status="verified",
            )
        await repo.set_sign_in_key("key", **BY_ADMIN)
        self.commands = ComputeCommands(
            store=partial_storage(compute_resources=repo), registry=self.registry, secrets=secrets
        )
        routes = [f"slot-{i}" for i in range(policy["max_hosts"])]
        profiles = {
            name: DeploymentProfile(
                id=name,
                label=name,
                source_bundle="/test/source.tar",
                source_sha256="a" * 64,
                deployment_sha="b" * 40,
                environment_ref="stored-profile:test:environment",
            )
            for name in routes
        }
        self.commands.deployment_profiles = AsyncMock(return_value=profiles)
        manager = OwningHost()
        manager.health = AsyncMock(side_effect=self._manager_health)
        for module in ("compute_reconcile", "compute_retirement", "compute_rotation"):
            monkeypatch.setattr(
                f"cloud_agent.application.compute.{module}.sandbox_manager_for_host",
                lambda host: manager,
            )

        async def alert(event, details=None, **more):
            self.alerts[event] += 1
            self.note("alert", event, json.dumps(details or more, default=str)[:300])

        for name, module in list(sys.modules.items()):
            if name.startswith("cloud_agent.") and "deliver_event" in vars(module):
                monkeypatch.setattr(module, "deliver_event", alert)
        self.alert = alert
        await repo.update_cloudlab_autoscaling(
            expected_revision=0,
            policy={
                "enabled": True,
                "provider_id": "cloudlab",
                "connection_id": "lab",
                "configuration": {
                    "credential_ref": "lab",
                    "project": "lab",
                    "profile_name": "cloud-agent-node",
                    "profile_project": "lab",
                    "duration": 6,
                    "ssh_username": "agent",
                    "ssh_credential_ref": "key",
                    "host_key_source": "registration",
                    "node_types": ["t1", "t2", "t3"],
                    "node_type_binding": "phystype",
                    **configuration,
                },
                "deployment_profiles": routes,
                "sandbox_storage_path": None,
                "scale_up_sustain_seconds": 120,
                "scale_down_idle_seconds": 1800,
                "cooldown_seconds": 600,
                "scale_down_enabled": True,
                "renewal_policy": {
                    "enabled": True,
                    "reason": "evaluation",
                    "renew_before_seconds": 7200,
                    "extend_to_horizon_seconds": 5 * 3600,
                    "stop_new_groups_before_seconds": 1800,
                    "stop_claims_before_seconds": 300,
                    "move_out_before_seconds": 0,
                    "rotation_enabled": False,
                    "max_node_age_seconds": 604800,
                    "node_types": [],
                    "node_type_binding": "phystype",
                },
                **policy,
            },
            profile_snapshots={n: p.model_dump(mode="json") for n, p in profiles.items()},
            **BY_ADMIN,
        )
        self.restart()

    async def tear_down(self) -> None:
        for task in self.runs.values():
            task.cancel()
        await asyncio.gather(*self.runs.values(), return_exceptions=True)
        await self.pool.close()
        await remove_database_clock(self.admin, self.columns)
        await self.admin.close()

    # -- the control plane -------------------------------------------------

    def restart(self) -> None:
        """A new control-plane process: whatever ran is cut off."""
        for task in self.runs.values():
            task.cancel()
        self.runs.clear()
        reconciler = ComputeReconciler(
            commands=self.commands,
            store=partial_storage(compute_resources=self.repo, host_pool=self.hosts),
            bootstrap=self,
        )
        self.autoscaler = CloudLabAutoscaler(
            store=partial_storage(compute_resources=self.repo, host_pool=self.hosts),
            expected_deployment_sha="",
            alert=self.alert,
        )
        self.worker = ComputeResourceWorker(reconciler, autoscaler=self.autoscaler)
        self.identity = str(uuid4())
        self.slots_busy: dict[str, str | None] = {}

    async def consume(self) -> None:
        """Every idle consumer claims once, as each does every five seconds, and goes on."""
        while True:
            claimed_any = False
            for slot, kinds in [*((str(i), None) for i in range(4)), ("short", SHORT_KINDS)]:
                worker_id = f"{self.identity}:{slot}"
                if worker_id in self.runs:
                    continue
                operation = await self.repo.claim_operation(worker_id=worker_id, kinds=kinds)
                if operation is None:
                    continue
                claimed_any = True
                context = contextvars.copy_context()
                context.run(RUN.set, worker_id)
                self.runs[worker_id] = asyncio.get_running_loop().create_task(
                    self.worker.execute_claimed(operation), context=context
                )
                self.runs[worker_id].operation = operation
            await self.settle()
            if not claimed_any:
                return

    async def settle(self) -> None:
        """Let every operation go on until it ended or waits in virtual time."""
        for _ in range(20000):
            for worker_id, task in list(self.runs.items()):
                if task.done():
                    if not task.cancelled() and task.exception():
                        raise task.exception()
                    del self.runs[worker_id]
            if all(self.clock.sleeping[worker_id] > 0 for worker_id in self.runs):
                return
            await asyncio.sleep(0.001)
        raise AssertionError(f"operations neither end nor wait: {list(self.runs)}")

    async def renew(self) -> None:
        for worker_id, task in list(self.runs.items()):
            operation = task.operation
            if not await self.repo.renew_operation_lease(
                operation_id=operation["id"],
                generation=operation["generation"],
                worker_id=operation["worker_id"],
            ):
                task.cancel()
                self.note("lost_lease", worker_id, operation["kind"])

    # -- SSH effects ---------------------------------------------------------

    def _experiment_of(self, node) -> Experiment:
        name = node.connection.address.split(".")[0]
        found = [e for e in self.portal.experiments.values() if e.name == name]
        assert found, name
        return found[-1]

    async def _ssh(self, node, seconds: float) -> Experiment:
        experiment = self._experiment_of(node)
        await self.clock.sleep(seconds)
        if experiment.ends is not None:
            raise ProviderError("ssh_connection_failed", "SSH failed", retryable=True)
        if self.rng.random() < self.ssh_fault_rate:
            raise self.rng.choice(
                [
                    ProviderError("temporarily_unavailable", "timed out", retryable=True),
                    ProviderError("result_unknown", "connection lost", retryable=True),
                ]
            )
        return experiment

    async def deploy(self, node, profile, intent, token, *, prerequisites=None, reenroll=False):
        experiment = await self._ssh(node, self.rng.uniform(60, 400))
        host = self.sim_hosts.get(intent.host)
        if token is not None:
            host = SimHost(self, intent.host, experiment)
            assert await self.hosts.consume_enroll_token(
                token_hash=hash_secret(token.get_secret_value()), host=intent.host
            )
            await self.hosts.register_host(
                host=intent.host,
                credential_hash=hash_secret(host.credential),
                enrollment_token_hash=hash_secret(token.get_secret_value()),
                capabilities=SHARED_HOST_CAPABILITIES,
                slots_total=host.slots,
                sandbox_manager_url="http://127.0.0.1:18092",
            )
            self.sim_hosts[intent.host] = host
            self.note("host_up", intent.host, experiment.name)
        return BootstrapResult(ready=True, host=intent.host, deployment_sha=profile.deployment_sha)

    async def readiness(self, node, profile, intent):
        await self._ssh(node, 2)
        return BootstrapResult(
            ready=intent.host in self.sim_hosts,
            host=intent.host,
            deployment_sha=profile.deployment_sha,
        )

    async def inventory(self, node, profile, intent, recorded=None):
        await self._ssh(node, 5)
        return HostInventory(complete=True)

    async def quiesce(self, node, profile, intent):
        await self._ssh(node, 5)
        return 0

    async def _manager_health(self, *args, **kwargs):
        if self.rng.random() < self.ssh_fault_rate:
            raise httpx.ConnectError("sandbox manager unreachable")
        return {}

    # -- chats ---------------------------------------------------------------

    async def submit(self) -> None:
        serial = len(self.waits) + len(self.started)
        job = await self.store.conversation_commands.create_job(
            user_id=f"u{serial}",
            repo="acme/widgets",
            task_prompt="do",
            runtime="claude-code",
            model="glm-5.1",
            environment_selection={},
        )
        self.waits[job["id"]] = self.clock.t

    async def claim_and_finish(self) -> None:
        for host in list(self.sim_hosts.values()):
            for job_id, turn in list(host.turns.items()):
                if turn["ends"] <= self.clock.t and host.up:
                    await self.store.attempt_commands.transition(
                        job_id=job_id,
                        attempt_id=turn["attempt_id"],
                        lease_generation=turn["lease_generation"],
                        to_state="failed",
                    )
                    del host.turns[job_id]
            if not host.up:
                continue
            while self.waits and len(host.turns) < host.slots:
                claim = await self.store.attempt_commands.claim_job(
                    worker_id=f"{host.name}-w",
                    lease_ttl_seconds=6 * 3600,
                    host=host.name,
                    host_credential_hash=hash_secret(host.credential),
                    claim_attestation=shared_claim_attestation(),
                )
                if claim is None:
                    break
                self.started[claim["id"]] = self.clock.t - self.waits.pop(claim["id"])
                host.turns[claim["id"]] = {
                    "attempt_id": claim["attempt_id"],
                    "lease_generation": claim["lease_generation"],
                    "ends": self.clock.t + self.rng.uniform(60, 2400),
                }

    async def reap(self) -> None:
        await self.hosts.reap_offline_hosts(interval_seconds=30, missed_intervals=3)
        await self.hosts.finish_host_removals()

    # -- time ----------------------------------------------------------------

    async def tick(self, seconds: float = 15) -> None:
        await self.clock.advance(seconds)
        await self.settle()
        await self.portal.tick()
        for host in list(self.sim_hosts.values()):
            await host.beat()
        await self.claim_and_finish()

    async def control(self) -> None:
        for name, step in (
            ("scheduler", self.worker.reconciler.schedule),
            ("autoscaler", self.autoscaler.reconcile),
        ):
            try:
                await step()
            except Exception as exc:
                self.note("pass_failed", name, f"{type(exc).__name__}: {exc}")

    async def administer(self) -> None:
        """Do what the alerts about an acquisition that stopped for good ask an administrator to.

        One whose create has an unknown outcome names no experiment: a create sent after a node
        type was skipped ends so when its answer is lost. One whose failed server had a node stops
        when the answer to its DELETE is lost.
        """
        for operation in await self.repo.list_operations(kinds=["acquire"]):
            name = "ca-" + operation["allocation_id"].replace("-", "")[:10]
            made = [e for e in self.portal.alive() if e.name.startswith(name)]
            reasons = operation["result"].get("blocked_reasons") or [{}]
            if operation["state"] == "unknown" and made:
                await self.repo.resolve_acquisition(
                    operation_id=operation["id"], external_id=made.pop().id
                )
            elif operation["state"] == "unknown" or (
                (operation["state"], operation["step"]) == ("blocked", "releasing_failed")
                and reasons[0].get("code") == "resource_visibility_unknown"
            ):
                server = await self.repo.get_allocation(operation["allocation_id"])
                await self.commands.force_remove_server(
                    server["id"], expected_revision=server["revision"], on_ended=AsyncMock()
                )
            else:
                continue
            self.note("administrator", name, f"deleted {len(made)} there")
            for experiment in made:
                experiment.ends = "deleted"
                self.ended(experiment, "deleted by the administrator")

    async def dump(self) -> dict:
        state = await self.repo.get_cloudlab_autoscaling()
        operations = [
            (o["kind"], o["state"], o["step"], o["message"])
            for o in await self.repo.list_operations()
            if o["state"] not in {"succeeded", "failed", "cancelled"}
        ]
        return {
            "runtime": {
                k: state["runtime"][k]
                for k in ("blocker_code", "blocker_message", "last_decision", "slot_status")
            },
            "members": [
                (m["allocation_id"][:8], m["state"], m.get("host")) for m in state["members"]
            ],
            "operations": operations,
            "alive": [(e.name, self.portal.shown(e)["status"]) for e in self.portal.alive()],
        }
