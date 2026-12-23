"""The host runner's command line.

Without ``--turn`` it runs the host service (:mod:`cloud_agent_host.service.host_service`);
with it, one turn's child process (:mod:`cloud_agent_host.turn.turn_child`).

The runner stays outside the chat container. Only the member's model credential, its
residency's MCP credential and a GitHub relay placeholder enter the sandbox; the
read-only clone token, the owner's GitHub token and every worker or service
credential stay outside. The agent pushes through the GitHub relay; the runner never does.
"""

from __future__ import annotations

import argparse
import os
import socket
import sys

from cloud_agent_host.logging_utils import configure_process_logging
from cloud_agent_host.service.attempt_lease import _UNRENEWABLE_LEASE_S
from cloud_agent_host.service.host_service import run_forever
from cloud_agent_host.service.local_settings import (
    DEFAULT_LEASE_TTL_S,
    host_setting,
)
from cloud_agent_host.turn.turn_child import _serve_turn


def _lease_ttl_arg(raw: str) -> float:
    """Parse ``--lease-ttl``, refusing a lease that expires before its next renewal."""
    try:
        ttl = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not a number: {raw!r}") from exc
    if not ttl > _UNRENEWABLE_LEASE_S:
        raise argparse.ArgumentTypeError(
            f"{raw!r} is not longer than {_UNRENEWABLE_LEASE_S:g} seconds, one heartbeat "
            "interval plus one request timeout: such a lease expires before it is renewed"
        )
    return ttl


def _env_lease_ttl() -> float:
    """Read ``AGENT_LEASE_TTL``, keeping the default for a value no lease can use."""
    raw = os.environ.get("AGENT_LEASE_TTL")
    if not raw:
        return DEFAULT_LEASE_TTL_S
    try:
        return _lease_ttl_arg(raw)
    except argparse.ArgumentTypeError as exc:
        print(f"ignoring AGENT_LEASE_TTL: {exc}", file=sys.stderr)
        return DEFAULT_LEASE_TTL_S


def default_worker_id() -> str:
    """Name this runner, distinctly from replicas that share its ``AGENT_WORKER_ID``.

    For operators only: fencing is on ``(attempt_id, lease_generation)``.
    """
    base = (os.environ.get("AGENT_WORKER_ID") or "runner").strip() or "runner"
    host = socket.gethostname().strip()
    return f"{base}-{host}" if host and not base.endswith(host) else base


def default_runner_host() -> str | None:
    """The machine this runner sits on, for the host pool; explicit configuration only.

    A container's hostname is its id, so every restart would add another "host".
    """
    return (os.environ.get("AGENT_RUNNER_HOST") or "").strip() or None


def build_parser() -> argparse.ArgumentParser:
    """Build the runner CLI parser."""
    parser = argparse.ArgumentParser(description="Run queued agent jobs.")
    parser.add_argument(
        "--base-url",
        default=os.environ.get("AGENT_CONTROL_PLANE_URL", ""),
        help="Control plane: claim, heartbeat, events, lifecycle, terminals.",
    )
    parser.add_argument("--worker-id", default=default_worker_id())
    parser.add_argument(
        "--host",
        default=default_runner_host(),
        help=(
            "Machine this runner sits on (AGENT_RUNNER_HOST). Shared by every "
            "replica here; joins the pool an admin can switch between."
        ),
    )
    parser.add_argument("--lease-ttl", type=_lease_ttl_arg, default=_env_lease_ttl())
    parser.add_argument(
        "--agent-timeout", type=float, default=host_setting("agent_timeout_s", None)
    )
    # Not operator flags: the host service starts each turn's child with these.
    parser.add_argument("--turn", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--handover-fd", type=int, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--spare", action="store_true", help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the host service, or one turn's child process."""
    parser = build_parser()
    args = parser.parse_args(argv)

    configure_process_logging()

    if not args.base_url:
        parser.error("AGENT_CONTROL_PLANE_URL is required")

    if args.turn:
        if args.handover_fd is None:
            parser.error("--turn requires --handover-fd; the host service supplies both")
        return _serve_turn(
            handover_fd=args.handover_fd,
            base_url=args.base_url,
            worker_id=args.worker_id,
            lease_ttl=args.lease_ttl,
            agent_timeout_s=args.agent_timeout,
            host=args.host,
            spare=args.spare,
        )
    if args.spare:
        parser.error("--spare is a turn process's flag; the host service supplies it with --turn")
    return run_forever(
        base_url=args.base_url,
        worker_id=args.worker_id,
        lease_ttl=args.lease_ttl,
        agent_timeout_s=args.agent_timeout,
        host=args.host,
    )


if __name__ == "__main__":
    raise SystemExit(main())
