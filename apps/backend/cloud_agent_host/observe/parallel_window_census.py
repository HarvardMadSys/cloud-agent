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


def _take(censuses: list[DueCensus]) -> set[str]:
    taken = set()
    for window, sampler, sequence in censuses:
        with contextlib.suppress(Exception):
            if sampler.sample(window, sequence):
                taken.add(window.measurement_id)
    return taken


def take_censuses(by_container: list[list[DueCensus]]) -> set[str]:
    """Take every due census and return once all have answered: later checkpoints fold them in.

    The answer names the measurements whose census was taken.
    """
    if len(by_container) <= 1:
        return {taken for censuses in by_container for taken in _take(censuses)}
    with ThreadPoolExecutor(
        max_workers=min(len(by_container), MAX_PARALLEL_CENSUS_CONTAINERS),
        thread_name_prefix="shared-member-window-census",
    ) as pool:
        answers = [pool.submit(_take, censuses) for censuses in by_container]
    return {taken for answer in answers for taken in answer.result()}
