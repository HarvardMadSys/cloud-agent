"""Reading the goal report out of a turn's final message."""

from __future__ import annotations

import itertools
import json
import re
import time
from pathlib import Path

from cloud_agent.application.goals.report import (
    GOAL_REPORT_FENCE,
    MAX_EVIDENCE_CHARS,
    MAX_EVIDENCE_ITEMS,
    MAX_REPORT_BYTES,
    REPORT_VERSION,
    _closing_fence,
    invalid,
    parse_goal_report,
)
from cloud_agent.domain.goals import MAX_REASON_CHARS, GoalReport, GoalReportEnvelope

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


def test_missing_and_empty_text_are_both_absent():
    """``None`` means the turn said nothing, which is not a report attempt."""
    for text in (None, "", "   \n"):
        assert parse_goal_report(text).result == "absent"


def test_each_refusal_says_what_is_wrong():
    """The cases shared with the page say what is refused; only the reason is read here."""
    refusals = {
        # The protocol allows exactly one statement of the outcome.
        "duplicate_block": [f"{report()}\n\n{report()}"],
        # Only the bare fence opens a block, and quoting it in prose is no report.
        "unclosed_block": [
            f"Done.\n\n{_FENCE}\n{document()}\n",
            *(f"Done.\n\n{_FENCE}{suffix}\n{document()}\n```" for suffix in ("json", " python")),
            f"Use the {_FENCE} fence when you finish.",
        ],
        "trailing_content": [block(document(), tail="\nThat is all.")],
        "too_large": [block("x" * (MAX_REPORT_BYTES + 1))],
        "malformed_json": [
            block(payload) for payload in ("reason: all done", "[]", '"complete"', "null", "42")
        ],
        "duplicate_key": [
            block('{"version":1,"outcome":"complete","reason":"done","reason":"done again"}')
        ],
        "unknown_field": [report(blocked=True)],
        "missing_field": [block(json.dumps({"version": 1, "outcome": "complete"}))],
        "bad_version": [report(version=version) for version in (2, 0, "1", None, True)],
        "bad_outcome": [
            report(outcome=outcome) for outcome in ("blocked", "CONTINUE", "done", None, 1)
        ],
        "bad_reason": [
            report(reason=reason)
            for reason in ("", "   ", None, 7, ["done"], "x" * (MAX_REASON_CHARS + 1))
        ],
        "bad_evidence": [
            report(evidence=evidence)
            for evidence in (
                ["cmd"] * (MAX_EVIDENCE_ITEMS + 1),
                ["x" * (MAX_EVIDENCE_CHARS + 1)],
                *([item] for item in (7, None, {"cmd": "pytest"}, ["pytest"])),
                "pytest -q",
            )
        ],
    }
    wrong = []
    for code, texts in refusals.items():
        for text in texts:
            parsed = parse_goal_report(text)
            if parsed.result != "invalid" or (parsed.detail or "").split(":", 1)[0] != code:
                wrong.append((code, text[:200], parsed))
    assert wrong == []


def test_the_envelope_carries_what_was_read_and_nothing_on_a_refusal():
    """The finish request's shape: the report, or the reason there is none."""
    source = report(reason="pytest: 42 passed", evidence=["pytest -q"])
    envelope = GoalReportEnvelope.from_parsed(parse_goal_report(source))
    assert (envelope.parse_result, envelope.outcome, envelope.reason) == (
        "valid",
        "complete",
        "pytest: 42 passed",
    )

    refused_envelope = GoalReportEnvelope.from_parsed(invalid("malformed_json"))
    assert (refused_envelope.parse_result, refused_envelope.detail) == (
        "invalid",
        "malformed_json",
    )
    assert refused_envelope.outcome is None and refused_envelope.reason is None


def test_a_message_full_of_backticks_is_read_in_linear_time():
    """The scan copies no tail per fence; the bound is far above a linear scan's milliseconds."""
    text = f"{_FENCE}\n" + "```x" * 100_000
    started = time.perf_counter()
    assert parse_goal_report(text).detail.startswith("unclosed_block")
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


def test_the_cases_shared_with_the_page():
    """The page reads the same cases (``goalReport.test.ts``), so Chat hides what counts here."""
    read, expected = {}, {}
    for case in _SHARED["cases"]:
        parsed = parse_goal_report(_written_out(case["text"]))
        read[case["name"]] = (parsed.report, parsed.result == "valid")
        said = case["report"]
        expected[case["name"]] = (
            said
            and GoalReport(
                outcome=said["outcome"],
                reason=_written_out(said["reason"]),
                evidence=tuple(_written_out(item) for item in said["evidence"]),
            ),
            said is not None,
        )
    assert read == expected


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
