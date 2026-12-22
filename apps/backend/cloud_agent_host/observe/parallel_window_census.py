"""Take the member window censuses that are due, container by container.

Each guest's single observer handles window requests one at a time, so one container's censuses go
out in order; separate containers are sampled at once.
"""

from __future__ import annotations

import contextlib
from concurrent.futures import ThreadPoolExecutor

from cloud_agent_host.observe.member_resources import MemberWindowHandle, MemberWindowSampler

#: One census due, as it leaves the supervisor's lock: the handle, its sampler and its number.
DueCensus = tuple[MemberWindowHandle, MemberWindowSampler, int]

#: How many containers are sampled at once, so a busy host does not start a burst of Docker clients.
MAX_PARALLEL_CENSUS_CONTAINERS = 8


def _take(censuses: list[DueCensus]) -> None:
    for window, sampler, sequence in censuses:
        with contextlib.suppress(Exception):
            sampler.sample(window, sequence)


def take_censuses(by_container: list[list[DueCensus]]) -> None:
    """Take every due census and return once all have answered: later checkpoints fold them in."""
    if len(by_container) <= 1:
        for censuses in by_container:
            _take(censuses)
        return
    with ThreadPoolExecutor(
        max_workers=min(len(by_container), MAX_PARALLEL_CENSUS_CONTAINERS),
        thread_name_prefix="shared-member-window-census",
    ) as pool:
        for censuses in by_container:
            pool.submit(_take, censuses)
