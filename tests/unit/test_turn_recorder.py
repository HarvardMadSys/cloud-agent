"""A turn's report, from what its events said and what the guest observed."""

from __future__ import annotations

import logging

from tests.support.turn_clock import MIDNIGHT

from cloud_agent_host.harness_event import HarnessEvent
from cloud_agent_host.observe.guest_observer import GuestObservation, GuestProcess
from cloud_agent_host.observe.tool_windows import ToolMark
from cloud_agent_host.observe.turn_recorder import TurnRecorder
from cloud_agent_host.supervisor.member_sessions import SharedTurnTelemetry


def test_a_turns_report_adopts_late_announced_guest_marks_and_logs_them(caplog):
    """A short call whose announcing line reached the sandbox manager after it ran:
    the guest pair is adopted, its process is attributed on the guest clock,
    and the log carries the lag for a reviewer to check per call."""
    recorder = TurnRecorder("athr_late", clock=MIDNIGHT)
    recorder.observe(HarnessEvent("tool_use", {"id": "toolu_late", "name": "Read"}), mono=100.050)
    recorder.observe(HarnessEvent("tool_result", {"tool_use_id": "toolu_late"}), mono=100.120)
    process = GuestProcess(
        process_seq=1,
        uid=11001,
        pid=412,
        tgid=412,
        ppid=41,
        comm="rg",
        executable="/usr/bin/rg",
        started_guest_mono_ns=5_005_000_000,
        exited_guest_mono_ns=5_015_000_000,
        started_host_mono=100.005,
        exit_code=0,
        observed_fork=True,
        observed_exec=True,
        observed_exit=True,
        cpu_usec=1_200,
        mem_peak_bytes=4096,
        io_read_bytes=0,
        io_write_bytes=0,
    )
    telemetry = SharedTurnTelemetry(
        observation=GuestObservation(
            source="kata-guest-ebpf-v1",
            complete=True,
            lost_events=0,
            truncated=False,
            processes=(process,),
            origin_guest_mono_ns=5_000_000_000,
            clock_error_ns=150_000_000,
        ),
        tool_marks=(
            ToolMark(100.000, "pre", "toolu_late", guest_mono_ns=5_000_000_000),
            ToolMark(100.021, "post", "toolu_late", guest_mono_ns=5_021_000_000),
        ),
    )

    with caplog.at_level(logging.INFO, logger="cloud_agent_host.sandbox_manager"):
        resources = recorder.report(telemetry)

    (call,) = resources["tool_calls"]
    assert call["timing_source"] == "exact"
    assert call["duration_ms"] == 21
    # The hook's time, which is earlier than the announcing line's.
    assert call["started_at"] == "2026-01-01T00:01:40.000000+00:00"
    assert resources["processes"][0]["started_at"] == "2026-01-01T00:01:40.005000+00:00"
    assert call["process_count"] == 1
    assert call["process_cpu_usec"] == 1_200
    assert call["process_resources_partial"] is False
    assert resources["processes"][0]["tool_call_seqs"] == [1]
    line = next(
        record.getMessage() for record in caplog.records if "tool marks" in record.getMessage()
    )
    assert "thread=athr_late" in line
    assert "applied=1" in line
    assert "1:Read:applied:lag=+50/+99:msg=70ms:exact=21ms" in line
