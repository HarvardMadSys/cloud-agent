"""Which cause a waiting turn is said to have when several apply, and what is asked beside the read."""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from tests.support.storage import partial_storage
from tests.unit.test_turn_ending_rules import _RETRIES

from cloud_agent.accounts.directory import OwnerDirectoryError
from cloud_agent.application.turns import turn_wait as answer
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.domain.turn_wait import (
    EarlierTurn,
    TurnWait,
    WaitingTurn,
    WaitServer,
    why_turn_waits,
)
from cloud_agent.tokens import ENV_SIGNING_SECRET
from cloud_agent_shared.shared_protocol import SANDBOX_MANAGER_UNAVAILABLE

if TYPE_CHECKING:
    from cloud_agent.domain.turn_wait import TurnWaitCause

LATER = datetime(2026, 12, 29, 12, tzinfo=UTC)

#: A server that nothing keeps from a turn.
FREE = WaitServer(
    host="runner-a",
    physical_host="oak",
    sandbox_manager_url="https://runner-a.example",
    removed=False,
    isolates=True,
    left_behind=False,
    needs_new_sandbox=True,
    leaves_restore=False,
    heard_from=True,
    draining=False,
    current=True,
    admits_turns=True,
    admits_new_sandboxes=True,
    provider_refuses=None,
    ready=True,
    has_room=True,
    slots_used=1,
    slots=4,
)

#: The first turn of a task, which any server may take.
NEW = WaitingTurn(
    state="queued",
    user_id="ada",
    retry_at=None,
    backing_off=False,
    hand_back_reason=None,
    tried_host=None,
    tried_physical_host=None,
    earlier=None,
    runnable=True,
    running_turns=0,
    turn_limit=None,
    own_limit=False,
    sandbox_id=None,
    cold=False,
    archives_on=True,
    restore_waits=False,
    sandbox_busy=False,
    only_host=None,
    servers=[FREE],
    waits_for_sign_in=False,
    restoring=False,
    begun=False,
    stopping=False,
)

#: A later turn, whose sandbox is on one server.
ITS_OWN = replace(FREE, needs_new_sandbox=False)
LATER_TURN = replace(NEW, only_host="runner-a", servers=[ITS_OWN])


def _cause(turn: WaitingTurn) -> TurnWaitCause | None:
    wait = why_turn_waits(turn)
    return None if wait is None else wait.cause


def test_the_first_of_several_causes_is_said():
    """Everything keeps the turn at once, and each thing put right uncovers the next."""
    turn = replace(
        LATER_TURN,
        retry_at=LATER,
        backing_off=True,
        earlier=EarlierTurn("before", 1, "running"),
        running_turns=3,
        turn_limit=3,
        sandbox_busy=True,
        cold=True,
        archives_on=False,
        restore_waits=True,
        servers=[
            replace(
                FREE,
                removed=True,
                isolates=False,
                left_behind=True,
                leaves_restore=True,
                heard_from=False,
                draining=True,
                current=False,
                admits_turns=False,
                admits_new_sandboxes=False,
                provider_refuses="not_ready",
                ready=False,
                has_room=False,
                slots_used=4,
            )
        ],
    )
    seen = [_cause(turn)]
    for fixed in (
        {"backing_off": False},
        {"earlier": None},
        {"turn_limit": 4},
        {"archives_on": True},
        {"restore_waits": False},
    ):
        turn = replace(turn, **fixed)
        seen.append(_cause(turn))
    for fixed in (
        {"removed": False},
        {"isolates": True},
        {"left_behind": False},
        {"heard_from": True},
        {"current": True},
        {"provider_refuses": None},
        {"admits_new_sandboxes": True},
        {"draining": False},
        {"ready": True},
        {"leaves_restore": False},
        {"has_room": True},
        {"slots_used": 3},
    ):
        turn = replace(turn, servers=[replace(turn.servers[0], **fixed)])
        seen.append(_cause(turn))
    for fixed in ({"sandbox_busy": False}, {"retry_at": None}):
        turn = replace(turn, **fixed)
        seen.append(_cause(turn))

    assert seen == [
        "handed_back",
        "earlier_turn",
        "account_limit",
        "archives_off",
        "restore_failed",
        "server_removed",
        "server_without_isolation",
        "sandbox_left_server",
        "server_offline",
        "server_outdated",
        "server_provider_not_ready",
        "server_held",
        "server_draining",
        "server_not_ready",
        "restore_failed",
        "server_short_of_room",
        "server_full",
        "sandbox_busy",
        "handed_back",
        "unknown",
    ]


