"""Joining the pool, staying in it, and being told to leave."""

from __future__ import annotations

import json
import pathlib
import re
import threading
import time
from typing import Any

import pytest

from cloud_agent.domain import host_pool
from cloud_agent.schemas.hosts import HostHeartbeatRequest
from cloud_agent_host import host_credential
from cloud_agent_host.service import enrollment
from cloud_agent_shared.shared_protocol import HOST_LAUNCH_ERROR_MAX_CHARS

#: What every heartbeat answer carries for the agent-version downloader.
_ANSWERED: dict[str, Any] = {
    "runtime_downloads": [],
    "runtime_registry_url": "",
    "sandbox_archive_settings": {"enabled": False},
}


class _Response:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


@pytest.fixture()
def credential_file(tmp_path, monkeypatch):
    path = tmp_path / "credential"
    monkeypatch.setenv(host_credential.ENV_CREDENTIAL_FILE, str(path))
    monkeypatch.delenv(enrollment.ENV_HOST_CREDENTIAL, raising=False)
    monkeypatch.delenv(enrollment.ENV_ENROLL_TOKEN, raising=False)
    return path


# ---------------------------------------------------------------------------
# Enrolling
# ---------------------------------------------------------------------------


def test_a_machine_with_no_credential_and_no_token_is_refused(credential_file, monkeypatch) -> None:
    """Every host runs in the pool, so a runner that cannot join it does not start."""

    def refuse(request, timeout=None):  # pragma: no cover - must not be called
        raise AssertionError("registered without an enrollment token")

    monkeypatch.setattr(enrollment.urllib.request, "urlopen", refuse)

    with pytest.raises(RuntimeError, match="requires an enrolled host identity"):
        enrollment.ensure_enrolled(base_url="http://cp", host="h1")

    assert not credential_file.exists()


def test_a_token_is_spent_for_a_credential(credential_file, monkeypatch) -> None:
    monkeypatch.setenv(enrollment.ENV_ENROLL_TOKEN, "enroll-once")
    monkeypatch.setenv("AGENT_PHYSICAL_HOST", "gpu-box")
    sent: dict[str, Any] = {}

    def fake_urlopen(request, timeout=None):
        sent["url"] = request.full_url
        sent["body"] = json.loads(request.data)
        # `enrolling`, which is what the control plane actually answers a
        # registration with: the credential is issued, but the machine has not
        # heartbeated yet. See `Storage.register_host`.
        return _Response({"host": "h1", "credential": "hc_secret", "status": "enrolling"})

    monkeypatch.setattr(enrollment.urllib.request, "urlopen", fake_urlopen)

    identity = enrollment.ensure_enrolled(base_url="http://cp", host="h1", slots_total=4)

    assert identity is not None
    assert identity.credential == "hc_secret"
    assert sent["body"]["enroll_token"] == "enroll-once"
    assert sent["body"]["slots_total"] == 4
    assert sent["body"]["name"] == "h1"
    assert sent["body"]["labels"] == {"physical_host": "gpu-box"}
    assert sent["url"].endswith("/v1/agent/host/register")


def test_a_file_left_at_the_old_temporary_name_cannot_widen_the_credential(
    credential_file,
) -> None:
    stale = credential_file.with_suffix(".tmp")
    stale.write_text("stale")
    stale.chmod(0o644)

    enrollment.store_credential("hc_secret")

    assert credential_file.read_text() == "hc_secret"
    assert credential_file.stat().st_mode & 0o777 == 0o600
    assert stale.read_text() == "stale"


