"""A host whose sandbox image could not be read says so, and claims again once it can."""

from __future__ import annotations

from typing import Any

import pytest
from tests.unit.test_runner_host_service import FakeHeartbeat, FakeQualification, service as service

from cloud_agent_host.container.sandbox import ContainerBackend
from cloud_agent_host.service import host_service, runner_stop

_READ = {
    "sandbox_image_digest": "sha256:image",
    "runtime_versions": {"claude-code": "2.1.0"},
    "runtime_versions_available": {"claude-code": ["2.1.0"]},
}
_FAILED = {
    "sandbox_image_digest": "",
    "runtime_versions": {},
    "runtime_versions_available": {},
}


def _beat() -> dict[str, Any]:
    assert FakeHeartbeat.last is not None
    return FakeHeartbeat.last.kwargs["report"]()


def test_a_host_that_could_not_read_its_image_reports_it_until_it_can(service, monkeypatch):
    backend = ContainerBackend(image="sandbox")
    renewed = {**_READ, "sandbox_image_digest": "sha256:renewed"}
    stamp, waits, claims, asked = [dict(_READ)], [], [], []
    qualification = FakeQualification(backend, [True] * 9, [])
    monkeypatch.setattr(backend, "check_network", lambda: None)

    def version_stamp(**how):
        asked.append(how)
        return dict(stamp[0])

    monkeypatch.setattr(backend, "version_stamp", version_stamp)
    monkeypatch.setattr(host_service, "HostQualification", lambda _backend, **_k: qualification)
    monkeypatch.setattr(
        host_service,
        "_shared_live_deployment_ready",
        lambda _backend, held: bool(held["sandbox_image_digest"]),
    )

    def claim(**_kwargs):
        claims.append(_beat())
        if len(claims) == 2:
            runner_stop.STOPPING.set()

    def sleep(_seconds):
        if stamp[0] != _FAILED:
            # The wait after an empty claim, of which the first one is followed by the failure.
            stamp[0] = _FAILED if len(claims) == 1 else renewed
            return
        waits.append((_beat(), FakeHeartbeat.last.wakes))
        assert asked[-1] == {"inspect": False}, "a beat waits for no inspect"
        if len(waits) == 3:
            stamp[0] = renewed

    monkeypatch.setattr(host_service, "claim_payload", claim)
    monkeypatch.setattr(host_service.time, "sleep", sleep)
    host_service.run_forever(
        base_url="http://control", worker_id="runner-a", backend=backend, host="host-a"
    )

    assert claims[0]["launch_error"] == ""
    assert claims[0]["sandbox_image_digest"] == "sha256:image"
    assert len(waits) == 3
    first = waits[0][1]
    for beat, wakes in waits:
        assert "image could not be inspected" in beat["launch_error"]
        # The control plane keeps what it last read of the image.
        assert [beat[field] for field in _READ] == [None, None, None]
        assert wakes == first, "the reason is reported at once, and once"
    assert claims[1]["launch_error"] == ""
    assert claims[1]["sandbox_image_digest"] == "sha256:renewed"
    assert FakeHeartbeat.last.wakes == first + 1


@pytest.mark.parametrize("reported", [None, "sha256:image"])
def test_only_an_image_that_could_not_be_read_is_an_error(reported):
    stamp = {} if reported is None else {"sandbox_image_digest": reported}
    assert host_service._HostStatus(stamp=stamp, limit=1).image_error() == ""
