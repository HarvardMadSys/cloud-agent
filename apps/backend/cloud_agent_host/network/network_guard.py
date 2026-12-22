"""Install, verify and maintain this deployment's sandbox network rules on the host.

The rules themselves are :mod:`cloud_agent_shared.egress`.

**Who can touch the host's rules.** The runner and the sandbox manager hold the Docker socket but no
``NET_ADMIN``. They change host rules through a helper: this process's own image, in the host's
network namespace under plain runc, with ``NET_ADMIN`` and no other capability, a read-only root and
no-new-privileges, running ``nft``. A process that outlives its steps keeps one such helper
(:mod:`cloud_agent_host.network.network_guard_helper`); any other step uses a disposable one. The
kernel holds the rules, so they outlive the process that installed them; a host reboot clears them,
and nothing starts a group until they are back.

**Verified, not assumed.** After every install the tables are read back and compared with what was
rendered: every chain, its hook and rule count, the protected set, the pool registration. A failed
check means no new group network and no activation.

**One request per step.** An install and its read-back are one step, and a relay update reads,
compares and writes in one step (:data:`_NFT_BATCH`). A relay update is skipped only when this guard
wrote or read those exact exceptions for that exact Docker network within
:data:`HELD_RELAYS_TRUST_S`, with no reinstall or failed check since. Every read-back confirms or
forgets them.

**Bridges update side by side** and only updates of one bridge take turns. An install and its
read-back run alone, so no update can slip between the install and the check that must pass before a
group joins its bridge.

**A turn's child** adopts its host's verification (:meth:`HostNetworkGuard.adopt`) and starts no
helper, until that verification is :data:`GUARD_RECHECK_S` old.

**A reinstalled table holds no exceptions.** Every read-back reports what each bridge still holds
(:class:`HeldExceptions`), so the sweep can give a group that kept running its relays and SSH
targets back.

**Neighbours.** Every deployment registers its address pool in its own table, checked after the
install, so of two deployments starting together with overlapping pools at least the later one sees
the other and refuses. The pool must also stay clear of every network the host routes: Docker takes
an explicit subnet as given.
"""

from __future__ import annotations

import contextlib
import functools
import ipaddress
import json
import math
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.network import network_guard_helper
from cloud_agent_host.network.network_guard_helper import (
    HelperStuck,
    LongLivedHelper,
    Remove,
    Spawn,
    serve_program,
)
from cloud_agent_shared.egress import (
    RELAY_FAMILIES,
    SSH_TARGET_FAMILIES,
    SSH_TARGETS_SET,
    TABLE_PREFIX,
    SandboxNetwork,
    render_ruleset,
)
from cloud_agent_shared.errors import SandboxError

logger = get_logger(__name__)

#: How long activations trust a verification. The background sweep reads the kernel on every pass
#: instead (:meth:`HostNetworkGuard.recheck`).
GUARD_RECHECK_S = 60.0
#: How old a verification may get before the sweep renews it. Earlier than :data:`GUARD_RECHECK_S`
#: by more than a sweep pass and a renewal take, so an activation never pays for it.
GUARD_RENEW_S = 45.0
#: How long a remembered relay update is trusted after a kernel read showed it held: two passes of
#: the running-group sweep. The memory may replace an activation's read only while the sweep keeps
#: reading in its place.
HELD_RELAYS_TRUST_S = 10.0
#: The turn-payload key the host's verification travels under. The parent adds it after the claim's
#: underscore keys are stripped, so a claim can never supply one.
VERIFICATION_KEY = "_network"

_HELPER_TIMEOUT_S = 60
#: How much of a failed check's reason a child repeats: the host reads at most 4 KiB of its answer
#: line.
_HANDED_REASON_MAX = 1000
_RULE = re.compile(r"^add rule (\w+) (\S+) (\w+) ")
_BASE_CHAIN = re.compile(r"^add chain (\w+) (\S+) (\w+) \{ type filter hook (\w+) ")