@pytest.mark.parametrize(
    ("keeps", "cause"),
    [
        ({"has_room": False}, "server_short_of_room"),
        ({"admits_new_sandboxes": False}, "server_held"),
    ],
)
def test_what_only_a_new_sandbox_needs_keeps_no_turn_from_its_own(keeps: dict[str, Any], cause):
    assert _cause(replace(NEW, servers=[replace(FREE, **keeps)])) == cause
    assert _cause(replace(LATER_TURN, servers=[replace(ITS_OWN, **keeps)])) == "unknown"


def test_one_free_server_is_enough():
    full = replace(FREE, host="runner-b", slots_used=4)
    assert why_turn_waits(replace(NEW, servers=[full])) == TurnWait(
        "server_full", said_of="every", slots_used=4, slots=4
    )
    assert _cause(replace(NEW, servers=[full, FREE])) == "unknown"
    unmetered = replace(full, slots=None, slots_used=900)
    assert _cause(replace(NEW, servers=[unmetered])) == "unknown"


def test_every_server_is_said_only_of_the_same_obstacle():
    """Otherwise the nearest is named, and only its places are counted."""
    a_full = replace(FREE, slots_used=4)
    b_full = replace(a_full, host="runner-b", physical_host=None, slots_used=3, slots=2)
    paused = replace(FREE, host="runner-c", draining=True)

    assert why_turn_waits(replace(NEW, servers=[a_full, b_full])) == TurnWait(
        "server_full", said_of="every", slots_used=7, slots=6
    )
    nearest = TurnWait(
        "server_full",
        said_of="nearest",
        host="runner-a",
        physical_host="oak",
        slots_used=4,
        slots=4,
    )
    assert why_turn_waits(replace(NEW, servers=[paused, a_full, b_full])) == nearest
    # One that was removed is no server, and one that does not isolate the turn could not run it.
    for beside in ({"removed": True}, {"isolates": False}):
        servers = [a_full, replace(paused, **beside)]
        assert why_turn_waits(replace(NEW, servers=servers)) == TurnWait(
            "server_full", said_of="every", slots_used=4, slots=4
        )


#: What keeps a server from a turn that another could run too, the farthest from taking it first.
_FARTHEST_FIRST: tuple[tuple[str, dict[str, Any]], ...] = (
    ("server_offline", {"heard_from": False}),
    ("server_outdated", {"current": False}),
    ("server_held", {"admits_turns": False, "admits_new_sandboxes": False}),
    ("server_provider_not_ready", {"admits_new_sandboxes": False, "provider_refuses": "not_ready"}),
    ("server_provider_not_read", {"admits_new_sandboxes": False, "provider_refuses": "not_read"}),
    ("server_draining", {"draining": True}),
    ("server_not_ready", {"ready": False}),
    ("restore_failed", {"leaves_restore": True}),
    ("server_short_of_room", {"has_room": False}),
    ("server_full", {"slots_used": 4}),
)


@pytest.mark.parametrize(("farther", "nearer"), list(pairwise(_FARTHEST_FIRST)))
def test_the_nearest_of_two_servers_is_named(
    farther: tuple[str, dict[str, Any]], nearer: tuple[str, dict[str, Any]]
):
    cause, keeps = nearer
    servers = [replace(FREE, host="runner-b", **farther[1]), replace(FREE, **keeps)]
    for order in (servers, servers[::-1]):
        wait = why_turn_waits(replace(NEW, servers=order))
        assert wait is not None
        assert (wait.cause, wait.said_of, wait.host) == (cause, "nearest", "runner-a")


def test_a_removed_server_is_not_said_of_a_turn_that_any_may_take():
    assert why_turn_waits(replace(NEW, servers=[replace(FREE, removed=True)])) == TurnWait(
        "server_offline", said_of="every"
    )


def test_no_server_that_isolates_a_turn_is_told_from_none_online():
    without = replace(FREE, isolates=False)
    assert why_turn_waits(replace(NEW, servers=[without])) == TurnWait(
        "server_without_isolation", said_of="every"
    )
    away = replace(FREE, host="runner-b", heard_from=False)
    assert why_turn_waits(replace(NEW, servers=[without, away])) == TurnWait(
        "server_offline", said_of="every"
    )


