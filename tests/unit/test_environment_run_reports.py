"""An environment run outlives reports that fail, and ends when its lease is refused or lost."""

from __future__ import annotations

import threading
from contextlib import contextmanager

import httpx
import pytest

from cloud_agent_host import environment_tests
from cloud_agent_shared.secret_redaction import SecretRedactor

_DOWN = httpx.ConnectError("the control plane restarts")


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(environment_tests, "_HEARTBEAT_INTERVAL_S", 0.0)
    monkeypatch.setattr(environment_tests, "_RETRY_S", 0.05)


@contextmanager
def _reporter(answer):
    """A run's reporter whose reports ``answer`` handles, by the number of the report."""
    sent: list[bytes] = []

    def respond(request: httpx.Request) -> httpx.Response:
        sent.append(request.content)
        result = answer(len(sent))
        if isinstance(result, Exception):
            raise result
        return httpx.Response(result, json={})

    with httpx.Client(
        transport=httpx.MockTransport(respond), base_url="http://control.test"
    ) as client:
        reporter = environment_tests._RunReporter(
            client,
            {"id": "run_1", "lease_generation": 1},
            redactor=SecretRedactor({}),
            image_digest=None,
            stop=threading.Event(),
        )
        try:
            yield reporter, sent
        finally:
            if reporter._beat.is_alive():
                reporter.end()


@pytest.mark.parametrize("failure", [_DOWN, httpx.ReadTimeout("slow"), 429, 500, 503])
def test_a_failed_heartbeat_leaves_a_run_whose_lease_holds(failure):
    renewed = threading.Event()

    def answer(number):
        if number == 4:
            renewed.set()
        return failure if number <= 2 else 200

    with _reporter(answer) as (reporter, _sent):
        reporter.start()
        assert renewed.wait(10)
        assert not reporter.cancelled.is_set()
        assert reporter._beat.is_alive()


@pytest.mark.parametrize("status", [401, 404, 409])
def test_a_refused_heartbeat_ends_the_run(status):
    with _reporter(lambda n: status) as (reporter, sent):
        reporter.start()
        assert reporter.cancelled.wait(5)
        reporter._beat.join(5)
        assert len(sent) == 1


def test_a_run_ends_once_its_lease_may_be_over(monkeypatch):
    monkeypatch.setattr(environment_tests, "_LEASE_HELD_S", 0.4)
    with _reporter(lambda n: _DOWN) as (reporter, sent):
        reporter.start()
        assert reporter.cancelled.wait(5)
        assert len(sent) > 1


@pytest.mark.parametrize("state", ["running", "succeeded"])
def test_a_step_goes_on_and_the_next_report_has_it(state):
    with _reporter(lambda n: _DOWN if n == 1 else 200) as (reporter, sent):
        reporter.step({"phase": "setup", "state": state, "output": "installed"})
        assert not reporter.cancelled.is_set()
        reporter.report()
        assert b"installed" in sent[1]


def test_the_outcome_is_sent_until_it_arrives():
    with _reporter(lambda n: 503 if n <= 2 else 200) as (reporter, sent):
        reporter.deliver("succeeded", cleanup_complete=True)
        assert len(sent) == 3


def test_a_closing_worker_sends_the_outcome_once():
    with _reporter(lambda n: 503) as (reporter, sent):
        reporter._stop.set()
        with pytest.raises(httpx.HTTPStatusError):
            reporter.deliver("cancelled", cleanup_complete=True)
        assert len(sent) == 1