# One guard step: an optional install, then the reads in order, then optionally one bridge's relay
# and SSH target updates, each computed from what the kernel holds at that moment. The first nft
# failure ends the step with nft's own message and no output.
_NFT_BATCH = """
import json
import subprocess
import sys

request = json.load(sys.stdin)


def nft(args, stdin=None):
    result = subprocess.run(["nft", *args], input=stdin, capture_output=True, text=True)
    if result.returncode:
        sys.stderr.write(result.stderr or result.stdout)
        sys.exit(1)
    return result.stdout


def fail(message):
    sys.stderr.write(message)
    sys.exit(1)


if request.get("install"):
    nft(["-f", "-"], request["install"])
answer = {"listings": [json.loads(nft(["-j", *args])) for args in request.get("reads", [])]}


def converge(spec, name, label):
    table, bridge, families = spec["table"], spec["bridge"], spec["families"]
    wanted = {(bridge, address, int(port)) for address, port in spec["wanted"]}
    held = {}
    for family in families:
        listing = json.loads(nft(["-j", "list", "set", family, table, name]))
        found = [item["set"] for item in listing.get("nftables", []) if "set" in item]
        if not found:
            fail("%s %s has no set '%s'" % (family, table, name))
        elements = found[0].get("elem") or []
        held[family] = set()
        for element in elements if isinstance(elements, list) else [elements]:
            value = element.get("elem", {}).get("val", element) if isinstance(element, dict) else element
            parts = value.get("concat") if isinstance(value, dict) else None
            if not isinstance(parts, list) or len(parts) != 3:
                fail("unreadable %s set element: %r" % (label, element))
            if str(parts[0]) == bridge:
                held[family].add((str(parts[0]), str(parts[1]), int(parts[2])))

    def render(elements):
        return ", ".join('"%s" . %s . %d' % element for element in sorted(elements))

    lines = []
    for family in families:
        if held[family] - wanted:
            doomed = render(held[family] - wanted)
            lines.append("delete element %s %s %s { %s }" % (family, table, name, doomed))
    add = set()
    for family in families:
        add |= wanted - held[family]
    if add:
        for family in families:
            lines.append("add element %s %s %s { %s }" % (family, table, name, render(add)))
    update = "\\n".join(lines) + ("\\n" if lines else "")
    if update:
        nft(["-f", "-"], update)
    return update


if request.get("relays"):
    answer["relay_update"] = converge(request["relays"], "relays", "relay")
if request.get("ssh_targets"):
    answer["ssh_update"] = converge(request["ssh_targets"], "ssh_targets", "SSH target")
json.dump(answer, sys.stdout)
"""
_NFT_SERVE = serve_program(_NFT_BATCH)


@dataclass(frozen=True)
class HeldExceptions:
    """What one read-back of this deployment's tables showed each bridge holding."""

    relays: dict[str, frozenset[tuple[str, int]]]
    ssh_targets: dict[str, frozenset[tuple[str, int]]]


@dataclass(frozen=True)
class _HeldRelays:
    """Relay exceptions this guard last wrote or read back for one bridge."""

    #: A bridge removed and created again keeps its interface name, never its network id.
    network_id: str
    endpoints: frozenset[tuple[str, int]]
    #: Monotonic time of the write or read-back that last showed them held.
    confirmed_at: float


#: Runs one ``docker`` command: ``(argv, stdin)``, and ``timeout=`` for what a long-lived helper
#: left of a step's minute.
Runner = Callable[..., subprocess.CompletedProcess[str]]


class NetworkGuardError(SandboxError):
    """The host's sandbox rules are missing, wrong, or cannot be changed."""


class _HelperLock:
    """Who may run a helper now: an install or a read-back alone, or updates of different bridges.

    Updates of different bridges cannot undo each other; updates of one bridge take turns. An
    exclusive hold waits for the updates under way, and no update starts while one waits, so a
    stream of updates cannot hold an install back.

    The exclusive side is re-entrant. Any other nesting raises rather than deadlock.
    """

    def __init__(self) -> None:
        self._changed = threading.Condition(threading.Lock())
        #: The thread holding the lock exclusively, and how many times over.
        self._owner: int | None = None
        self._depth = 0
        #: Threads waiting to hold it exclusively.
        self._waiting = 0
        self._updating: set[int] = set()
        #: Each bridge's turn, with the number of updates holding or awaiting it.
        self._bridges: dict[str, tuple[threading.Lock, int]] = {}

    @contextlib.contextmanager
    def exclusive(self) -> Iterator[None]:
        """Hold off every update: wait for those under way, and start none meanwhile."""
        me = threading.get_ident()
        with self._changed:
            if me in self._updating:
                raise RuntimeError("a network guard update cannot take the guard exclusively")
            if self._owner != me:
                self._waiting += 1
                try:
                    self._changed.wait_for(lambda: self._owner is None and not self._updating)
                finally:
                    # Should the wait raise, the updates it held back may start.
                    self._waiting -= 1
                    self._changed.notify_all()
                self._owner = me
            self._depth += 1
        try:
            yield
        finally:
            with self._changed:
                self._depth -= 1
                if not self._depth:
                    self._owner = None
                    self._changed.notify_all()

    @contextlib.contextmanager
    def bridge(self, name: str) -> Iterator[None]:
        """Update one bridge: after its earlier updates, beside other bridges' updates."""
        me = threading.get_ident()
        with self._changed:
            if self._owner == me or me in self._updating:
                raise RuntimeError("a network guard update cannot run inside another guard step")
            turn, users = self._bridges.get(name, (threading.Lock(), 0))
            self._bridges[name] = (turn, users + 1)
        try:
            # The bridge's turn first, so an install does not wait for an update queued behind
            # another of its bridge.
            with turn:
                with self._changed:
                    self._changed.wait_for(lambda: self._owner is None and not self._waiting)
                    self._updating.add(me)
                try:
                    yield
                finally:
                    with self._changed:
                        self._updating.discard(me)
                        if not self._updating:
                            self._changed.notify_all()
        finally:
            with self._changed:
                turn, users = self._bridges[name]
                if users > 1:
                    self._bridges[name] = (turn, users - 1)
                else:
                    del self._bridges[name]


