"""The attempt reaper runs its passes in order, and a failing pass stops none after it."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from cloud_agent.workers import attempts


@pytest.mark.asyncio
async def test_each_pass_runs_in_order_and_a_failure_is_logged_not_fatal(monkeypatch, caplog):
    ran: list[str] = []

    def recorder(name: str, *, fail: bool = False):
        async def reap(*_args, **_kwargs):
            ran.append(name)
            if fail:
                raise RuntimeError(f"{name} broke")

        return reap

    monkeypatch.setattr(attempts, "_reap_offline_hosts", recorder("hosts", fail=True))
    monkeypatch.setattr(attempts, "_reap_lapsed_residencies", recorder("residencies"))
    monkeypatch.setattr(attempts, "_reap_expired_attempts", recorder("attempts", fail=True))
    monkeypatch.setattr(attempts, "_reconcile_stalled_session_forks", recorder("forks"))
    monkeypatch.setattr(attempts, "_purge_stale_staged_uploads", recorder("uploads"))

    sleeps = 0

    async def one_round(_seconds):
        nonlocal sleeps
        sleeps += 1
        if sleeps > 1:
            raise asyncio.CancelledError

    monkeypatch.setattr(attempts.asyncio, "sleep", one_round)
    store = SimpleNamespace(host_pool=object(), residency=object())

    with caplog.at_level(logging.WARNING), pytest.raises(asyncio.CancelledError):
        await attempts._run_attempt_reaper(store, interval_seconds=0)

    # Hosts leave the claim gate before residencies lapse, and both before
    # attempts are requeued; nothing after a failure is skipped.
    assert ran == ["hosts", "residencies", "attempts", "forks", "uploads"]
    failed = [record.getMessage() for record in caplog.records if record.exc_info]
    assert failed == ["Host reaper pass failed", "Agent attempt reaper pass failed"]
