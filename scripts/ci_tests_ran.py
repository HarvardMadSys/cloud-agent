"""Fail unless every test in a pytest junit report actually ran.

    uv run python scripts/ci_tests_ran.py "${RUNNER_TEMP}/report.xml"

pytest exits 0 when every test skips, so a renamed variable or a missing image
would turn an external check into a green step that ran nothing. A skipped test
or an empty report fails this; an expected failure ran, so it does not.

    uv run python scripts/ci_tests_ran.py --min 100 --running-skips-only "${RUNNER_TEMP}/dbtest.xml"

The database tier needs a floor, for a `-m` that stops selecting it. It ignores
modules skipped at collection, because it imports every test module to select by
marker; junit gives those skips no type.

    uv run python scripts/ci_tests_ran.py --accept "needs root" "${RUNNER_TEMP}/unit.xml"

The unit tier has tests no runner can run. Each `--accept` names a part of the
reason they give, and a test that skipped for another reason still fails this.
"""

from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence


def _reason(skip: ET.Element) -> str:
    # A module skipped at collection has its reason only in the text.
    return skip.get("message", "") if skip.get("type") else (skip.text or "")


def declined(
    report: Path, *, running_only: bool = False, accepted: Sequence[str] = ()
) -> tuple[int, list[str]]:
    """Count the report's test cases and name every one that skipped, after its reason.

    Not those whose reason contains one of `accepted`.
    """
    ignored = {"pytest.xfail", None} if running_only else {"pytest.xfail"}
    cases = list(ET.parse(report).getroot().iter("testcase"))
    skipped = [
        f"{_reason(skip)}: {case.get('classname', '')}::{case.get('name', '')}"
        for case in cases
        for skip in case.findall("skipped")
        if skip.get("type") not in ignored and not any(part in _reason(skip) for part in accepted)
    ]
    return len(cases), skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reports", nargs="+", type=Path, help="files written by --junitxml")
    parser.add_argument(
        "--min", type=int, default=1, metavar="N", help="fail a report with fewer than N tests"
    )
    parser.add_argument(
        "--running-skips-only",
        action="store_true",
        help="count only tests that skipped while running, not modules skipped at collection",
    )
    parser.add_argument(
        "--accept",
        action="append",
        default=[],
        metavar="REASON",
        help="let a test skip whose reason contains this",
    )
    args = parser.parse_args(argv)
    failed = False
    for report in args.reports:
        ran, skipped = declined(report, running_only=args.running_skips_only, accepted=args.accept)
        print(f"{report}: {ran} collected, {len(skipped)} skipped")
        if not ran:
            print(f"{report}: no test ran", file=sys.stderr)
            failed = True
        elif ran < args.min:
            print(f"{report}: only {ran} ran, fewer than the {args.min} expected", file=sys.stderr)
            failed = True
        for name in skipped:
            print(f"{report}: {name} skipped; what it needs never arrived", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
