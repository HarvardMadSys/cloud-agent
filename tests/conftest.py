"""Every test starts from CI's environment, whatever shell or earlier test ran first.

CI runs the tests with a umask of 022 and no sandbox CLI version in the
environment. A developer's shell or an enclosing agent can differ in both: a
restrictive umask changes the modes of the files tests create and check, and an
inherited ``CODEX_VERSION`` reads to the deploy scripts as an operator's
version pin. A test can differ too: one that runs a CLI's ``main()`` in-process
takes on whatever umask that CLI sets for itself, and keeps it for every later
test in the same worker.

A shell or a CI runner that was started with ``nohup`` ignores the hang-up
signal, and so does every process below it: the terminal tests, whose programs
end by that signal, then wait forever.

CI's resolver also answers at once that a made-up host name does not exist.
Many tests hand code a name such as ``sandbox_manager.test`` or ``control``
and let its connection fail; a developer's resolver can take many seconds to
give the same answer, and did: 15 seconds a lookup turned a three-minute
``make check`` into twenty. Such names fail here without a lookup.
"""

from __future__ import annotations

import ipaddress
import os
import signal
import socket
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.ports import held_ports

from cloud_agent.workers.stop_notice import STOP_NOTICE, StopNotice
from cloud_agent_shared import log_context

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Iterator

# RFC 6761 reserves these top-level names: no resolver anywhere answers them.
_RESERVED_SUFFIXES = ("test", "invalid", "example")

# The markers of the tiers that reach real servers, whose names stay real.
_NETWORK_MARKERS = ("external", "dbtest")

_DATABASE_TESTS = Path(__file__).parent / "integration"


def pytest_configure() -> None:
    """Give this process CI's values before collection.

    Code a test module runs at import then sees the same values as its tests.
    """
    os.umask(0o022)
    os.environ.pop("CODEX_VERSION", None)
    if signal.getsignal(signal.SIGHUP) == signal.SIG_IGN:
        # Not SIG_DFL: this process still outlives a hang-up, and a program it starts gets the
        # default action, as a handler does not pass to one.
        signal.signal(signal.SIGHUP, lambda _signum, _frame: None)


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(
    collector: pytest.Collector,
) -> Generator[None, pytest.CollectReport, pytest.CollectReport]:
    """Refuse a ``dbtest`` outside tests/integration, the only folder CI collects for that tier.

    While collecting, so that the tiers which leave the marker out refuse it too. They are the
    ones that collect every folder.
    """
    report = yield
    if not collector.path.is_relative_to(_DATABASE_TESTS) and any(
        isinstance(node, pytest.Item) and node.get_closest_marker("dbtest")
        for node in report.result
    ):
        report.outcome, report.result = "failed", []
        report.longrepr = f"{collector.nodeid}: a dbtest belongs in tests/integration"
    return report


@pytest.fixture(autouse=True)
def _ci_environment(request: pytest.FixtureRequest) -> Iterator[None]:
    """Give each test CI's values, and leave them for whatever runs next.

    The first fixture that asks for ``monkeypatch``. It asks for ``tmp_path`` before that, so
    a test's patches are undone before pytest removes its directory: one that replaces
    ``os.unlink`` would otherwise break the removal.
    """
    if "tmp_path" in request.fixturenames:
        request.getfixturevalue("tmp_path")
    monkeypatch: pytest.MonkeyPatch = request.getfixturevalue("monkeypatch")
    os.umask(0o022)
    monkeypatch.delenv("CODEX_VERSION", raising=False)
    yield
    # Restored rather than left as the test left it, so a test that changed it
    # cannot decide the modes the next module's fixtures create files with.
    os.umask(0o022)


@pytest.fixture(autouse=True)
def _an_unused_stop_notice() -> None:
    """Start each test in a process that was never told to stop.

    ``STOP_NOTICE`` is the process's own, and keeps the time it was given for the shutdown that
    follows. One given by an earlier test would leave a later test's shutdown no time to wait. The
    modules that use it hold the object itself, so it is made new in place.
    """
    vars(STOP_NOTICE).clear()
    vars(STOP_NOTICE).update(vars(StopNotice()))


@pytest.fixture(autouse=True)
def _a_process_that_serves_no_turn() -> None:
    """Start each test without the log ids that a turn's process gives itself for good.

    Without ``monkeypatch``, which :func:`_ci_environment` has to be the first to ask for.
    """
    log_context._process = {}


@pytest.fixture
def new_york() -> Iterator[None]:
    """This server's local time is New York's, not UTC.

    ``TZ`` is set and restored by hand, each followed by ``time.tzset()``:
    ``monkeypatch`` would restore it only after this fixture's teardown, too
    late for the ``tzset()`` there, and the process would keep New York's zone.
    """
    before = os.environ.get("TZ")
    os.environ["TZ"] = "America/New_York"
    time.tzset()
    yield
    if before is None:
        del os.environ["TZ"]
    else:
        os.environ["TZ"] = before
    time.tzset()


@pytest.fixture
def free_port() -> Iterator[Callable[[], int]]:
    """Ports kept for the servers this test starts; see `held_ports`."""
    with held_ports() as port:
        yield port


def never_resolves(host: str | bytes | None) -> bool:
    """Whether ``host`` is a name no resolver answers, CI's included.

    That is a name under a reserved top-level name, or a single label other
    than ``localhost``, which only a search domain could complete. Addresses,
    ``localhost`` and every other name are left to the real resolver.
    """
    if host is None:
        return False
    name = (host.decode("ascii", "replace") if isinstance(host, bytes) else host).lower()
    name = name.rstrip(".")
    if not name or name == "localhost" or ":" in name:
        return False
    try:
        ipaddress.ip_address(name)
    except ValueError:
        pass
    else:
        return False
    if "." not in name:
        return True
    return name.rsplit(".", 1)[1] in _RESERVED_SUFFIXES


@pytest.fixture(autouse=True)
def _ci_name_resolution(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail a name that never resolves as CI's resolver does: at once."""
    if any(request.node.get_closest_marker(marker) for marker in _NETWORK_MARKERS):
        return
    real_getaddrinfo = socket.getaddrinfo

    def getaddrinfo(host: str | bytes | None, *args: Any, **kwargs: Any) -> Any:
        if never_resolves(host):
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return real_getaddrinfo(host, *args, **kwargs)

    # asyncio's and anyio's lookups call this module attribute too.
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
