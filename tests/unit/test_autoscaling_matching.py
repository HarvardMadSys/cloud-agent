"""Exact compatibility matching behind CloudLab autoscaling pressure."""

from cloud_agent.domain.execution_profiles import KATA_RUNTIME
from cloud_agent.storage.repositories.host_pool.autoscaling import _maximum_compatible_jobs

TRUSTED = "trusted-v1"
KATA = "untrusted-kata-v1"


def test_maximum_matching_does_not_waste_the_flexible_slot() -> None:
    # A greedy pass that gives the Kata slot to the trusted turn strands the Kata one.
    jobs = [TRUSTED, KATA]
    hosts = [(KATA_RUNTIME, 1), ("runc", 1)]

    assert _maximum_compatible_jobs(jobs, hosts) == 2


def test_matching_respects_capacity_and_execution_profile() -> None:
    jobs = [KATA, KATA]

    assert _maximum_compatible_jobs(jobs, [("runc", 2)]) == 0
    assert _maximum_compatible_jobs(jobs, [(None, 2)]) == 0
    assert _maximum_compatible_jobs(jobs, [(KATA_RUNTIME, 1)]) == 1
    assert _maximum_compatible_jobs([TRUSTED, TRUSTED], [("runc", 1), (KATA_RUNTIME, 1)]) == 2
