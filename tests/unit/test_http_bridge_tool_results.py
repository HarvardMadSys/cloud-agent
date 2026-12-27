"""What a tool part of OpenCode or Kilo reports of its call and its result.

The parts are those of the pinned servers (OpenCode 1.18.9, Kilo 7.4.17).
"""

import pytest
from tests.unit.test_live_sessions import _turn_lines
from tests.unit.test_runtime_context_events import _bridge_turn, _event

from cloud_agent_host.runtimes import KiloRuntime, OpencodeRuntime

BOTH = pytest.mark.parametrize("runtime", [OpencodeRuntime, KiloRuntime])


def _updates(part_id, call_id, command, *, output="", metadata=None, tool="bash"):
    """The two updates of a call that ran to its end."""
    shown = {"id": part_id, "callID": call_id, "type": "tool", "tool": tool}
    asked = {"input": {"command": command}}
    ended = {"status": "completed", **asked, "output": output, "metadata": metadata or {}}
    return [{**shown, "state": {"status": "running", **asked}}, {**shown, "state": ended}]


def _reported(tmp_path, runtime, *parts):
    """The calls and results of a turn with these part updates."""
    process, turn, turn_id = _bridge_turn(tmp_path, runtime)
    process.feed = _turn_lines(
        *(_event(turn_id, "message.part.updated", {"part": part}) for part in parts),
        {"bridge": "settled", "turn_id": turn_id, "status": "completed"},
    )
    kinds = {"tool_use", "tool_result"}
    return [
        (event.event_type, event.payload)
        for event in turn.iter_events()
        if event.event_type in kinds
    ]


@BOTH
@pytest.mark.parametrize(("code", "is_error"), [(0, False), (3, True), (-1, True)])
def test_a_command_says_how_it_ended(tmp_path, runtime, code, is_error):
    """Both servers call a command that failed completed, and it was shown as succeeded."""
    parts = _updates("prt_1", "call_a", "make", output="bad\n", metadata={"exit": code})
    [_, (_, result)] = _reported(tmp_path, runtime, *parts)
    assert result == {
        "tool_use_id": "call_a",
        "is_error": is_error,
        "content": "bad\n",
        "exit_code": code,
    }


@BOTH
def test_a_command_ended_at_its_time_limit_has_failed(tmp_path, runtime):
    """It has no exit status, and was shown as succeeded."""
    said = "out\n\n<shell_metadata>\nshell tool terminated command after exceeding timeout"
    parts = _updates("prt_1", "call_a", "sleep 20", output=said, metadata={"exit": None})
    [_, (_, result)] = _reported(tmp_path, runtime, *parts)
    assert result == {"tool_use_id": "call_a", "is_error": True, "content": said}


@BOTH
@pytest.mark.parametrize(
    ("tool", "metadata"),
    [("bash", {}), ("bash", {"exit": True}), ("other", {"exit": 3}), ("other", {"exit": None})],
)
def test_a_result_without_an_exit_status_names_none(tmp_path, runtime, tool, metadata):
    """Another tool's metadata is its own."""
    parts = _updates("prt_1", "call_a", "make", metadata=metadata, tool=tool)
    [_, (_, result)] = _reported(tmp_path, runtime, *parts)
    assert result == {"tool_use_id": "call_a", "is_error": False, "content": ""}


@BOTH
def test_a_call_id_used_again_is_another_call(tmp_path, runtime):
    """Some providers count from ``call_0`` in each answer; the second call was not shown."""
    first = _updates("prt_1", "call_0", "echo first", output="first")
    second = _updates("prt_2", "call_0", "echo second", output="second")
    reported = _reported(tmp_path, runtime, *first, *second, second[1])

    calls = [(p["id"], p["input"]["command"]) for kind, p in reported if kind == "tool_use"]
    results = [(p["tool_use_id"], p["content"]) for kind, p in reported if kind == "tool_result"]
    assert calls == [("call_0", "echo first"), ("prt_2", "echo second")]
    assert results == [("call_0", "first"), *[("prt_2", "second")] * 2]
