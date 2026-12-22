#!/usr/bin/env python3
"""Fail when a translated docs page has silently reverted to English.

Sphinx falls back to English for any string it cannot translate, so the build
stays clean under ``-W``. The checks:

``fuzzy``
    The English sentence, its lookup key, changed, and Sphinx no longer uses the
    old translation. Update the entry or delete it.
``missing catalog``
    A page was added without running ``make docs-translate``.
``stale``
    An English sentence was edited without running ``make docs-translate``.
    Found by comparing the fresh ``.pot`` templates with the catalogs.
``block start``
    A ``msgstr`` that opens with an unescaped ``1. ``, ``- ``, ``# `` or ``> ``
    parses as a list or a heading, and Sphinx drops it. Escape the marker
    (``1\\. ``).
``structure``
    Markup lost in translation: emphasis next to CJK punctuation, a dropped
    heading, a translated link target. Found by comparing the built trees.
``search index``
    The zh_CN index holds Chinese terms, and each language's search script binds
    a stemmer class it defines (Sphinx 9.1 binds one that nothing defines).

A translation that renders wrong fails on every page. One that is only behind
its English fails on :data:`STRICT_PAGES` and is a warning elsewhere.

    python scripts/check_docs_translations.py docs/build/html docs/developer/locale \\
        --gettext-dir docs/gettext

Stdlib only: the docs CI job installs Sphinx and nothing else.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

# A .po string literal. `"[^"]*"` would split an entry that contains \".
_PO_STRING = r'"(?:[^"\\]|\\.)*"'
_PO_ENTRY = re.compile(rf"((?:#[^\n]*\n)*)msgid ((?:{_PO_STRING}\n)+)msgstr ((?:{_PO_STRING}\n)+)")

# The rendered body, without the theme's own translated chrome. Sliced by index:
# a non-greedy match stops at the first nested close, and once compared about a
# twelfth of each page.
_BODY_START = 'itemprop="articleBody"'
_BODY_END = "<footer"


def _body(text: str) -> str:
    """Return the article body, or the whole document when the theme changes."""
    start = text.find(_BODY_START)
    if start < 0:
        return text
    end = text.find(_BODY_END, start)
    return text[start:end] if end > start else text[start:]


_TAGS = re.compile(r"<(code|strong|em|a|li|table|h1|h2|h3)[ >]")
_CODE_TEXT = re.compile(r"<code[^>]*>(.*?)</code>", re.S)
_HREF = re.compile(r'href="([^"]+)"')


def _po_entries(text: str) -> list[tuple[str, str, str]]:
    """Return ``(comments, msgid, msgstr)`` for every entry in a catalog."""
    out = []
    for match in _PO_ENTRY.finditer(text):
        parts = []
        for chunk in match.group(2), match.group(3):
            joined = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', chunk))
            parts.append(joined.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\"))
        out.append((match.group(1), parts[0], parts[1]))
    return out


# Pages Sphinx generates, which have no catalog.
NON_PAGE_STEMS = {"genindex", "search", "py-modindex"}

#: The pages a newcomer reads first, whose translation must keep up.
STRICT_PAGES = frozenset({"index", "development", "code-structure", "security", "contributing"})

#: A problem tied to one page: ``(page stem, message)``.
PageProblem = tuple[str, str]


def check_catalogs(locale_dir: Path) -> list[PageProblem]:
    """Report fuzzy entries, which Sphinx silently renders as English."""
    problems = []
    for po in sorted(locale_dir.rglob("*.po")):
        for comments, msgid, _ in _po_entries(po.read_text(encoding="utf-8")):
            if not msgid or "fuzzy" not in comments:
                continue
            excerpt = " ".join(msgid.split())[:70]
            problems.append(
                (
                    po.stem,
                    f"{po}: fuzzy entry renders as English -- {excerpt!r}\n"
                    f"    Update or delete the translation, then drop the `#, fuzzy` line.",
                )
            )
    return problems


def check_coverage(build_dir: Path, locale_dir: Path, languages: list[str]) -> list[PageProblem]:
    """Report pages a language has no catalog for, which render fully in English.

    A language with no catalogs at all is reported against ``index``, a strict
    page.
    """
    problems = []
    pages = {p.stem for p in build_dir.glob("*.html")} - NON_PAGE_STEMS
    for lang in languages:
        messages = locale_dir / lang / "LC_MESSAGES"
        if not messages.is_dir():
            problems.append(("index", f"{messages}: no catalogs for a language the site publishes"))
            continue
        have = {p.stem for p in messages.glob("*.po")}
        for page in sorted(pages - have):
            problems.append(
                (
                    page,
                    f"{messages}/{page}.po: missing, so the whole page renders in English\n"
                    f"    Run `make docs-translate DOCS_LANG={lang}`.",
                )
            )
    return problems


# A msgstr that starts with one of these re-parses as a block construct.
_BLOCK_START = re.compile(r"^(?:\d+[.)] |[-*+] |#{1,6} |> )")


def check_block_starts(locale_dir: Path) -> list[str]:
    """Report translations Sphinx will drop because they re-parse as a block."""
    problems = []
    for po in sorted(locale_dir.rglob("*.po")):
        for _, msgid, msgstr in _po_entries(po.read_text(encoding="utf-8")):
            if not msgid or not msgstr:
                continue
            # Even when the msgid starts with `1. ` too, as a numbered heading's
            # does: that is the broken case. A real list item's msgid has no
            # marker.
            if _BLOCK_START.match(msgstr):
                excerpt = " ".join(msgstr.split())[:60]
                problems.append(
                    f"{po}: translation starts with a block marker, so Sphinx "
                    f"drops it and renders the English -- {excerpt!r}\n"
                    f"    Escape it, e.g. `1\\. ` for a numbered heading."
                )
    return problems


def check_staleness(gettext_dir: Path, locale_dir: Path, languages: list[str]) -> list[PageProblem]:
    """Report source strings no catalog entry matches, which render in English."""
    problems = []
    for pot in sorted(gettext_dir.rglob("*.pot")):
        wanted = {msgid for _, msgid, _ in _po_entries(pot.read_text(encoding="utf-8")) if msgid}
        for lang in languages:
            po = locale_dir / lang / "LC_MESSAGES" / f"{pot.stem}.po"
            if not po.exists():
                continue  # reported by check_coverage
            have = {msgid for _, msgid, _ in _po_entries(po.read_text(encoding="utf-8")) if msgid}
            for msgid in sorted(wanted - have):
                excerpt = " ".join(msgid.split())[:70]
                problems.append(
                    (
                        pot.stem,
                        f"{po}: no entry for a string this page now contains, so it "
                        f"renders in English -- {excerpt!r}\n"
                        f"    Run `make docs-translate DOCS_LANG={lang}` and translate the "
                        "new entry.",
                    )
                )
    return problems


def _profile(path: Path) -> tuple[Counter, Counter, Counter]:
    """Return the markup fingerprint of a built page's body."""
    source = _body(path.read_text(encoding="utf-8", errors="ignore"))
    return (
        Counter(_TAGS.findall(source)),
        Counter(_CODE_TEXT.findall(source)),
        Counter(_HREF.findall(source)),
    )