def test_a_sandbox_that_left_its_server_needs_another():
    """The server it left is no help, so it is named only where there is no other."""
    left = replace(FREE, left_behind=True)
    turn = replace(NEW, cold=True, sandbox_id="asbx_1")
    no_other = TurnWait(
        "sandbox_left_server", host="runner-a", physical_host="oak", sandbox_id="asbx_1"
    )
    other = replace(FREE, host="runner-b")
    for beside in ([], [replace(other, isolates=False)], [replace(other, removed=True)]):
        assert why_turn_waits(replace(turn, servers=[left, *beside])) == no_other
    away = replace(turn, servers=[left, replace(other, draining=True)])
    assert why_turn_waits(away) == TurnWait("server_draining", said_of="every")
    assert _cause(replace(turn, servers=[left, other])) == "unknown"
    # Nor did it isolate the turn, or it is no server any more.
    without = replace(turn, servers=[replace(left, isolates=False)])
    assert _cause(without) == "server_without_isolation"
    assert _cause(replace(turn, servers=[replace(left, removed=True)])) == "server_offline"


def test_a_failed_restore_is_said_of_the_server_that_leaves_the_next_one_to_another():
    leaves = replace(FREE, leaves_restore=True)
    turn = replace(NEW, cold=True, sandbox_id="asbx_1")
    paused = replace(FREE, host="runner-b", draining=True)
    assert why_turn_waits(replace(turn, servers=[leaves, paused])) == TurnWait(
        "restore_failed",
        said_of="nearest",
        host="runner-a",
        physical_host="oak",
        sandbox_id="asbx_1",
    )
    assert why_turn_waits(replace(turn, servers=[leaves])) == TurnWait(
        "restore_failed", said_of="every", sandbox_id="asbx_1"
    )


@pytest.mark.parametrize("state", ["queued", "running"])
def test_a_turn_that_is_being_stopped_waits_for_nothing(state: str):
    stopped = replace(LATER_TURN, state=state, stopping=True, tried_host="runner-a")
    assert why_turn_waits(stopped) is None
    assert why_turn_waits(replace(stopped, waits_for_sign_in=True)) is None


@pytest.mark.parametrize("state", ["succeeded", "failed", "cancelled"])
def test_a_turn_that_ended_waits_for_nothing(state: str):
    assert why_turn_waits(replace(NEW, state=state, earlier=EarlierTurn("b", 1, "queued"))) is None


def test_a_returned_turn_says_when_it_is_offered_again_only_while_it_is_held_back():
    back = replace(NEW, retry_at=LATER, backing_off=True, tried_host="runner-a")
    assert why_turn_waits(back) == TurnWait("handed_back", host="runner-a", retry_at=LATER)
    assert why_turn_waits(replace(back, backing_off=False)) == TurnWait(
        "handed_back", host="runner-a"
    )


def test_a_turn_that_has_begun_waits_only_for_its_owner_to_sign_in():
    begun = replace(NEW, state="running", begun=True)
    assert why_turn_waits(begun) is None
    assert _cause(replace(begun, waits_for_sign_in=True)) == "sign_in"


@pytest.mark.parametrize(
    ("kept", "cause"),
    [
        ({"cold": True, "archives_on": False}, "archives_off"),
        ({"cold": True, "restore_waits": True}, "restore_failed"),
        ({"sandbox_busy": True}, "sandbox_busy"),
        ({"state": "running", "restoring": True, "tried_host": "runner-a"}, "restoring"),
    ],
)
def test_a_cause_about_its_sandbox_names_it(kept: dict[str, Any], cause: TurnWaitCause):
    wait = why_turn_waits(replace(LATER_TURN, sandbox_id="asbx_1", **kept))
    assert wait == TurnWait(cause, sandbox_id="asbx_1", host=kept.get("tried_host"))
    full = replace(LATER_TURN, sandbox_id="asbx_1", servers=[replace(ITS_OWN, slots_used=4)])
    assert why_turn_waits(full) == TurnWait(
        "server_full",
        said_of="only",
        host="runner-a",
        physical_host="oak",
        slots_used=4,
        slots=4,
    )


# What is asked beside the read.