def test_a_planted_link_cannot_receive_the_credential(credential_file, tmp_path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("")
    credential_file.with_suffix(".tmp").symlink_to(elsewhere)

    enrollment.store_credential("hc_secret")

    assert elsewhere.read_text() == ""
    assert not credential_file.is_symlink()
    assert credential_file.read_text() == "hc_secret"


def test_storing_leaves_no_temporary_file_and_a_new_directory_private(
    tmp_path, monkeypatch
) -> None:
    path = tmp_path / "state" / "credential"
    monkeypatch.setenv(host_credential.ENV_CREDENTIAL_FILE, str(path))

    enrollment.store_credential("hc_first")
    enrollment.store_credential("hc_second")

    assert path.read_text() == "hc_second"
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert sorted(entry.name for entry in path.parent.iterdir()) == ["credential"]


def test_a_failed_store_removes_its_temporary_file(credential_file, monkeypatch) -> None:
    def refuse(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr(enrollment.os, "replace", refuse)
    with pytest.raises(OSError, match="disk full"):
        enrollment.store_credential("hc_secret")

    assert list(credential_file.parent.iterdir()) == []


def test_registration_without_a_credential_in_the_answer_is_an_error(
    credential_file, monkeypatch
) -> None:
    """The token is spent, but this machine holds nothing to heartbeat or claim with."""
    monkeypatch.setenv(enrollment.ENV_ENROLL_TOKEN, "enroll-once")
    monkeypatch.setattr(
        enrollment.urllib.request,
        "urlopen",
        lambda request, timeout=None: _Response({"host": "h1", "status": "online"}),
    )

    with pytest.raises(enrollment.EnrollmentError):
        enrollment.ensure_enrolled(base_url="http://cp", host="h1")


def test_replicas_sharing_a_token_enroll_once(credential_file, monkeypatch) -> None:
    """Three runner processes, one machine, one single-use token."""
    monkeypatch.setenv(enrollment.ENV_ENROLL_TOKEN, "enroll-once")
    registrations = []
    lock = threading.Lock()

    def fake_urlopen(request, timeout=None):
        with lock:
            registrations.append(request.full_url)
            spent = len(registrations) > 1
        if spent:
            raise AssertionError("the enrollment token was presented twice")
        time.sleep(0.05)  # widen the window the lock has to close
        return _Response({"host": "h1", "credential": "hc_secret", "status": "enrolling"})

    monkeypatch.setattr(enrollment.urllib.request, "urlopen", fake_urlopen)

    results: list[object] = []
    threads = [
        threading.Thread(
            target=lambda: results.append(
                enrollment.ensure_enrolled(base_url="http://cp", host="h1")
            )
        )
        for _ in range(3)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(registrations) == 1, f"{len(registrations)} replicas spent the token"
    assert all(r is not None and r.credential == "hc_secret" for r in results), results


# ---------------------------------------------------------------------------
# Speaking the control plane's language
# ---------------------------------------------------------------------------


def test_the_runner_and_the_control_plane_mean_the_same_statuses() -> None:
    """The mirror this package cannot import."""
    assert enrollment.CLAIMABLE_STATUSES == host_pool.CLAIMABLE_STATUSES
    assert enrollment.DEFAULT_STATUS in host_pool.HOST_STATUSES
    for status in enrollment.CLAIMABLE_STATUSES:
        assert status in host_pool.HOST_STATUSES, f"{status} is not a status the schema allows"

    source = pathlib.Path(enrollment.__file__).read_text()
    # A word-literal following `status` on the same line, excluding the ones
    # that are dict keys or lookups (`"status":`, `.get("status")`) — those are
    # the name of the field, not a value it could take.
    written = set(re.findall(r'status[^\n]*?["\'](\w+)["\'](?![:)\]])', source))
    unknown = written - set(host_pool.HOST_STATUSES)
    assert not unknown, f"statuses no schema row can carry: {sorted(unknown)}"


def test_an_overlong_launch_error_is_trimmed_to_what_the_control_plane_accepts(monkeypatch) -> None:
    """A long reason must not cost the host its heartbeat."""
    bodies: list[dict[str, Any]] = []

    def record(url, body, bearer=""):
        bodies.append(body)
        return {**_ANSWERED, "status": "online"}

    monkeypatch.setattr(enrollment, "_post", record)
    identity = enrollment.HostIdentity(host="h1", credential="c")

    enrollment.heartbeat(base_url="http://cp", identity=identity, launch_error="x" * 2000)
    enrollment.heartbeat(base_url="http://cp", identity=identity, launch_error="")
    enrollment.heartbeat(base_url="http://cp", identity=identity)

    trimmed = bodies[0]["launch_error"]
    assert trimmed == "x" * HOST_LAUNCH_ERROR_MAX_CHARS
    HostHeartbeatRequest(launch_error=trimmed)
    with pytest.raises(ValueError, match="launch_error"):
        HostHeartbeatRequest(launch_error=trimmed + "x")
    assert bodies[1]["launch_error"] == "", "an empty report must still clear the stored reason"
    assert bodies[2]["launch_error"] is None, "an unreported reason must stay unreported"


def test_the_host_reports_its_sandbox_manager_address_and_prints_the_verdict_on_it(
    credential_file, monkeypatch, capsys
):
    bodies: list[dict[str, Any]] = []
    answers = iter(
        [
            {"host": "h1", "credential": "hc_secret", "status": "enrolling"},
            {**_ANSWERED, "status": "online", "sandbox_manager_error": "unreachable from here"},
        ]
    )

    def record(url, body, bearer=""):
        bodies.append(body)
        return next(answers)

    monkeypatch.setattr(enrollment, "_post", record)
    monkeypatch.setenv(enrollment.ENV_ENROLL_TOKEN, "t")
    url = "http://sm:8092"
    identity = enrollment.ensure_enrolled(base_url="http://cp", host="h1", sandbox_manager_url=url)
    assert "sandbox manager address" not in capsys.readouterr().err
    enrollment.heartbeat(base_url="http://cp", identity=identity, sandbox_manager_url=url)

    assert [body["sandbox_manager_url"] for body in bodies] == [url, url]
    assert "unreachable from here" in capsys.readouterr().err


def test_a_registration_without_a_status_is_refused(credential_file, monkeypatch) -> None:
    """The control plane always says what it made of the host."""
    monkeypatch.setenv(enrollment.ENV_ENROLL_TOKEN, "enroll-once")
    monkeypatch.setattr(
        enrollment.urllib.request,
        "urlopen",
        lambda request, timeout=None: _Response({"host": "h1", "credential": "hc_secret"}),
    )

    with pytest.raises(enrollment.EnrollmentError, match="no status"):
        enrollment.ensure_enrolled(base_url="http://cp", host="h1")

    assert not credential_file.exists()


def test_no_status_the_control_plane_can_send_is_unknown_here() -> None:
    """Every real status has an answer, and none of them raises."""
    for status in host_pool.HOST_STATUSES:
        identity = enrollment.HostIdentity(host="h1", credential="c", status=status)
        beat = enrollment.HostHeartbeat(base_url="http://cp", identity=identity)
        assert beat.claimable is (status in host_pool.CLAIMABLE_STATUSES)


# ---------------------------------------------------------------------------
# Staying in, and being told to leave
# ---------------------------------------------------------------------------


def test_a_heartbeat_does_not_silence_a_healthy_host(monkeypatch) -> None:
    """The shape the `active` bug actually had."""
    identity = enrollment.HostIdentity(host="h1", credential="c")
    beat = enrollment.HostHeartbeat(base_url="http://cp", identity=identity)

    assert beat.claimable, "a restarted host with a credential must take work"

    monkeypatch.setattr(
        enrollment,
        "_post",
        lambda url, body, bearer="": {**_ANSWERED, "status": "online"},
    )
    enrollment.heartbeat(base_url="http://cp", identity=identity)

    assert beat.claimable, "the host stopped claiming the moment the pool answered"


def test_the_readiness_marker_is_compared_with_the_value_at_startup(tmp_path) -> None:
    """Only a *change* is a reason to beat outside the schedule."""
    marker = tmp_path / "shared-live-ready"
    marker.write_text("pending:target\n")
    identity = enrollment.HostIdentity(host="h1", credential="c")
    beat = enrollment.HostHeartbeat(
        base_url="http://cp", identity=identity, readiness_marker=str(marker)
    )

    assert not beat._readiness_marker_moved(), "an unchanged marker woke the beat"

    # The deployment truncates this file in place — every replica has the
    # inode bind-mounted — so a poll can see nothing. Beating on that would
    # also reset the baseline to empty, making the value that landed look like
    # a second change.
    marker.write_text("")
    assert not beat._readiness_marker_moved(), "a torn read woke the beat"

    marker.write_text("target\n")
    assert beat._readiness_marker_moved(), "the value that landed was swallowed by the torn read"
    assert not beat._readiness_marker_moved(), "the same value woke the beat twice"

    missing = enrollment.HostHeartbeat(
        base_url="http://cp", identity=identity, readiness_marker=str(tmp_path / "absent")
    )
    assert not missing._readiness_marker_moved(), "an unreadable marker woke the beat"


def test_a_published_readiness_marker_pulls_the_next_beat_forward(tmp_path, monkeypatch) -> None:
    """The rollout fence must not wait out an interval for a fact already true."""
    monkeypatch.setattr(enrollment, "READINESS_MARKER_POLL_S", 0.01)
    marker = tmp_path / "shared-live-ready"
    marker.write_text("pending:target\n")
    identity = enrollment.HostIdentity(host="h1", credential="c")
    # A short interval on purpose: a regression waits it out, and the point is
    # that it fails in seconds rather than in half a minute. The comparison
    # below is against the interval, not a number chosen for this one.
    identity.interval_s = 5.0
    beat = enrollment.HostHeartbeat(
        base_url="http://cp", identity=identity, readiness_marker=str(marker)
    )
    sent: list[float] = []
    started = time.monotonic()

    def record(url, body, bearer=""):
        sent.append(time.monotonic() - started)
        if len(sent) == 1:
            # The deployment passing its own checks, 200ms into the interval.
            threading.Timer(0.2, lambda: marker.write_text("target\n")).start()
        else:
            beat.stop()  # wakes it as well, so the loop ends without waiting out an interval
        return {**_ANSWERED, "status": "online", "heartbeat_interval_seconds": 5}

    monkeypatch.setattr(enrollment, "_post", record)
    beat._run()

    assert len(sent) == 2, "the marker change did not produce a heartbeat"
    assert sent[1] < identity.interval_s / 2, (
        f"waited {sent[1]:.1f}s of a {identity.interval_s}s interval for a marker "
        "published 0.2s in; that is the schedule, not the change"
    )


def test_a_rejected_credential_stops_claims_for_good(monkeypatch) -> None:
    """401 and 403 name *this host*; there is nothing to retry."""
    identity = enrollment.HostIdentity(host="h1", credential="c")
    beat = enrollment.HostHeartbeat(base_url="http://cp", identity=identity)

    def rejected(url, body, bearer=""):
        raise enrollment.HostRemoved("403")

    monkeypatch.setattr(enrollment, "_post", rejected)

    # No stop needed: a rejected credential returns out of the loop, which is
    # the behaviour being asserted.
    beat._run()

    assert beat.removed.is_set()
    assert not beat.claimable


def test_an_unreachable_control_plane_does_not_remove_the_host(monkeypatch) -> None:
    """The distinction that matters."""
    identity = enrollment.HostIdentity(host="h1", credential="c")
    beat = enrollment.HostHeartbeat(base_url="http://cp", identity=identity)
    calls = {"n": 0}

    def unreachable(url, body, bearer=""):
        calls["n"] += 1
        # Stop the loop from inside, after it has been seen to retry. Patching
        # `wait`'s return value does not end it — the loop exits on
        # `is_set()`, so a fake that only returns True spins forever. It did,
        # for five minutes, before this was written the other way round.
        if calls["n"] >= 2:
            beat._stop.set()
        raise enrollment.EnrollmentError("connection refused")

    monkeypatch.setattr(enrollment, "_post", unreachable)
    # No real sleeping between passes; the retry behaviour is the subject, not
    # the interval.
    monkeypatch.setattr(beat._identity, "interval_s", 0.0)

    beat._run()

    assert calls["n"] >= 2, "gave up after one unreachable heartbeat"
    assert not beat.removed.is_set()
    assert beat.claimable


def test_the_heartbeat_carries_the_settings_report_and_reads_the_admin_values(
    monkeypatch,
) -> None:
    """The answer replaces the settings whole; a value this host cannot apply is dropped."""
    identity = enrollment.HostIdentity(host="h1", credential="c")
    bodies: list[dict] = []
    answers = iter(
        [
            {**_ANSWERED, "status": "online", "settings": {"agent_timeout_s": 900, "unknown": 1}},
            {**_ANSWERED, "status": "online", "settings": {"terminal_max_sessions": 0}},
            {**_ANSWERED, "status": "online"},
        ]
    )

    def post(url, body, bearer=""):
        bodies.append(body)
        return next(answers)

    monkeypatch.setattr(enrollment, "_post", post)

    enrollment.heartbeat(
        base_url="http://cp",
        identity=identity,
        settings_applied={"agent_timeout_s": 3600},
        settings_local={"agent_timeout_s": 3600},
    )
    assert bodies[0]["settings_applied"] == {"agent_timeout_s": 3600}
    assert bodies[0]["settings_local"] == {"agent_timeout_s": 3600}
    assert identity.settings == {"agent_timeout_s": 900}

    enrollment.heartbeat(base_url="http://cp", identity=identity)
    assert identity.settings == {}, "a value outside this host's bounds is not applied"

    identity.settings = {"agent_timeout_s": 900}
    enrollment.heartbeat(base_url="http://cp", identity=identity)
    assert identity.settings == {}, "a control plane with no settings leaves the host's own"


def test_the_beat_hands_on_the_settings_and_survives_a_failing_handler(monkeypatch) -> None:
    identity = enrollment.HostIdentity(host="h1", credential="c")
    seen: list[dict] = []
    beats = [0]
    reports = iter([{"agent_timeout_s": 3600}, {}])

    def on_settings(settings: dict) -> None:
        seen.append(settings)
        raise RuntimeError("sandbox manager exploded")

    beat = enrollment.HostHeartbeat(
        base_url="http://cp",
        identity=identity,
        report=lambda: {"settings_applied": next(reports)},
        on_settings=on_settings,
    )
    bodies: list[dict] = []

    def post(url, body, bearer=""):
        bodies.append(body)
        beats[0] += 1
        if beats[0] == 2:
            beat._stop.set()
        return {
            **_ANSWERED,
            "status": "online",
            "settings": {"agent_timeout_s": 900},
            # Short, so the test does not wait out a real interval between beats.
            "heartbeat_interval_seconds": 0.01,
        }

    monkeypatch.setattr(enrollment, "_post", post)
    beat._run()

    assert [body["settings_applied"] for body in bodies] == [{"agent_timeout_s": 3600}, {}]
    assert seen == [{"agent_timeout_s": 900}, {"agent_timeout_s": 900}]


def test_a_beat_applies_the_settings_before_the_archive_policy(monkeypatch) -> None:
    """The policy lets the host claim, and no turn runs with this host's own values."""
    applied: list[str] = []
    beat = enrollment.HostHeartbeat(
        base_url="http://cp",
        identity=enrollment.HostIdentity(host="h1", credential="c"),
        on_settings=lambda _settings: applied.append("settings"),
        on_sandbox_archive_settings=lambda _policy: applied.append("archive policy"),
    )

    def post(url, body, bearer=""):
        beat._stop.set()
        return {**_ANSWERED, "status": "online", "heartbeat_interval_seconds": 0.01}

    monkeypatch.setattr(enrollment, "_post", post)
    beat._run()

    assert applied == ["settings", "archive policy"]


def test_wake_sends_the_next_beat_without_waiting_for_the_interval(monkeypatch) -> None:
    identity = enrollment.HostIdentity(host="h1", credential="c")
    identity.interval_s = 60.0
    beats = threading.Semaphore(0)
    count = [0]
    beat = enrollment.HostHeartbeat(base_url="http://cp", identity=identity)

    def record(url, body, bearer=""):
        count[0] += 1
        if count[0] == 2:
            beat._stop.set()
        beats.release()
        return {**_ANSWERED, "status": "online", "heartbeat_interval_seconds": 60}

    monkeypatch.setattr(enrollment, "_post", record)
    beat.start()
    assert beats.acquire(timeout=5), "the first beat is immediate"
    beat.wake()
    assert beats.acquire(timeout=5), "the second beat followed the wake, not the minute"
    beat.stop()
    assert count[0] == 2


def test_heartbeat_delivers_fenced_idle_stop_commands(monkeypatch) -> None:
    identity = enrollment.HostIdentity(host="h1", credential="c")
    delivered: list[list[dict]] = []
    commands = [
        {
            "thread_id": "athr_1",
            "generation": 2,
            "activation_generation": 7,
        }
    ]
    monkeypatch.setattr(
        enrollment,
        "_post",
        lambda *_args, **_kwargs: {
            **_ANSWERED,
            "status": "online",
            "retained_sandboxes_stop": commands,
        },
    )

    enrollment.heartbeat(
        base_url="http://cp",
        identity=identity,
        on_retained_sandboxes_stop=delivered.append,
    )

    assert delivered == [commands]


def test_a_nonsense_interval_is_ignored(monkeypatch) -> None:
    """Zero or negative would busy-loop against the control plane."""
    identity = enrollment.HostIdentity(host="h1", credential="c")
    before = identity.interval_s
    monkeypatch.setattr(
        enrollment,
        "_post",
        lambda url, body, bearer="": {
            **_ANSWERED,
            "status": "online",
            "heartbeat_interval_seconds": 0,
        },
    )

    enrollment.heartbeat(base_url="http://cp", identity=identity)

    assert identity.interval_s == before


def test_a_reset_connection_is_an_enrollment_error(monkeypatch) -> None:
    """The gap that killed the heartbeat thread on 2026-08-06."""

    def reset(request, timeout=None):
        raise ConnectionResetError(104, "Connection reset by peer")

    monkeypatch.setattr(enrollment.urllib.request, "urlopen", reset)

    with pytest.raises(enrollment.EnrollmentError):
        enrollment._post("http://cp/v1/agent/host/heartbeat", {}, bearer="c")


def test_the_heartbeat_thread_survives_an_unexpected_exception(monkeypatch) -> None:
    """A dead heartbeat thread is silent and permanent."""
    identity = enrollment.HostIdentity(host="h1", credential="c")
    beat = enrollment.HostHeartbeat(base_url="http://cp", identity=identity)
    calls = {"n": 0}

    def boom(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] >= 2:
            beat._stop.set()
        raise RuntimeError("something nobody wrote an `except` for")

    monkeypatch.setattr(enrollment, "heartbeat", boom)
    monkeypatch.setattr(beat._identity, "interval_s", 0.0)

    beat._run()

    assert calls["n"] >= 2, "an unexpected exception ended the heartbeat thread"
    assert not beat.removed.is_set(), "an unexpected exception must not look like removal"


def test_each_beat_reports_downloads_and_hands_on_the_targets(monkeypatch) -> None:
    """Progress goes out with every beat; the answered targets reach the downloader."""
    identity = enrollment.HostIdentity(host="h1", credential="c")
    menus = [{"claude-code": ["2.1.220"]}, {"claude-code": ["2.1.220", "2.1.300"]}]
    reports = [
        {"claude-code": {"version": "2.1.300", "state": "downloading", "progress": 55}},
        {"claude-code": {"version": "2.1.300", "state": "ready", "progress": 100}},
    ]
    target = {"runtime": "claude-code", "version": "2.1.300", "before": "x", "nonce": "n"}
    handed: list[list[dict]] = []
    bodies: list[dict] = []
    beat = enrollment.HostHeartbeat(
        base_url="http://cp",
        identity=identity,
        # Read per beat: a version that finished downloading is offered at once.
        report=lambda: {
            "runtime_versions_available": menus[len(bodies)],
            "runtime_downloads": reports[len(bodies)],
        },
        on_runtime_downloads=handed.append,
    )

    def post(url, body, bearer=""):
        bodies.append(body)
        if len(bodies) == 2:
            beat._stop.set()
            # The admin withdrew the target meanwhile.
            return {**_ANSWERED, "status": "online", "heartbeat_interval_seconds": 0.001}
        return {
            **_ANSWERED,
            "status": "online",
            "heartbeat_interval_seconds": 0.001,
            "runtime_downloads": [target, "not a target"],
        }

    monkeypatch.setattr(enrollment, "_post", post)
    beat._run()

    assert [body["runtime_versions_available"] for body in bodies] == menus
    assert [body["runtime_downloads"] for body in bodies] == reports
    # Every answer's targets are handed on, what is not a target left out.
    assert handed == [[target], []]


def test_an_answer_without_the_downloader_fields_is_refused() -> None:
    """The control plane always sends both; an answer without them is not applied."""
    identity = enrollment.HostIdentity(host="h1", credential="c")
    for missing in ("runtime_downloads", "runtime_registry_url"):
        answer = {key: value for key, value in _ANSWERED.items() if key != missing}

        def post(url, body, bearer="", answer=answer):
            return {**answer, "status": "online"}

        with pytest.MonkeyPatch.context() as patched:
            patched.setattr(enrollment, "_post", post)
            with pytest.raises(enrollment.EnrollmentError, match="targets or registry"):
                enrollment.heartbeat(base_url="http://cp", identity=identity)
        assert identity.runtime_downloads is None
        assert identity.runtime_registry_url is None


def test_a_host_keeps_the_archive_policy_and_drops_an_access_key_sent_with_it(
    monkeypatch,
) -> None:
    """A control plane that predates signing sends its key; the host keeps none of it."""
    identity = enrollment.HostIdentity(host="h1", credential="c")
    key_id, secret = "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
    sent = {
        "enabled": True,
        "s3_uri": "s3://archive-bucket/cloud-agent/sandbox",
        "region": "us-east-1",
        "aws_access_key_id": key_id,
        "aws_secret_access_key": secret,
        "revision": 6,
        "updated_at": "2026-12-01T00:00:00Z",
    }
    monkeypatch.setattr(
        enrollment,
        "_post",
        lambda url, body, bearer="": {
            **_ANSWERED,
            "status": "online",
            "sandbox_archive_settings": sent,
        },
    )

    enrollment.heartbeat(base_url="http://cp", identity=identity)

    kept = identity.sandbox_archive_settings
    assert kept is not None
    assert key_id not in json.dumps(kept)
    assert secret not in json.dumps(kept)
    assert kept["access_key_auth"] is True
    assert kept["s3_uri"] == sent["s3_uri"]
    assert kept["revision"] == 6


def test_an_answer_without_the_archive_policy_is_refused(monkeypatch) -> None:
    """The control plane always sends the archive policy; none is not "no policy"."""
    identity = enrollment.HostIdentity(host="h1", credential="c")
    answer = {key: value for key, value in _ANSWERED.items() if key != "sandbox_archive_settings"}
    monkeypatch.setattr(
        enrollment, "_post", lambda url, body, bearer="": {**answer, "status": "online"}
    )

    with pytest.raises(enrollment.EnrollmentError, match="sandbox archive settings"):
        enrollment.heartbeat(base_url="http://cp", identity=identity)
    assert identity.sandbox_archive_settings is None
