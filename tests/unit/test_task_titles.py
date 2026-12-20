"""Automatic names are short, read like titles, and are safe to show."""

from __future__ import annotations

import time

import pytest

from cloud_agent.task_titles import MAX_TITLE_CHARS, agent_title, fallback_title, is_warmup_title


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("\n # \n 修复  登录问题 \n More details", "修复 登录问题"),
        ("a" * 160, "a" * (MAX_TITLE_CHARS - 1) + "…"),
        ("问" * 160, "问" * (MAX_TITLE_CHARS - 1) + "…"),
        ("\n\n", "New task"),
        ("修复‮ 登录", "修复 登录"),
        ("Fix\x1b\x00\tlogin\ud800 error", "Fix login error"),
        ("修复 Café 100%_\\Bug\nprivate body-only keyword", "修复 Café 100%_\\Bug"),
        ("fix the flaky test", "fix the flaky test"),
    ],
)
def test_fallback_is_short_and_keeps_first_meaningful_line(prompt, expected):
    assert fallback_title(prompt) == expected


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        # The audit's example: a request opener, then a quoted link.
        (
            'can you take a look at this "https://rattle-lang.org/docs/examples/" '
            "and list what is missing",
            "Take a look at this rattle-lang.org/…/examples and list what is missing",
        ),
        ("https://github.com/owner/repo/issues/123", "github.com/…/issues/123"),
        ("Investigate <https://www.example.com/runs/42/>.", "Investigate example.com/runs/42"),
        ("Look at https://example.com/ please", "Look at example.com please"),
        ("Read https://example.com/guide?tab=2#setup", "Read example.com/guide"),
        ("Open https://example.com/%E4%BF%AE%E5%A4%8D/%E2%80%AE", "Open example.com/修复"),
        ("See [the design doc](https://example.com/a/b/design.md)", "See the design doc"),
        ("Fix (see https://example.com/a/b), then test", "Fix (see example.com/…/b), then test"),
    ],
)
def test_a_link_becomes_its_host_and_last_path_segment(prompt, expected):
    assert fallback_title(prompt) == expected


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("Hi! Can you fix the login bug? It started yesterday.", "Fix the login bug"),
        ("Hi Claude, please add a dark mode toggle.", "Add a dark mode toggle"),
        ("Could you please check iOS builds?", "Check iOS builds"),
        ("I'd like you to refactor the scheduler", "Refactor the scheduler"),
        ("I need to rotate the deploy key", "Rotate the deploy key"),
        ("Help me understand how a host is picked", "Understand how a host is picked"),
        ("Please, investigate the flaky test", "Investigate the flaky test"),
        ("请帮我修复登录问题。然后运行测试", "修复登录问题"),
        ("帮我们看看这个问题", "帮我们看看这个问题"),
        ("Why does login fail? It worked yesterday.", "Why does login fail?"),
        ("Hello world", "Hello world"),
        ("Hey there!", "Hey there!"),
        ("Helper functions are slow", "Helper functions are slow"),
        ("Pleased users report a crash", "Pleased users report a crash"),
        # A file or project name that starts with a greeting word is not a greeting.
        ("hello.py prints nothing", "hello.py prints nothing"),
        ("hello-world example fails to build", "hello-world example fails to build"),
        ("Hi-C contact maps look wrong", "Hi-C contact maps look wrong"),
        ("Hi—can you fix the build?", "Fix the build"),
    ],
)
def test_a_request_opener_is_dropped_and_a_question_kept(prompt, expected):
    assert fallback_title(prompt) == expected


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("Fix the parser. Then add tests for it.", "Fix the parser"),
        ("Use a library, e.g. React. Then add tests.", "Use a library, e.g. React"),
        ("Bump version to 1.2.3 and release", "Bump version to 1.2.3 and release"),
        ("- [ ] Update `README.md` with **install** steps", "Update README.md with install steps"),
        ("## Context\nThe export job fails", "Context"),
        ("> Fix the importer\nmore", "Fix the importer"),
        ("1. Rename the table", "Rename the table"),
        ("```python\nprint(1)\n```\nWhy does this print 1?", "Why does this print 1?"),
        ('"Fix the parser"', "Fix the parser"),
        ("“Fix the parser", "Fix the parser"),
        ("Check the users' profile page", "Check the users' profile page"),
        ('Rename "old" to "new"', 'Rename "old" to "new"'),
        # Two quoted phrases at the ends do not wrap the sentence.
        ('"Session expired" shows after "login"', '"Session expired" shows after "login"'),
        ('"Add" button should read "Save"', '"Add" button should read "Save"'),
        ("「修复」和「测试」", "「修复」和「测试」"),
        ("#123 crashes on start", "#123 crashes on start"),
        ("```\nonly code\n```", "New task"),
    ],
)
def test_the_title_is_the_first_sentence_without_markup_or_quotes(prompt, expected):
    assert fallback_title(prompt) == expected


def test_a_long_sentence_is_cut_at_a_word_end():
    prompt = (
        "Refactor the scheduler so that it handles retries with exponential backoff "
        "and jitter across every host in the pool"
    )
    title = fallback_title(prompt)
    assert len(title) <= MAX_TITLE_CHARS
    assert (
        title == "Refactor the scheduler so that it handles retries with exponential backoff and…"
    )
    assert prompt.startswith(title.removesuffix("…"))


def test_only_the_start_of_the_prompt_outside_code_is_searched():
    """A title is taken while the request that creates the conversation waits."""
    assert fallback_title("#\n" * 5000 + "Fix the importer") == "New task"
    assert fallback_title("```\n" + "x = 1\n" * 20_000 + "```\nFix it") == "Fix it"


@pytest.mark.parametrize(
    "prompt",
    [
        "[" * 100_000,
        "[](" * 33_000,
        "**a " * 25_000,
        "e.g. A " * 14_000,
        "> " * 50_000,
        ("[" * 1000 + "\n") * 100,
    ],
)
def test_markup_that_never_closes_takes_no_longer_than_the_prompt_is_long(prompt):
    # A pattern that searches the rest of the line from every opening bracket,
    # bold marker or abbreviation takes tens of seconds on each of these.
    started = time.monotonic()
    fallback_title(prompt)
    assert time.monotonic() - started < 2


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("⏳ The model is starting up — this takes about 14 minutes. Please wait…", True),
        ('"⏳ The model is starting up', True),
        ("Investigate model startup", False),
        (None, False),
    ],
)
def test_a_warmup_banner_is_recognized_and_a_real_title_is_not(value, expected):
    assert is_warmup_title(value) is expected


@pytest.mark.parametrize(
    ("reported", "expected"),
    [
        ("Rattle language examples", "Rattle language examples"),
        ('"Fix the login redirect."', "Fix the login redirect"),
        ('"Fix login" vs "Fix logout"', '"Fix login" vs "Fix logout"'),
        ("  修复\u200b登录问题。 ", "修复登录问题"),
        ("\n\nRattle examples\nsecond line", "Rattle examples"),
        ("Fix\x00 the\u202e login\x07", "Fix the login"),
        ("word " * 40, ("word " * 15).strip() + "…"),
        ("⏳ The model is starting up, please wait", None),
        ("...", None),
        ("  \n\t", None),
        ("", None),
        (None, None),
        (42, None),
    ],
)
def test_an_agents_name_for_its_session_is_tidied_as_a_title(reported, expected):
    """Kept as the agent wrote it, first line only, without what a title does not need."""
    assert agent_title(reported) == expected