class _Owners:
    """The account directory, which lets the owner use agents or not, or does not answer."""

    def __init__(self, *, allowed: bool = True, answers: bool = True) -> None:
        self.allowed, self.answers = allowed, answers

    async def agent_access(self, _user_id: str) -> AgentAccess:
        if not self.answers:
            raise OwnerDirectoryError("no answer")
        return AgentAccess(allowed=self.allowed, permissions=["agent.use"] if self.allowed else [])


@pytest.fixture(autouse=True)
def _deployment(monkeypatch):
    monkeypatch.setenv(ENV_SIGNING_SECRET, "a-signing-key-only-this-test-uses")
    monkeypatch.setattr(answer, "integer_setting", {"turns.max_running_per_user": 2}.__getitem__)
    monkeypatch.setattr(answer, "lately_refused_our_credential", lambda _host: False)


async def _asked(
    turn: WaitingTurn | None, owners: Any | None = None, *, state: str = "queued"
) -> TurnWait | None:
    pool: Any = SimpleNamespace(waiting_turn=AsyncMock(return_value=turn))
    return await answer.turn_wait(
        partial_storage(host_pool=pool), owners or _Owners(), job_id="job", state=state
    )


async def test_an_empty_signing_key_comes_before_everything(monkeypatch):
    monkeypatch.delenv(ENV_SIGNING_SECRET)
    assert await _asked(LATER_TURN, _Owners(allowed=False)) == TurnWait("not_set_up")
    running = replace(NEW, state="running", tried_host="runner-a")
    assert await _asked(running) == TurnWait("starting", host="runner-a")


@pytest.mark.parametrize("state", ["succeeded", "failed", "cancelled"])
async def test_nothing_is_read_of_a_turn_that_ended(state: str):
    pool: Any = SimpleNamespace(waiting_turn=AsyncMock())
    assert (
        await answer.turn_wait(
            partial_storage(host_pool=pool), _Owners(), job_id="job", state=state
        )
        is None
    )
    pool.waiting_turn.assert_not_awaited()


async def test_an_account_out_of_use_comes_before_its_turns():
    waits = replace(LATER_TURN, earlier=EarlierTurn("before", 1, "queued"))
    assert await _asked(waits, _Owners(allowed=False)) == TurnWait("account_out_of_use")
    # No answer is no verdict on the owner.
    assert await _asked(waits, _Owners(answers=False)) == why_turn_waits(waits)


async def test_a_server_that_refuses_the_control_plane_is_outdated(monkeypatch):
    asked: list[dict[str, Any]] = []

    def refuses(host: dict[str, Any]) -> bool:
        asked.append(host)
        return host["host"] == "runner-a"

    monkeypatch.setattr(answer, "lately_refused_our_credential", refuses)
    silent = replace(FREE, host="runner-b", heard_from=False)
    assert await _asked(replace(NEW, servers=[FREE, silent])) == TurnWait(
        "server_outdated", said_of="nearest", host="runner-a", physical_host="oak"
    )
    assert asked == [{"host": "runner-a", "sandbox_manager_url": "https://runner-a.example"}]


@pytest.mark.parametrize("fails", ["raises", "hangs"])
async def test_a_read_that_fails_leaves_the_cause_unknown(monkeypatch, fails: str):
    monkeypatch.setattr(answer, "READ_TIMEOUT_S", 0.01)

    async def waiting_turn(**_kwargs: Any) -> WaitingTurn:
        if fails == "raises":
            raise RuntimeError("database down")
        await asyncio.Event().wait()
        raise AssertionError

    pool: Any = SimpleNamespace(waiting_turn=waiting_turn)
    assert await answer.turn_wait(
        partial_storage(host_pool=pool), _Owners(), job_id="job", state="queued"
    ) == TurnWait("unknown")
    assert (
        await answer.turn_wait(
            partial_storage(host_pool=pool), _Owners(), job_id="job", state="running"
        )
        is None
    )


def test_the_page_has_words_for_every_reason_that_a_turn_is_given_back_for():
    """One without words would show its code."""
    pages = Path(__file__).resolve().parents[2] / "apps/frontend/src/app/(agents)/admin"
    words = re.findall(r"^  ([a-z_]+): '", (pages / "runs/TurnWaiting.tsx").read_text(), re.M)
    reasons = {*_RETRIES, SANDBOX_MANAGER_UNAVAILABLE} - {"a_reason_of_a_later_release"}
    assert sorted(words) == sorted(reasons)
