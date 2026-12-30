"""An environment run outlives reports that fail, and ends when its lease is refused or lost."""

from __future__ import annotations

import threading
from contextlib import contextmanager

import httpx
import pytest

from cloud_agent_host.service import environment_tests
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
    now = [100.0]
    monkeypatch.setattr(environment_tests.time, "monotonic", lambda: now[0])
    failed = threading.Event()

    def answer(_number):
        failed.set()
        return _DOWN

    with _reporter(answer) as (reporter, _sent):
        reporter.start()
        assert failed.wait(10)
        assert not reporter.cancelled.wait(0.5)
        now[0] += environment_tests._LEASE_HELD_S
        assert reporter.cancelled.wait(10)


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


def test_a_cancelled_run_gives_up_its_receipt_and_still_sends_its_outcome(monkeypatch):
    monkeypatch.setattr(environment_tests, "_RETRY_S", 60)
    with _reporter(lambda n: 503 if n == 1 else 200) as (reporter, sent):
        reporter.cancelled.set()
        with pytest.raises(httpx.HTTPStatusError):
            reporter.deliver(snapshot={"snapshot_id": "s"})
        assert len(sent) == 1

    monkeypatch.setattr(environment_tests, "_RETRY_S", 0.05)
    with _reporter(lambda n: 503 if n == 1 else 200) as (reporter, sent):
        reporter.cancelled.set()
        reporter.deliver("cancelled", cleanup_complete=True)
        assert len(sent) == 2


def test_a_receipt_that_only_fails_is_given_up_while_the_heartbeat_renews(monkeypatch):
    """The heartbeat reports between the tries, so the lease alone would never end them."""
    now = [100.0]
    monkeypatch.setattr(environment_tests.time, "monotonic", lambda: now[0])
    with _reporter(lambda n: 503) as (reporter, sent):

        def pass_time(_seconds):
            now[0] += 30
            reporter._renewed_at = now[0]
            return False

        monkeypatch.setattr(reporter.cancelled, "wait", pass_time)
        with pytest.raises(httpx.HTTPStatusError):
            reporter.deliver(snapshot={"snapshot_id": "s"})
        assert len(sent) == 4


def test_a_closing_worker_sends_the_outcome_once():
    with _reporter(lambda n: 503) as (reporter, sent):
        reporter._stop.set()
        with pytest.raises(httpx.HTTPStatusError):
            reporter.deliver("cancelled", cleanup_complete=True)
        assert len(sent) == 1