def check_structure(build_dir: Path, languages: list[str]) -> list[str]:
    """Report pages whose translation renders different markup than the source."""
    problems = []
    for lang in languages:
        lang_dir = build_dir / lang
        if not lang_dir.is_dir():
            problems.append(f"{lang_dir}: the build produced no such language directory")
            continue
        for source_page in sorted(build_dir.glob("*.html")):
            if source_page.stem in NON_PAGE_STEMS:
                continue
            translated = lang_dir / source_page.name
            if not translated.exists():
                problems.append(f"{translated}: missing from the {lang} build")
                continue
            want, want_code, want_href = _profile(source_page)
            got, got_code, got_href = _profile(translated)
            for label, a, b in (
                ("markup tags", want, got),
                ("inline-code literals", want_code, got_code),
                ("link targets", want_href, got_href),
            ):
                if a == b:
                    continue
                lost = a - b
                gained = b - a
                detail = []
                if lost:
                    detail.append(f"only in en: {dict(list(lost.items())[:4])}")
                if gained:
                    detail.append(f"only in {lang}: {dict(list(gained.items())[:4])}")
                problems.append(
                    f"{translated}: {label} differ from the English page -- " + "; ".join(detail)
                )
    return problems


_CJK = re.compile(r"[\u4e00-\u9fff]")


