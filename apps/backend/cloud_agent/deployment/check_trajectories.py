"""Compare each attempt's log with the events and reports that it was made of.

    python -m cloud_agent.deployment.check_trajectories

It changes nothing. Of a log that differs it names the attempt, the spans and their fields, and none
of what they say. The status is 1 if one differs or is still to be made: the events must not be
deleted then.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

import asyncpg

from cloud_agent.storage.assembly import Storage

ENV_DATABASE_URL = "AGENT_DATABASE_URL"
#: Lines about one attempt. One wrong rule can change every span of it.
_MOST_LINES = 5


async def check(store: Storage, *, after: int = 0) -> bool:
    """Print what differs, then the sums. Whether every log says what its events say."""
    same = missing = different = 0
    async for log in store.trajectory_check.check_logs(after=after):
        if not log.whole:
            missing += 1
            print(f"attempt {log.attempt_id}: its log is still to be made")
        elif log.differences:
            different += 1
            for line in log.differences[:_MOST_LINES]:
                print(f"attempt {log.attempt_id}: {line}")
            if (rest := len(log.differences) - _MOST_LINES) > 0:
                print(f"attempt {log.attempt_id}: {rest} more")
        else:
            same += 1
    print(f"the same: {same}, different: {different}, still to be made: {missing}")
    return not missing and not different


async def _check_database(dsn: str, *, after: int) -> bool:
    async with asyncpg.create_pool(dsn, min_size=2, max_size=2) as pool:
        return await check(Storage(pool), after=after)


def main() -> None:
    """Check the logs of the database that ``AGENT_DATABASE_URL`` names."""
    parser = argparse.ArgumentParser(description="Compare each attempt's log with its events.")
    parser.add_argument(
        "--after", type=int, default=0, help="Leave out the attempts up to this id", metavar="ID"
    )
    args = parser.parse_args()
    dsn = os.environ.get(ENV_DATABASE_URL)
    if not dsn:
        sys.exit(f"{ENV_DATABASE_URL} must be set.")
    if not asyncio.run(_check_database(dsn, after=args.after)):
        sys.exit(1)


if __name__ == "__main__":
    main()
