"""What a process remembers about accounts' own caps on running turns."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from tests.support.storage import partial_storage

from cloud_agent.application import running_turn_exceptions as exceptions
from cloud_agent.domain.accounts import MAX_RUNNING_TURNS
from cloud_agent.settings import SETTINGS_BY_KEY
from cloud_agent.workers.running_turn_exceptions import run_running_turn_exceptions


@pytest.fixture(autouse=True)
def _forgotten():
    exceptions.forget_running_turn_exceptions()
    yield
    exceptions.forget_running_turn_exceptions()


def _accounts(*answers):
    return SimpleNamespace(running_turn_exceptions_exist=AsyncMock(side_effect=answers))


async def test_until_the_first_read_an_exception_may_exist():
    assert exceptions.running_turn_exceptions_may_exist() is True
    accounts = _accounts(False, True)
    await exceptions.refresh_running_turn_exceptions(partial_storage(local_accounts=accounts))
    assert exceptions.running_turn_exceptions_may_exist() is False
    await exceptions.refresh_running_turn_exceptions(partial_storage(local_accounts=accounts))
    assert exceptions.running_turn_exceptions_may_exist() is True


async def test_a_failed_read_keeps_the_last_answer():
    accounts = _accounts(False, OSError("down"))
    await exceptions.refresh_running_turn_exceptions(partial_storage(local_accounts=accounts))
    with pytest.raises(OSError, match="down"):
        await exceptions.refresh_running_turn_exceptions(partial_storage(local_accounts=accounts))
    assert exceptions.running_turn_exceptions_may_exist() is False


async def test_a_read_begun_before_an_exception_was_saved_does_not_hide_it():
    async def exist() -> bool:
        exceptions.running_turn_exception_saved()
        return False

    await exceptions.refresh_running_turn_exceptions(
        partial_storage(local_accounts=SimpleNamespace(running_turn_exceptions_exist=exist))
    )
    assert exceptions.running_turn_exceptions_may_exist() is True


async def test_the_pass_reads_at_once_survives_a_failure_and_forgets_when_it_stops():
    read = asyncio.Event()

    async def exist() -> bool:
        exist.calls += 1
        if exist.calls == 1:
            raise OSError("down")
        if exist.calls == 3:
            read.set()
        return False

    exist.calls = 0
    storage = SimpleNamespace(local_accounts=SimpleNamespace(running_turn_exceptions_exist=exist))
    task = asyncio.create_task(run_running_turn_exceptions(storage, interval_seconds=0))
    await asyncio.wait_for(read.wait(), timeout=5)
    assert exceptions.running_turn_exceptions_may_exist() is False
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert exceptions.running_turn_exceptions_may_exist() is True


def test_an_accounts_cap_may_be_as_high_as_the_deployments():
    assert SETTINGS_BY_KEY["turns.max_running_per_user"].maximum == MAX_RUNNING_TURNS


def test_the_deployment_runs_four_turns_of_one_user_by_default():
    setting = SETTINGS_BY_KEY["turns.max_running_per_user"]

    assert setting.default == 4
    assert setting.minimum == 0
