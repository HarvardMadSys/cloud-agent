"""Reading the goal report out of a turn's final message."""

from __future__ import annotations

import itertools
import json
import re
import time
from pathlib import Path

import pytest

from cloud_agent.domain.goals import GoalReport, GoalReportEnvelope
from cloud_agent.goals.models import MAX_REASON_CHARS
from cloud_agent.goals.report import (
    GOAL_REPORT_FENCE,
    MAX_EVIDENCE_CHARS,
    MAX_EVIDENCE_ITEMS,
    MAX_REPORT_BYTES,
    REPORT_VERSION,
    _closing_fence,
    invalid,
    parse_goal_report,
)

_FENCE = f"```{GOAL_REPORT_FENCE}"
REPO_ROOT = Path(__file__).resolve().parents[2]
#: What takes the report out of the message for Chat, by the same rules.
_PAGE_READER = REPO_ROOT / "apps/frontend/src/components/features/agents/goal/goalReport.ts"


def block(document: str, *, tail: str = "") -> str:
    """A final message whose last content is one fenced report block."""
    return f"Worked on it.\n\n{_FENCE}\n{document}\n```{tail}"


def document(**fields: object) -> str:
    """A report document, with the caller's fields overlaid."""
    return json.dumps(
        {
            "version": REPORT_VERSION,
            "outcome": "complete",
            "reason": "pytest: 42 passed",
            **fields,
        }
    )


def report(**fields: object) -> str:
    """A block holding a report document."""
    return block(document(**fields))


def refused(text: str, code: str) -> None:
    """Assert a message is refused for exactly one machine-readable reason."""
    parsed = parse_goal_report(text)
    assert parsed.result == "invalid", parsed
    assert parsed.detail is not None
    assert parsed.detail.split(":", 1)[0] == code, parsed.detail


def test_missing_and_empty_text_are_both_absent():
    """``None`` means the turn said nothing, which is not a report attempt."""
    for text in (None, "", "   \n"):
        assert parse_goal_report(text).result == "absent"


def test_a_valid_complete_report_is_read_with_its_evidence():
    """The reason and each evidence item are trimmed."""
    parsed = parse_goal_report(
        report(
            reason="  pytest: 42 passed  ",
            evidence=["  pytest -q, exit 0  ", "git status clean"],
        )
    )
    assert parsed.result == "valid"
    assert parsed.report == GoalReport(
        outcome="complete",
        reason="pytest: 42 passed",
        evidence=("pytest -q, exit 0", "git status clean"),
    )


def test_a_valid_needs_input_report_is_read():
    """Evidence is optional: a report without it reads with empty evidence."""
    parsed = parse_goal_report(
        report(outcome="needs_input", reason="which region should I deploy to?")
    )
    assert parsed.result == "valid"
    assert parsed.report == GoalReport(
        outcome="needs_input", reason="which region should I deploy to?"
    )


def test_whitespace_after_the_block_is_not_trailing_content():
    parsed = parse_goal_report(block(document(), tail="\n   \n"))
    assert parsed.result == "valid"


def test_whitespace_after_the_opening_fence_is_tolerated():
    parsed = parse_goal_report(f"Done.\n\n{_FENCE}   \n{document()}\n```\n")
    assert parsed.result == "valid"


def test_a_run_of_backticks_inside_the_payload_does_not_close_the_block():
    """The body is JSON; a fence inside a string is part of the value it sits in."""
    evidence = "grep -n '```' notes.md"
    parsed = parse_goal_report(report(evidence=[evidence]))

    assert parsed.result == "valid"
    assert parsed.report is not None
    assert parsed.report.evidence == (evidence,)


def test_two_blocks_are_refused():
    """The protocol allows exactly one statement of the outcome."""
    refused(f"{report()}\n\n{report()}", "duplicate_block")


def test_a_block_that_never_closes_is_refused():
    refused(f"Done.\n\n{_FENCE}\n{json.dumps({'version': 1})}\n", "unclosed_block")


def test_a_fence_with_an_info_string_is_refused():
    """Only the bare fence opens a block; an invented suffix means guessing."""
    for suffix in ("json", " python", "jsonc"):
        refused(f"Done.\n\n{_FENCE}{suffix}\n{document()}\n```", "unclosed_block")


def test_the_fence_quoted_in_prose_is_not_a_report():
    """Echoing the instruction is not making a report, and it still has no block."""
    refused(f"Use the {_FENCE} fence when you finish.", "unclosed_block")


def test_content_after_the_block_is_refused():
    """The block has to be last, or a reader cannot tell which statement was final."""
    refused(block(document(), tail="\nThat is all."), "trailing_content")


def test_an_oversized_payload_is_refused():
    refused(block("x" * (MAX_REPORT_BYTES + 1)), "too_large")


def test_a_payload_that_is_not_json_is_refused():
    refused(block("reason: all done"), "malformed_json")


def test_a_payload_that_is_not_an_object_is_refused():
    for payload in ("[]", '"complete"', "null", "42"):
        refused(block(payload), "malformed_json")


def test_a_duplicate_key_is_refused_and_names_the_key():
    refused(
        block('{"version":1,"outcome":"complete","reason":"done","reason":"done again"}'),
        "duplicate_key",
    )


