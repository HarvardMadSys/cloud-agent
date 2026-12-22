"""How the runner process stops: on SIGTERM after its job, or never on its own once refused."""

from __future__ import annotations

import contextlib
import signal
import sys
import threading

#: Set by SIGTERM, which a container being replaced gets on every deployment.
STOPPING = threading.Event()


def drain_on_sigterm() -> None:
    """Finish the job in hand on SIGTERM, then exit; SIGINT still stops now."""

    def handler(signum: int, frame: object) -> None:
        STOPPING.set()
        print(
            "agent runner: SIGTERM received; finishing the current job, then exiting",
            file=sys.stderr,
            flush=True,
        )

    # Only the main thread may install one.
    with contextlib.suppress(ValueError):
        signal.signal(signal.SIGTERM, handler)


def stay_down() -> None:
    """Wait, doing nothing, until this refused host's container is stopped.

    Exiting would hand it to its restart policy, and every start qualifies the
    machine again on a new self-test sandbox.
    """
    with contextlib.suppress(KeyboardInterrupt):
        while not STOPPING.wait(timeout=60):
            pass
