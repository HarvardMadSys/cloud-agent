"""The indexes of the given-up rows, against the constants that say which rows those are.

The migration repeats the constants as text, because it has to stay as it was released. PostgreSQL
leaves an index out of a read that asks for other rows than it holds, and the figures are then right
but read the whole table. So when a comparison fails here, a new migration has to build the index
again, and this module reads that one.
"""

from __future__ import annotations

import importlib.util
from typing import Any, get_args

import pytest
from tests.support.migrations import REPO

from cloud_agent.application.compute.compute_steps import _RETRIED_BY_HAND
from cloud_agent.domain.goals import GoalPauseReason
from cloud_agent.domain.sandbox_group import DeletionState
from cloud_agent.schemas.accounts import BroadcastEntry
from cloud_agent.storage._sql.environment_claims import ENVIRONMENT_RUN_FIGURES_SQL
from cloud_agent.storage._sql.environment_runs import ENV_RUN_MAX_CLAIMS
from cloud_agent.storage._sql.sandbox_transitions import DELETION_FIGURES_SQL
from cloud_agent.storage.repositories.account_broadcasts import BROADCAST_FIGURES_SQL
from cloud_agent.storage.repositories.compute.operations import OPERATION_FIGURES_SQL
from cloud_agent.storage.repositories.goal_wakeups import WAKEUP_FIGURES_SQL


def _state(value: str, vocabulary: Any) -> str:
    """``value`` as SQL text, once it is still one of ``vocabulary``."""
    assert value in get_args(vocabulary)
    return f"'{value}'"


_BROADCAST_STATUS = BroadcastEntry.model_fields["status"].annotation
#: Index -> the rows it has to hold, and the figures that read them.
_GIVEN_UP = {
    "idx_compute_operations_stopped": (
        f"state IN ({', '.join(f"'{state}'" for state in sorted(_RETRIED_BY_HAND))})",
        OPERATION_FIGURES_SQL,
    ),
    "idx_agent_sandboxes_deletion_failed": (
        f"deletion_state = {DeletionState.FAILED.sql}",
        DELETION_FIGURES_SQL,
    ),
    "idx_agent_threads_goal_not_scheduled": (
        f"goal_pause_reason = {_state('scheduling_failed', GoalPauseReason)}",
        WAKEUP_FIGURES_SQL,
    ),
    "idx_agent_local_broadcasts_failed": (
        f"status = {_state('failed', _BROADCAST_STATUS)}",
        BROADCAST_FIGURES_SQL,
    ),
    "idx_agent_environment_runs_not_started": (
        f"state = 'failed' AND lease_generation >= {ENV_RUN_MAX_CLAIMS}",
        ENVIRONMENT_RUN_FIGURES_SQL,
    ),
}


def _indexes() -> dict[str, str]:
    """What each index of the migration covers, by name."""
    versions = REPO / "apps" / "backend" / "migrations" / "versions"
    (path,) = versions.glob("*_given_up_indexes.py")
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.INDEXES


def test_every_index_is_compared() -> None:
    assert _indexes().keys() == _GIVEN_UP.keys()


@pytest.mark.parametrize("name", _GIVEN_UP)
def test_an_index_holds_the_rows_that_count_as_given_up_today(name) -> None:
    rows, figures = _GIVEN_UP[name]
    _table, _where, predicate = _indexes()[name].partition(" WHERE ")
    assert predicate == rows
    assert f"WHERE {rows}" in figures, "the figures read other rows than the index holds"
