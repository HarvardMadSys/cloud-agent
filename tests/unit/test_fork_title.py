"""A copy's title says which run it came from and whether it is a Fork or a rewind (#1690)."""

from __future__ import annotations

from cloud_agent.storage.repositories.session_fork import fork_title


def test_a_fork_and_a_rewind_of_one_task_do_not_share_a_title() -> None:
    fork = fork_title("Fix the parser", turn_no=2, rewind=False)
    rewind = fork_title("Fix the parser", turn_no=2, rewind=True)

    assert fork == "Fix the parser (fork of run 2)"
    assert rewind == "Fix the parser (rewind to run 2)"


def test_forks_of_different_runs_do_not_share_a_title() -> None:
    assert fork_title("Fix the parser", turn_no=1, rewind=False) != fork_title(
        "Fix the parser", turn_no=3, rewind=False
    )


def test_a_long_title_is_cut_before_the_suffix() -> None:
    title = fork_title("x" * 160, turn_no=12, rewind=True)

    assert len(title) == 160
    assert title.endswith(" (rewind to run 12)")
