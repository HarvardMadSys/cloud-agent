"""Insights count the owner's own recent requests; they are not memory."""

from __future__ import annotations

from cloud_agent.insights.work_insights import ACTIVITY_LIMIT, build_insights


def test_english_requests_produce_focus_areas_and_suggestions():
    insights = build_insights(
        "alice",
        [
            "Fix the login page crash on Safari",
            "Add a dark mode toggle to the React settings page",
            "Fix the flaky test in test_runner.py and run pytest to verify",
            "Review PR 612",
        ],
    )
    assert insights.focus_areas[0] == "Reliability and debugging"
    assert "Testing" in insights.focus_areas
    assert [suggestion.id for suggestion in insights.suggestions] == [
        "acceptance-checks",
        "verification",
        "reproduction",
    ]


def test_each_suggestion_gives_its_count_and_says_one_in_the_singular():
    one = build_insights("alice", ["Fix the login page crash on Safari"])
    assert [(item.id, item.count, item.reason) for item in one.suggestions] == [
        ("acceptance-checks", 1, "1 recent change request did not include clear success checks."),
        ("verification", 1, "1 recent change request did not mention verification."),
        ("reproduction", 1, "1 recent request mentioned failures without reproduction steps."),
    ]
    two = build_insights("alice", ["Fix the crash", "Add a button"])
    assert [(item.id, item.count) for item in two.suggestions] == [
        ("acceptance-checks", 2),
        ("verification", 2),
        ("reproduction", 1),
    ]
    assert two.suggestions[0].reason == (
        "2 recent change requests did not include clear success checks."
    )
    reviews = build_insights("alice", ["Review PR 612", "Audit the login flow"])
    assert [(item.id, item.count, item.reason) for item in reviews.suggestions] == [
        ("review-scope", 2, "You requested reviews or audits in 2 recent messages."),
    ]


def test_quoted_text_and_code_never_count():
    insights = build_insights("alice", ["> fix the crash\n```\nfix bug test\n```"])
    assert insights.focus_areas == [] and insights.suggestions == []


def test_the_avatar_keeps_its_companion_and_reflects_recent_work():
    plain = build_insights("alice", [])
    busy = build_insights("alice", ["Fix the backend API error"] * (ACTIVITY_LIMIT + 5))
    assert plain.avatar.data_url != busy.avatar.data_url
    assert plain.avatar.data_url == build_insights("alice", []).avatar.data_url