_STEMMER_BINDING = re.compile(r"window\.Stemmer = (\w+);")


def check_search_index(build_dir: Path, languages: list[str]) -> list[str]:
    """Report a search page that cannot run, or a Chinese index without Chinese."""
    problems = []
    for tree in [build_dir] + [build_dir / lang for lang in languages]:
        script = tree / "_static" / "language_data.js"
        if not script.exists():
            continue
        text = script.read_text(encoding="utf-8")
        for name in _STEMMER_BINDING.findall(text):
            if not re.search(
                rf"\b(?:var|let|const|class)\s+{name}\b|\b{name}\s*=\s*function", text
            ):
                problems.append(
                    f"{script}: binds `window.Stemmer` to {name}, which the script never "
                    f"defines, so the search page throws before it runs a query"
                )
    for lang in languages:
        if not lang.lower().startswith("zh"):
            continue
        index = build_dir / lang / "searchindex.js"
        if not index.exists():
            continue  # check_structure reports a missing language directory
        text = index.read_text(encoding="utf-8")
        try:
            terms = json.loads(text[text.index("(") + 1 : text.rindex(")")])["terms"]
        except (ValueError, KeyError) as error:
            problems.append(f"{index}: not a Sphinx search index Sphinx can read ({error})")
            continue
        if not any(_CJK.search(term) for term in terms):
            problems.append(
                f"{index}: no Chinese words in the search index, so searching the "
                f"{lang} site finds nothing\n"
                f"    Build with jieba installed (`uv sync --only-group dev`)."
            )
    return problems


def split_by_page(behind: list[PageProblem]) -> tuple[list[str], list[str]]:
    """Separate failures, on :data:`STRICT_PAGES`, from warnings on every other page."""
    problems = [message for page, message in behind if page in STRICT_PAGES]
    warnings = [message for page, message in behind if page not in STRICT_PAGES]
    return problems, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build_dir", type=Path, help="root of the built site (English at its top)")
    parser.add_argument("locale_dir", type=Path, help="docs/developer/locale")
    parser.add_argument(
        "--gettext-dir",
        type=Path,
        help="docs/gettext, as produced by `make docs-gettext`. Without it the "
        "staleness check is skipped, and an English edit that was never merged "
        "into the catalogs goes unreported.",
    )
    args = parser.parse_args(argv)

    if not args.build_dir.is_dir():
        print(f"error: {args.build_dir} does not exist -- run `make docs` first", file=sys.stderr)
        return 2
    if not args.locale_dir.is_dir():
        print(f"error: {args.locale_dir} does not exist", file=sys.stderr)
        return 2

    # From the published tree, not the environment.
    languages = sorted(
        d.name
        for d in args.build_dir.iterdir()
        if d.is_dir() and (args.locale_dir / d.name).is_dir()
    )
    if not languages:
        print("No translated language directories in the build; nothing to check.")
        return 0

    behind = check_catalogs(args.locale_dir) + check_coverage(
        args.build_dir, args.locale_dir, languages
    )
    if args.gettext_dir and args.gettext_dir.is_dir():
        behind += check_staleness(args.gettext_dir, args.locale_dir, languages)
    elif args.gettext_dir:
        print(
            f"error: {args.gettext_dir} does not exist -- run `make docs-gettext`",
            file=sys.stderr,
        )
        return 2
    problems, warnings = split_by_page(behind)
    problems += (
        check_block_starts(args.locale_dir)
        + check_structure(args.build_dir, languages)
        + check_search_index(args.build_dir, languages)
    )

    if warnings:
        print(
            f"{len(warnings)} translation(s) behind their English on pages that may trail it:\n",
            file=sys.stderr,
        )
        for warning in warnings:
            print(f"  {warning}", file=sys.stderr)
        print(file=sys.stderr)
    if problems:
        print(f"{len(problems)} translation problem(s):\n", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        print(
            "\nSee docs/developer/translations.md.",
            file=sys.stderr,
        )
        return 1

    scope = "" if args.gettext_dir else " (staleness unchecked)"
    behind_note = (
        f"; {len(warnings)} string(s) on other pages are behind, listed above" if warnings else ""
    )
    print(f"Translations OK: {', '.join(languages)} match the English build{scope}{behind_note}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