def test_an_unknown_field_is_refused_and_names_the_field():
    refused(report(blocked=True), "unknown_field")


def test_a_missing_required_field_is_refused_and_names_the_field():
    refused(block(json.dumps({"version": 1, "outcome": "complete"})), "missing_field")


def test_a_wrong_version_is_refused():
    for version in (2, 0, "1", None, True):
        refused(report(version=version), "bad_version")


def test_an_unknown_outcome_is_refused():
    for outcome in ("blocked", "CONTINUE", "done", None, 1):
        refused(report(outcome=outcome), "bad_outcome")


def test_a_reason_that_is_empty_or_not_text_is_refused():
    for reason in ("", "   ", None, 7, ["done"]):
        refused(report(reason=reason), "bad_reason")


def test_a_reason_longer_than_the_bound_is_refused_not_truncated():
    refused(report(reason="x" * (MAX_REASON_CHARS + 1)), "bad_reason")


def test_more_evidence_items_than_the_bound_is_refused():
    refused(report(evidence=["cmd"] * (MAX_EVIDENCE_ITEMS + 1)), "bad_evidence")


def test_an_over_long_evidence_item_is_refused():
    refused(report(evidence=["x" * (MAX_EVIDENCE_CHARS + 1)]), "bad_evidence")


def test_a_non_text_evidence_item_is_refused():
    for item in (7, None, {"cmd": "pytest"}, ["pytest"]):
        refused(report(evidence=[item]), "bad_evidence")


def test_evidence_that_is_not_a_list_is_refused():
    refused(report(evidence="pytest -q"), "bad_evidence")


def test_the_envelope_carries_what_was_read_and_nothing_on_a_refusal():
    """The finish request's shape: the report, or the reason there is none."""
    source = report(reason="pytest: 42 passed", evidence=["pytest -q"])
    envelope = GoalReportEnvelope.from_parsed(parse_goal_report(source), source_digest="abc123")
    assert (envelope.parse_result, envelope.outcome, envelope.reason) == (
        "valid",
        "complete",
        "pytest: 42 passed",
    )
    assert envelope.evidence == ["pytest -q"]
    assert envelope.source_digest == "abc123"

    refused_envelope = GoalReportEnvelope.from_parsed(invalid("malformed_json"), source_digest=None)
    assert (refused_envelope.parse_result, refused_envelope.detail) == (
        "invalid",
        "malformed_json",
    )
    assert refused_envelope.outcome is None and refused_envelope.reason is None


def test_a_message_full_of_backticks_is_read_in_linear_time():
    """The scan copies no tail per fence; the bound is far above a linear scan's milliseconds."""
    text = f"{_FENCE}\n" + "```x" * 100_000
    started = time.perf_counter()
    refused(text, "unclosed_block")
    assert time.perf_counter() - started < 1.0


def test_the_closing_fence_is_the_first_one_alone_on_its_line():
    """Equivalent to reading the whole rest of the line after each fence."""

    def by_definition(text: str, search_from: int) -> int:
        index = text.find("```", search_from)
        while index != -1:
            if not text[index + 3 :].split("\n", 1)[0].strip():
                return index
            index = text.find("```", index + 3)
        return -1

    # "\r", "\v" and "\u2028" are blank but end no line here: only "\n" does.
    parts = ("```", "`", "\n", " ", "x", "\r", "\v", "\u2028")
    for length in range(6):
        for combination in itertools.product(parts, repeat=length):
            text = "".join(combination)
            for search_from in (0, 2):
                assert _closing_fence(text, search_from) == by_definition(text, search_from), text


_SHARED = json.loads((REPO_ROOT / "tests/fixtures/goal_reports.json").read_text(encoding="utf-8"))


def _written_out(value: str) -> str:
    """``<x*3>`` in the shared cases stands for ``xxx``."""
    return re.sub(r"<(.)\*(\d+)>", lambda match: match[1] * int(match[2]), value)


@pytest.mark.parametrize("case", _SHARED["cases"], ids=lambda case: case["name"])
def test_the_cases_shared_with_the_page(case):
    """The page reads the same cases (``goalReport.test.ts``), so Chat hides what counts here."""
    parsed = parse_goal_report(_written_out(case["text"]))

    if case["report"] is None:
        assert parsed.report is None
    else:
        assert parsed.report == GoalReport(
            outcome=case["report"]["outcome"],
            reason=_written_out(case["report"]["reason"]),
            evidence=tuple(_written_out(item) for item in case["report"]["evidence"]),
        )


def test_the_page_reads_by_the_same_limits():
    """A limit changed here alone would show the protocol in Chat, or hide what is refused."""
    source = _PAGE_READER.read_text(encoding="utf-8")
    for name, value in {
        "FENCE": repr(_FENCE),
        "VERSION": REPORT_VERSION,
        "MAX_BYTES": MAX_REPORT_BYTES,
        "MAX_REASON": MAX_REASON_CHARS,
        "MAX_ITEMS": MAX_EVIDENCE_ITEMS,
        "MAX_ITEM": MAX_EVIDENCE_CHARS,
    }.items():
        assert f"const {name} = {value};" in source
