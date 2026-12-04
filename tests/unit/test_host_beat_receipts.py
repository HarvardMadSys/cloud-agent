"""A beat leaves out the checkpoint receipts the control plane holds; a full beat sends them all.

A stopped group's latest checkpoint receipt is most of its row, and a host
lists the group on every beat until its chat is deleted. The answer to a beat
names the receipts it carried that are recorded from this host, and the beats
after it send those as null until the next full beat: every
``FULL_BEAT_EVERY`` beats, and the first after a start, after a beat that was
not answered, and after the control plane restarted. These pin each of those,
that a receipt no answer held is sent again, and that the control plane is not
asked about a receipt a beat leaves out. Which receipts an answer holds, read
from real storage, is pinned in
``tests/integration/storage/test_host_heartbeat_store.py``.
"""

from __future__ import annotations

import io
import json
import secrets
import urllib.error
import urllib.request
from typing import Any

import pytest

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.unit.test_host_beat_size import (  # noqa: F401 - shared pytest fixtures
    _beat_rows,
    _fresh_relay,
    _listed,
    control_plane,
)

from cloud_agent.api import hosts
from cloud_agent_host.service import enrollment


def _beat(identity: enrollment.HostIdentity, rows: list[dict[str, Any]]) -> None:
    enrollment.heartbeat(base_url="http://testserver", identity=identity, retained_sandboxes=rows)


def _receipts(body: bytes) -> dict[str, str | None]:
    """The id of the receipt each group's row in this beat carries, or None."""
    return {
        row["sandbox_id"]: (row["checkpoint"] or {}).get("checkpoint_id")
        for row in json.loads(body)["retained_sandboxes"]
    }


def _listed_receipts(rows: list[dict[str, Any]]) -> dict[str, str]:
    return {row["sandbox_id"]: row["checkpoint"]["checkpoint_id"] for row in rows}


def test_a_held_receipt_is_left_out_until_the_next_full_beat(monkeypatch, control_plane):
    store, forward, identity = control_plane
    rows = _beat_rows(monkeypatch, [_listed(index, checkpoint=True) for index in range(3)])
    every = _listed_receipts(rows)
    _beat(identity, rows)
    recorded = list(store.checkpoints)
    lookups: list[list[str]] = []
    lookup = store.recorded_sandbox_checkpoints

    async def counted(**kwargs: Any) -> dict[str, str]:
        lookups.append(list(kwargs["checkpoint_ids"]))
        return await lookup(**kwargs)

    monkeypatch.setattr(store, "recorded_sandbox_checkpoints", counted)
    for _ in range(enrollment.FULL_BEAT_EVERY):
        _beat(identity, rows)

    first, *partial, full = forward.bodies
    # The first beat after a start carries every receipt, and its answer holds them.
    assert _receipts(first) == every
    assert [kept["checkpoint"]["checkpoint_id"] for kept in recorded] == list(every.values())
    # The beats up to the next full one send each as null, and nothing else
    # differs.
    assert len(partial) == enrollment.FULL_BEAT_EVERY - 1
    carried = json.loads(first)["retained_sandboxes"]
    assert all(
        json.loads(body)["retained_sandboxes"] == [{**row, "checkpoint": None} for row in carried]
        for body in partial
    )
    # The full beat carries every receipt again, held or not. Only it asked the
    # control plane about them, and it found them recorded: none was recorded twice.
    assert _receipts(full) == every
    assert lookups == [list(every.values())] and store.checkpoints == recorded


def _reset(request: urllib.request.Request) -> None:
    raise ConnectionResetError(104, "Connection reset by peer")


def _refused(request: urllib.request.Request) -> None:
    raise urllib.error.HTTPError(request.full_url, 503, "busy", {}, io.BytesIO(b"busy"))  # type: ignore[arg-type]


@pytest.mark.parametrize("fail", [_reset, _refused], ids=["lost", "refused"])
def test_the_beat_after_one_that_was_lost_or_refused_is_full(monkeypatch, control_plane, fail):
    _store, forward, identity = control_plane
    listing = [_listed(index, checkpoint=True) for index in range(3)]
    _beat(identity, _beat_rows(monkeypatch, listing))
    # The first group stopped again and stored a newer checkpoint.
    rows = _beat_rows(monkeypatch, [_listed(0, checkpoint=True), *listing[1:]])
    every = _listed_receipts(rows)
    newer = rows[0]["sandbox_id"]
    lost: list[bytes] = []

    def failing(request: urllib.request.Request, timeout: float | None = None) -> Any:
        lost.append(request.data if isinstance(request.data, bytes) else b"")
        fail(request)

    monkeypatch.setattr(urllib.request, "urlopen", failing)
    with pytest.raises(enrollment.EnrollmentError):
        _beat(identity, rows)
    monkeypatch.setattr(urllib.request, "urlopen", forward)
    _beat(identity, rows)
    _beat(identity, rows)

    # The failed beat carried only the newer receipt, which no answer had held.
    assert _receipts(lost[0]) == {**dict.fromkeys(every), newer: every[newer]}
    # No answer came, so the next beat carried every receipt again, and the
    # one after it, that beat having been answered, none.
    assert _receipts(forward.bodies[-2]) == every
    assert _receipts(forward.bodies[-1]) == dict.fromkeys(every)


def test_a_receipt_no_answer_holds_is_sent_on_every_beat(monkeypatch, control_plane):
    store, forward, identity = control_plane
    rows = _beat_rows(monkeypatch, [_listed(index, checkpoint=True) for index in range(2)])
    every = _listed_receipts(rows)
    # Answered, but the receipts could not be recorded: no answer holds them.
    store.fail_checkpoint_record = True
    _beat(identity, rows)
    _beat(identity, rows)
    store.fail_checkpoint_record = False
    _beat(identity, rows)
    _beat(identity, rows)

    assert [_receipts(body) for body in forward.bodies[:3]] == [every] * 3
    # The third beat's answer held them, so the fourth left them out.
    assert _receipts(forward.bodies[3]) == dict.fromkeys(every)


def test_a_restart_on_either_side_makes_the_next_beat_full(monkeypatch, control_plane):
    _store, forward, identity = control_plane
    rows = _beat_rows(monkeypatch, [_listed(index, checkpoint=True) for index in range(2)])
    every, held = _listed_receipts(rows), dict.fromkeys(_listed_receipts(rows))
    _beat(identity, rows)
    _beat(identity, rows)
    # The control plane restarts: the first answer from the new process makes
    # the beat after it full.
    monkeypatch.setattr(hosts, "CONTROL_PLANE_INSTANCE", secrets.token_hex(8))
    _beat(identity, rows)
    _beat(identity, rows)
    _beat(identity, rows)
    # The host restarts: it remembers nothing, so its first beat is full.
    restarted = enrollment.HostIdentity(host=identity.host, credential=identity.credential)
    _beat(restarted, rows)
    _beat(restarted, rows)

    assert [_receipts(body) for body in forward.bodies] == [
        every,
        held,
        held,
        every,
        held,
        every,
        held,
    ]