def _run(
    argv: list[str], stdin: str | None, timeout: float | None = None
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=_HELPER_TIMEOUT_S if timeout is None else timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise NetworkGuardError(f"network guard helper could not run: {exc}") from exc


def _element_value(element: Any) -> Any:
    return element.get("elem", {}).get("val", element) if isinstance(element, dict) else element


def _networks(elements: list[Any]) -> list[ipaddress.IPv4Network]:
    """Read an interval set's elements as networks, however nft prints them."""
    found: list[ipaddress.IPv4Network] = []
    for element in elements:
        value = _element_value(element)
        if isinstance(value, str):
            found.append(ipaddress.IPv4Network(value))
        elif isinstance(value, dict) and "prefix" in value:
            prefix = value["prefix"]
            found.append(ipaddress.IPv4Network(f"{prefix['addr']}/{prefix['len']}"))
        elif isinstance(value, dict) and "range" in value:
            first, last = (ipaddress.IPv4Address(bound) for bound in value["range"])
            found.extend(ipaddress.summarize_address_range(first, last))
        else:
            raise NetworkGuardError(f"unreadable interval set element: {element!r}")
    return list(ipaddress.collapse_addresses(found))


def _relay_elements(elements: list[Any]) -> set[tuple[str, str, int]]:
    found: set[tuple[str, str, int]] = set()
    for element in elements:
        value = _element_value(element)
        parts = value.get("concat") if isinstance(value, dict) else None
        if not isinstance(parts, list) or len(parts) != 3:
            raise NetworkGuardError(f"unreadable relay set element: {element!r}")
        bridge, address, port = parts
        found.add((str(bridge), str(address), int(port)))
    return found


def _set_elements_in(listing: list[Any], name: str) -> list[Any]:
    """One set's elements in a ``list table`` listing; none if it holds none."""
    for item in listing:
        found = item.get("set") if isinstance(item, dict) else None
        if isinstance(found, dict) and found.get("name") == name:
            raw = found.get("elem") or []
            return raw if isinstance(raw, list) else [raw]
    return []


def _held_in(
    listings: dict[str, list[Any]], families: tuple[str, ...], name: str
) -> dict[str, frozenset[tuple[str, int]]]:
    """The ``address . port`` elements each bridge holds in set ``name`` of every family."""
    per_family: list[dict[str, set[tuple[str, int]]]] = []
    for family in families:
        found: dict[str, set[tuple[str, int]]] = {}
        for bridge, address, port in _relay_elements(_set_elements_in(listings[family], name)):
            found.setdefault(bridge, set()).add((address, port))
        per_family.append(found)
    bridges = set.intersection(*(set(found) for found in per_family))
    return {
        bridge: frozenset(set.intersection(*(found[bridge] for found in per_family)))
        for bridge in bridges
    }


def _read_exceptions(tables: list[list[Any]]) -> HeldExceptions | None:
    """What ``list table`` listings of :data:`RELAY_FAMILIES`, in order, show each bridge holding.

    ``None`` when an element cannot be read: nothing is concluded from it.
    """
    try:
        listings = dict(zip(RELAY_FAMILIES, tables, strict=True))
        return HeldExceptions(
            relays=_held_in(listings, RELAY_FAMILIES, "relays"),
            ssh_targets=_held_in(listings, SSH_TARGET_FAMILIES, SSH_TARGETS_SET),
        )
    except (NetworkGuardError, TypeError, ValueError, AttributeError, KeyError):
        return None


def _verify_family_chains(
    family: str,
    table: str,
    listing: list[Any],
    *,
    expected_rules: dict[tuple[str, str], int],
    expected_hooks: dict[tuple[str, str], str],
) -> None:
    """Refuse one family's table unless each rendered chain has its rule count and hook."""
    chains = {
        item["chain"]["name"]: item["chain"]
        for item in listing
        if isinstance(item, dict) and "chain" in item
    }
    rules: dict[str, int] = {}
    for item in listing:
        if isinstance(item, dict) and "rule" in item:
            rules[item["rule"]["chain"]] = rules.get(item["rule"]["chain"], 0) + 1
    for (rule_family, chain), count in expected_rules.items():
        if rule_family != family:
            continue
        if chain not in chains:
            raise NetworkGuardError(f"{family} {table} is missing chain {chain!r}")
        if rules.get(chain, 0) != count:
            raise NetworkGuardError(
                f"{family} {table} chain {chain!r} holds {rules.get(chain, 0)} rules, "
                f"expected {count}"
            )
    for (hook_family, chain), hook in expected_hooks.items():
        if hook_family != family:
            continue
        observed = chains.get(chain) or {}
        if observed.get("hook") != hook or observed.get("policy") != "accept":
            raise NetworkGuardError(f"{family} {table} chain {chain!r} is not hooked on {hook!r}")


class HostNetworkGuard:
    """This deployment's rules on this host, through the trusted helper."""

    def __init__(
        self,
        network: SandboxNetwork,
        *,
        docker_binary: str = "docker",
        helper_image: str | None = None,
        run: Runner | None = None,
        spawn: Spawn | None = None,
        remove: Remove | None = None,
    ) -> None:
        self.network = network
        self.docker_binary = docker_binary
        self._helper_image = helper_image
        self._run = run or _run
        #: Only for a process that outlives its steps.
        self._long_lived = (
            LongLivedHelper(
                spawn,
                remove or functools.partial(network_guard_helper.remove_helper, docker_binary),
                name_prefix=f"{network.table}-helper",
            )
            if spawn is not None
            else None
        )
        #: Held across every helper run and the record kept of it, so kernel writes and what this
        #: guard remembers of them never interleave.
        self._lock = _HelperLock()
        #: Guards the four records below. Never held across a helper, so a check that a fresh record
        #: answers waits for no bridge's helper run. Taken after ``_lock`` when both are needed,
        #: never before.
        self._state = threading.Lock()
        #: Held while the helpers' image is looked up, so concurrent updates inspect it once.
        self._image_lock = threading.Lock()
        self._verified_at: float | None = None
        self._held: dict[str, _HeldRelays] = {}
        #: The SSH exceptions last written for each bridge and Docker network: what a running group
        #: gets back when a reinstalled table lost them, so a failed check does not forget it.
        self._ssh_written: dict[str, tuple[str, frozenset[tuple[str, int]]]] = {}
        #: The relay exceptions last written for each bridge: what says that a read-back lost one.
        self._relays_written: dict[str, frozenset[tuple[str, int]]] = {}

    def ensure(self, *, max_age_s: float = GUARD_RECHECK_S) -> HeldExceptions | None:
        """Install (idempotently) and verify, at most once per ``max_age_s``.

        Returns what the read-back showed each bridge holding, or ``None`` when the last
        verification still stood and nothing was read.
        """
        with self._state:
            if self._verified_within(max_age_s):
                return None
        with self._lock.exclusive():
            with self._state:
                if self._verified_within(max_age_s):
                    return None
                self._verified_at = None
                # Remembered exceptions survive only if the read-back shows them still held.
                held, self._held = self._held, {}
            rendered = render_ruleset(self.network)
            read_at = time.monotonic()
            listings = self._batch(
                [*self._verification_reads(), ["list", "tables", "inet"]], install=rendered
            )["listings"]
            self._verify(rendered, listings=listings[:-1])
            self._refuse_overlapping_pools(listing=listings[-1])
            self._refuse_overlapping_routes()
            with self._state:
                self._held = held
                self._observe_relays(listings[: len(RELAY_FAMILIES)], read_at=read_at)
                self._verified_at = time.monotonic()
            return _read_exceptions(listings[: len(RELAY_FAMILIES)])

    def _verified_within(self, max_age_s: float) -> bool:
        """Whether the last verification is younger than ``max_age_s``; ``_state`` held."""
        return self._verified_at is not None and time.monotonic() - self._verified_at < max_age_s

    def recheck(self, *, renew_after_s: float = GUARD_RENEW_S) -> HeldExceptions | None:
        """Read this deployment's tables from the kernel now, and repair them if changed.

        A flush of the host's ruleset would leave running groups without their table until the next
        :meth:`ensure`, so the sweep calls this on every pass. A difference, a failed read or a
        verification ``renew_after_s`` old costs the full :meth:`ensure`, which raises when the
        rules still cannot be shown; that stops the running groups.

        An activation's own read-back passes :data:`GUARD_RECHECK_S`: it needs the kernel read, and
        renewing is the sweep's to do. Returns what the read-back showed each bridge holding: a
        reinstalled table holds none of the running groups' exceptions.
        """
        with self._state:
            verified_at = self._verified_at
        if verified_at is None:
            # An install under way clears the verification until its read-back: wait for it.
            with self._lock.exclusive(), self._state:
                verified_at = self._verified_at
        if verified_at is not None and time.monotonic() - verified_at < renew_after_s:
            try:
                read_at = time.monotonic()
                listings = self._list_many(self._verification_reads())
                self._verify(render_ruleset(self.network), listings=listings)
                with self._lock.exclusive(), self._state:
                    self._observe_relays(listings[: len(RELAY_FAMILIES)], read_at=read_at)
                return _read_exceptions(listings[: len(RELAY_FAMILIES)])
            except NetworkGuardError as exc:
                # Activations stop trusting the rules now, not once the invalidation below gets the
                # lock.
                with self._state:
                    self._verified_at = None
                    self._held = {}
                logger.warning(
                    "network_guard_rules_changed",
                    extra={
                        "event": "network_guard_rules_changed",
                        "table": self.network.table,
                        "detail": str(exc)[:300],
                    },
                )
                self.invalidate()
        return self.ensure(max_age_s=renew_after_s)

    def invalidate(self) -> None:
        """Forget the last verification, so the next activation reads the kernel."""
        with self._lock.exclusive(), self._state:
            self._verified_at = None
            self._held = {}

    def warm(self) -> None:
        """Start the long-lived helper ahead of a step an activation is about to take.

        Never for the sweep: a host with nothing running keeps no helper. A new bridge's relay
        update would otherwise wait for the helper's container to start. Never raises and never
        waits.
        """
        if self._long_lived is None:
            return
        try:
            command = self._command("python3", ["-c", _NFT_SERVE], interactive=True)
            self._long_lived.warm(command)
        except Exception as exc:
            logger.warning(
                "network_guard_helper_not_warmed",
                extra={
                    "event": "network_guard_helper_not_warmed",
                    "table": self.network.table,
                    "detail": str(exc)[:300],
                },
            )

    def close(self) -> None:
        """Stop the long-lived helper; every later step runs on a disposable one."""
        if self._long_lived is not None:
            self._long_lived.close()

    def handover(self) -> dict[str, Any]:
        """This guard's verification, for the child a turn is handed to (:meth:`adopt`).

        Made again first once it is :data:`GUARD_RENEW_S` old, which leaves the child the rest of
        :data:`GUARD_RECHECK_S` to start in. A failed check is handed over as its reason, for the
        child to decline the turn with. This never raises: an exception would reach the host as an
        uncertain launch, and the turn would wait out its lease.
        """
        try:
            with self._lock.exclusive():
                self.ensure(max_age_s=GUARD_RENEW_S)
                with self._state:
                    verified_at = self._verified_at
                image = self._image()
        except Exception as exc:
            return {"error": str(exc) or type(exc).__name__}
        if verified_at is None:
            # The sweep can stop trusting the tables without the helper lock.
            return {"error": "the sandbox network rules changed while the turn was handed over"}
        return {"verified_at": verified_at, "helper_image": image}

    def adopt(self, verification: object) -> bool:
        """Hold the host service's verification (:meth:`handover`) as this guard's own.

        Trusted exactly as long as the host's guard trusts it: both read the same monotonic clock.
        Raises when it is missing, failed or malformed, and the child declines. Returns ``False``,
        holding nothing of it, when it is sound but too old: the child was slow to start, so it
        installs and reads back the rules itself.
        """
        if not isinstance(verification, dict):
            raise NetworkGuardError(
                "the host service handed this turn over without verifying the sandbox network rules"
            )
        if "error" in verification:
            raise NetworkGuardError(
                "the host service could not verify the sandbox network rules: "
                + str(verification["error"])[:_HANDED_REASON_MAX]
            )
        verified_at = verification.get("verified_at")
        image = verification.get("helper_image")
        now = time.monotonic()
        if (
            not isinstance(verified_at, float)
            or not math.isfinite(verified_at)
            or verified_at > now
            or not isinstance(image, str)
            or not image.startswith("sha256:")
        ):
            raise NetworkGuardError(
                "the host service handed over an unreadable verification of the sandbox "
                "network rules"
            )
        age = now - verified_at
        if age >= GUARD_RECHECK_S:
            logger.warning(
                "network_guard_verification_aged_out",
                extra={
                    "event": "network_guard_verification_aged_out",
                    "table": self.network.table,
                    "age_s": round(age, 1),
                    "detail": (
                        f"the host service verified the sandbox network rules {age:.0f}s ago "
                        f"and a turn trusts a verification for {GUARD_RECHECK_S:.0f}s; this "
                        "turn's child was slow to start, so it checks the rules itself"
                    ),
                },
            )
            return False
        with self._lock.exclusive():
            self._helper_image = self._helper_image or image
            with self._state:
                self._verified_at = float(verified_at)
                # Nothing this guard remembers was read back with that verification.
                self._held = {}
        return True

    def sync_relays(
        self,
        bridge: str,
        endpoints: set[tuple[str, int]],
        *,
        network_id: str | None = None,
    ) -> None:
        """Make one bridge's relay exceptions exactly ``endpoints``, in both tables.

        ``network_id`` names the bridge's Docker network. With it, an update this guard already made
        or saw held for that network within :data:`HELD_RELAYS_TRUST_S` is not made again.
        """
        self._require_own_bridge(bridge)
        wanted = frozenset((str(address), int(port)) for address, port in endpoints)
        with self._state:
            if self._relays_held(bridge, wanted, network_id):
                self._relays_written[bridge] = wanted
                return
        with self._lock.bridge(bridge):
            with self._state:
                if self._relays_held(bridge, wanted, network_id):
                    self._relays_written[bridge] = wanted
                    return
                self._held.pop(bridge, None)
                self._relays_written.pop(bridge, None)
            written_at = time.monotonic()
            self._batch(
                [],
                relays={
                    "table": self.network.table,
                    "families": list(RELAY_FAMILIES),
                    "bridge": bridge,
                    "wanted": sorted([address, port] for address, port in wanted),
                },
            )
            with self._state:
                self._relays_written[bridge] = wanted
                if network_id:
                    self._held[bridge] = _HeldRelays(network_id, wanted, written_at)

    def _relays_held(
        self, bridge: str, wanted: frozenset[tuple[str, int]], network_id: str | None
    ) -> bool:
        """Whether ``wanted`` is this network's update and recently confirmed; ``_state`` held."""
        held = self._held.get(bridge)
        now = time.monotonic()
        return bool(
            network_id
            and held is not None
            and held.network_id == network_id
            and held.endpoints == wanted
            # Never longer than the rules themselves are trusted, nor than the sweep keeps reading.
            and self._verified_at is not None
            and now - self._verified_at < GUARD_RECHECK_S
            and now - held.confirmed_at < HELD_RELAYS_TRUST_S
        )

    def sync_ssh_targets(
        self,
        bridge: str,
        endpoints: set[tuple[str, int]],
        *,
        network_id: str | None = None,
    ) -> None:
        """Make one bridge's SSH exceptions exactly ``endpoints``, always read from the kernel.

        With ``network_id``, the bridge's Docker network, a successful write is kept for
        :meth:`restore_ssh_targets`.
        """
        self._require_own_bridge(bridge)
        with self._lock.bridge(bridge):
            with self._state:
                self._ssh_written.pop(bridge, None)
            update = self._target_update(bridge, endpoints)
            self._batch([], ssh_targets=update)
            if network_id:
                with self._state:
                    self._ssh_written[bridge] = (
                        network_id,
                        frozenset((address, port) for address, port in update["wanted"]),
                    )

    def written_relays(self, bridge: str) -> frozenset[tuple[str, int]] | None:
        """The relay exceptions this guard last wrote for one bridge, if any."""
        with self._state:
            return self._relays_written.get(bridge)

    def written_ssh_targets(self, bridge: str) -> tuple[str, frozenset[tuple[str, int]]] | None:
        """The SSH exceptions this guard last wrote for one bridge, and for which network.

        After any update of that bridge under way, so never the gap between its two records.
        """
        with self._lock.bridge(bridge), self._state:
            return self._ssh_written.get(bridge)

    def restore_ssh_targets(self, bridge: str, *, network_id: str) -> None:
        """Write back the SSH exceptions this guard last wrote for this exact network.

        Only for that network: a bridge removed and created again keeps its name. The write is
        whatever is remembered when it runs, so an owner's change synced meanwhile is never undone.
        """
        self._require_own_bridge(bridge)
        with self._lock.bridge(bridge):
            with self._state:
                written = self._ssh_written.get(bridge)
                if written is None:
                    return
                if written[0] != network_id:
                    del self._ssh_written[bridge]
                    return
            self._batch([], ssh_targets=self._target_update(bridge, set(written[1])))

    def release_bridge(self, bridge: str) -> None:
        """Drop every exception a removed bridge had, relays and SSH alike."""
        self._require_own_bridge(bridge)
        with self._lock.bridge(bridge):
            with self._state:
                self._held.pop(bridge, None)
                self._relays_written.pop(bridge, None)
                self._ssh_written.pop(bridge, None)
            self._batch(
                [],
                relays={
                    "table": self.network.table,
                    "families": list(RELAY_FAMILIES),
                    "bridge": bridge,
                    "wanted": [],
                },
                ssh_targets=self._target_update(bridge, set()),
            )

    def ssh_target_endpoints(self, bridge: str) -> set[tuple[str, int]]:
        """The SSH exceptions the kernel currently holds for one bridge."""
        table = self.network.table
        with self._lock.exclusive():
            (listing,) = self._list_many([["list", "set", "inet", table, SSH_TARGETS_SET]])
        elements = _relay_elements(self._set_elements(listing, "inet", table, SSH_TARGETS_SET))
        return {(address, port) for owner, address, port in elements if owner == bridge}

    def _require_own_bridge(self, bridge: str) -> None:
        if not bridge.startswith(self.network.interface_prefix):
            raise NetworkGuardError(f"{bridge!r} is not one of this deployment's bridges")

    def _target_update(self, bridge: str, endpoints: set[tuple[str, int]]) -> dict[str, Any]:
        wanted: set[tuple[str, int]] = set()
        for address, port in endpoints:
            try:
                parsed = ipaddress.IPv4Address(address)
            except ValueError as exc:
                raise NetworkGuardError(f"SSH target {address!r} is not an IPv4 address") from exc
            if not 0 < int(port) < 65536:
                raise NetworkGuardError(f"SSH target port {port!r} is out of range")
            wanted.add((str(parsed), int(port)))
        return {
            "table": self.network.table,
            "families": list(SSH_TARGET_FAMILIES),
            "bridge": bridge,
            "wanted": sorted([address, port] for address, port in wanted),
        }

    def relay_endpoints(self, bridge: str) -> set[tuple[str, int]]:
        """The exceptions both tables currently hold for one bridge."""
        table = self.network.table
        with self._lock.exclusive():
            listings = self._list_many(
                [["list", "set", family, table, "relays"] for family in RELAY_FAMILIES]
            )
        held = [
            {
                (address, port)
                for owner, address, port in _relay_elements(
                    self._set_elements(listing, family, table, "relays")
                )
                if owner == bridge
            }
            for family, listing in zip(RELAY_FAMILIES, listings, strict=True)
        ]
        return set.intersection(*held)

    def _verification_reads(self) -> list[list[str]]:
        table = self.network.table
        return [
            *(["list", "table", family, table] for family in RELAY_FAMILIES),
            ["list", "set", "inet", table, "protected4"],
            ["list", "set", "inet", table, "pool4"],
        ]

    def _verify(self, rendered: str, *, listings: list[list[Any]]) -> None:
        table = self.network.table
        expected_rules: dict[tuple[str, str], int] = {}
        expected_hooks: dict[tuple[str, str], str] = {}
        for line in rendered.splitlines():
            if match := _RULE.match(line):
                family, _, chain = match.groups()
                expected_rules[(family, chain)] = expected_rules.get((family, chain), 0) + 1
            if match := _BASE_CHAIN.match(line):
                family, _, chain, hook = match.groups()
                expected_hooks[(family, chain)] = hook

        for family, listing in zip(RELAY_FAMILIES, listings[:-2], strict=True):
            _verify_family_chains(
                family, table, listing, expected_rules=expected_rules, expected_hooks=expected_hooks
            )

        protected = _networks(self._set_elements(listings[-2], "inet", table, "protected4"))
        if protected != list(ipaddress.collapse_addresses(self.network.protected)):
            raise NetworkGuardError(f"inet {table} protects {protected}, not the configured set")
        pool = _networks(self._set_elements(listings[-1], "inet", table, "pool4"))
        if pool != [self.network.pool]:
            raise NetworkGuardError(f"inet {table} registers pool {pool}, not {self.network.pool}")

    def _refuse_overlapping_pools(self, *, listing: list[Any]) -> None:
        """Refuse to run beside an earlier deployment whose pool overlaps ours.

        Earlier is the table the kernel created first (a lower handle). Only the later one refuses,
        so a neighbour started with a copied pool cannot take a working deployment down.
        """
        own = self.network.table
        tables: dict[str, int] = {}
        for item in listing:
            table = item.get("table") if isinstance(item, dict) else None
            if isinstance(table, dict) and str(table.get("name", "")).startswith(TABLE_PREFIX):
                tables[str(table["name"])] = int(table.get("handle", 0))
        if own not in tables:
            raise NetworkGuardError(f"inet {own} disappeared while it was being checked")
        earlier = [name for name, handle in tables.items() if name != own and handle <= tables[own]]
        listings = self._list_many([["list", "set", "inet", name, "pool4"] for name in earlier])
        for name, listing in zip(earlier, listings, strict=True):
            for neighbour in _networks(self._set_elements(listing, "inet", name, "pool4")):
                if neighbour.overlaps(self.network.pool):
                    raise NetworkGuardError(
                        f"this deployment's pool {self.network.pool} overlaps {neighbour}, "
                        f"registered earlier by {name} on this host; give each deployment "
                        "its own AGENT_EGRESS_CHAT_NETWORK_POOL"
                    )

    def _refuse_overlapping_routes(self) -> None:
        """Refuse a pool that shares addresses with a network the host routes.

        Docker checks an explicit subnet against other Docker networks only; a group bridge inside a
        LAN or VPN route would draw the host's traffic for those addresses into a sandbox bridge.
        The default route, and catch-alls wider than a /8 such as a full-tunnel VPN's two /1 halves,
        claim no particular network; this deployment's own bridges are its pool at work.
        """
        pool = self.network.pool
        for route in self._host_routes():
            destination = str(route.get("dst") or "")
            if not destination or destination == "default":
                continue
            try:
                network = ipaddress.IPv4Network(destination, strict=False)
            except ValueError:
                continue
            device = str(route.get("dev") or "")
            if network.prefixlen < 8 or device.startswith(self.network.interface_prefix):
                continue
            if network.overlaps(pool):
                where = f"on {device}" if device else f"({route.get('type') or 'route'})"
                raise NetworkGuardError(
                    f"this deployment's pool {pool} overlaps the host route {network} "
                    f"{where}; a group bridge there would take the host's traffic for those "
                    "addresses. Give AGENT_EGRESS_CHAT_NETWORK_POOL a range no host network uses"
                )

    def _host_routes(self) -> list[dict[str, Any]]:
        """Every IPv4 route the host has, in every table; reading needs no privilege."""
        result = self._helper("ip", ["-4", "-j", "route", "show", "table", "all"], net_admin=False)
        try:
            routes = json.loads(result.stdout or "[]")
        except json.JSONDecodeError as exc:
            raise NetworkGuardError("ip returned an unreadable route listing") from exc
        if not isinstance(routes, list):
            raise NetworkGuardError("ip returned an unexpected route listing")
        return [route for route in routes if isinstance(route, dict)]

    @staticmethod
    def _set_elements(listing: list[Any], family: str, table: str, name: str) -> list[Any]:
        for item in listing:
            if isinstance(item, dict) and "set" in item:
                elements = item["set"].get("elem") or []
                return elements if isinstance(elements, list) else [elements]
        raise NetworkGuardError(f"{family} {table} has no set {name!r}")

    def _observe_relays(self, tables: list[list[Any]], *, read_at: float) -> None:
        """Confirm or forget remembered exceptions against one read-back begun at ``read_at``.

        One is confirmed only when every table holds exactly what was remembered for its bridge.
        Anything unreadable forgets everything, so the next update reads the kernel. The caller
        holds ``_lock`` exclusively, and ``_state``.
        """
        try:
            per_family = [
                _relay_elements(_set_elements_in(listing, "relays")) for listing in tables
            ]
        except (NetworkGuardError, TypeError, ValueError, AttributeError):
            self._held = {}
            return
        confirmed: dict[str, _HeldRelays] = {}
        for bridge, held in self._held.items():
            if per_family and all(
                {(address, port) for owner, address, port in elements if owner == bridge}
                == held.endpoints
                for elements in per_family
            ):
                confirmed[bridge] = _HeldRelays(held.network_id, held.endpoints, read_at)
        self._held = confirmed

    def _list_many(self, commands: list[list[str]]) -> list[list[Any]]:
        if not commands:
            return []
        return self._batch(commands)["listings"]

    def _batch(
        self,
        reads: list[list[str]],
        *,
        install: str | None = None,
        relays: dict[str, Any] | None = None,
        ssh_targets: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run one guard step (:data:`_NFT_BATCH`) within its minute.

        On the long-lived helper when it is free. A step it cannot take, and any doubt about its
        answer, goes to a disposable helper.
        """
        request: dict[str, Any] = {"reads": reads}
        if install is not None:
            request["install"] = install
        if relays is not None:
            request["relays"] = relays
        if ssh_targets is not None:
            request["ssh_targets"] = ssh_targets
        stdin = json.dumps(request)

        def read(result: subprocess.CompletedProcess[str]) -> dict[str, Any]:
            return self._read_batch(
                result, len(reads), relays=relays is not None, ssh_targets=ssh_targets is not None
            )

        if self._long_lived is None:
            return read(self._helper("python3", ["-c", _NFT_BATCH], stdin=stdin, label="nft"))
        # The minute starts once the image is known: looking it up is not the helper's time.
        command = self._command("python3", ["-c", _NFT_SERVE], interactive=True)
        deadline = time.monotonic() + _HELPER_TIMEOUT_S
        try:
            served = self._long_lived.run(command, stdin, deadline=deadline, accept=read)
        except HelperStuck as exc:
            raise NetworkGuardError(f"network guard helper could not run: {exc}") from exc
        if served is not None:
            return served
        left = deadline - time.monotonic()
        if left <= 0:
            raise NetworkGuardError("network guard helper could not run: no time was left")
        return read(
            self._helper("python3", ["-c", _NFT_BATCH], stdin=stdin, label="nft", timeout=left)
        )

    @staticmethod
    def _read_batch(
        result: subprocess.CompletedProcess[str], reads: int, *, relays: bool, ssh_targets: bool
    ) -> dict[str, Any]:
        """A step's answer with its listings unwrapped; raises unless it answers what was asked."""
        try:
            answer = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise NetworkGuardError("nft returned unreadable JSON") from exc
        payloads = answer.get("listings") if isinstance(answer, dict) else None
        if not isinstance(payloads, list) or len(payloads) != reads:
            raise NetworkGuardError("nft returned an unexpected listing")
        listings: list[list[Any]] = []
        for payload in payloads:
            items = payload.get("nftables") if isinstance(payload, dict) else None
            if not isinstance(items, list):
                raise NetworkGuardError("nft returned an unexpected listing")
            listings.append(items)
        if relays and not isinstance(answer.get("relay_update"), str):
            raise NetworkGuardError("nft returned no relay update")
        if ssh_targets and not isinstance(answer.get("ssh_update"), str):
            raise NetworkGuardError("nft returned no SSH target update")
        return {**answer, "listings": listings}

    def _helper(
        self,
        entrypoint: str,
        args: list[str],
        *,
        stdin: str | None = None,
        net_admin: bool = True,
        label: str | None = None,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess[str]:
        command = self._command(
            entrypoint, args, interactive=stdin is not None, net_admin=net_admin
        )
        if timeout is None:
            result = self._run(command, stdin)
        else:
            result = self._run(command, stdin, timeout=timeout)
        if result.returncode != 0:
            raise NetworkGuardError(
                f"{label or ' '.join([entrypoint, *args[:4]])} failed: "
                + (result.stderr or result.stdout).strip()[:400]
            )
        return result

    def _command(
        self, entrypoint: str, args: list[str], *, interactive: bool, net_admin: bool = True
    ) -> list[str]:
        """A helper's ``docker run`` command line, disposable and long-lived alike."""
        return [
            self.docker_binary,
            "run",
            "--rm",
            *(["--interactive"] if interactive else []),
            "--pull",
            "never",
            # Never a VM, whatever the daemon's default runtime is: the rules would land in a guest.
            "--network",
            "host",
            "--runtime",
            "runc",
            "--cap-drop",
            "ALL",
            *(["--cap-add", "NET_ADMIN"] if net_admin else []),
            "--security-opt",
            "no-new-privileges",
            "--read-only",
            "--user",
            "0:0",
            "--entrypoint",
            entrypoint,
            self._image(),
            *args,
        ]

    def _image(self) -> str:
        """This process's own image: the same trusted build runs the helper."""
        if self._helper_image:
            return self._helper_image
        with self._image_lock:
            if self._helper_image:
                return self._helper_image
            container = os.environ.get("HOSTNAME", "")
            inspected = self._run(
                [self.docker_binary, "container", "inspect", "--format", "{{.Image}}", container],
                None,
            )
            image = inspected.stdout.strip()
            if inspected.returncode != 0 or not image.startswith("sha256:"):
                raise NetworkGuardError(
                    "the network guard runs its helper from this container's own image, and "
                    f"could not inspect container {container!r}: "
                    + (inspected.stderr or inspected.stdout).strip()[:200]
                )
            self._helper_image = image
            return image
