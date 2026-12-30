"""Narrow a pull request's checks to what its changes can affect.

    python3 scripts/ci_affected.py plan --event pull_request --base BASE --head HEAD \\
        --web true >> "$GITHUB_OUTPUT"
    python3 scripts/ci_affected.py readers
    python3 scripts/ci_affected.py readers-check DIRECTORY

`plan` runs in CI's `changes` job after the path classifier, and prints one
`name=value` output per line, with the reason for each choice on stderr. Only a
pull request narrows. A push to `dev` or `main` and a manual dispatch run every
check, so `dev` gets a full verdict after each merge and publication gates on a
full run; so does a pull request whose diff this cannot read. Anything this
cannot tell the effect of runs in full, so a wrong choice runs too much:

- A change to CI itself (workflows, actions, these scripts, the test lists
  and selectors they read) runs everything.
- The default test tier runs in full unless every change is under docs/ or
  apps/frontend/. Then it runs the test files that read those directories
  (`readers`); every other test file imports and reads backend code alone.
- The web app's unit tests run in full when a change touches the package
  manifest or lock, a configuration file (TypeScript, Vitest, Next.js,
  Tailwind, PostCSS, ESLint, Prettier, Playwright), the test setup or
  discovery, a stylesheet, or any file that is not a module, JSON or Markdown
  under src/, scripts/ or e2e/. Otherwise
  `apps/frontend/scripts/affected-unit-tests.mjs` picks the test files that
  import a changed module.
- ESLint and Prettier check the changed files they would check in a full run,
  less the ones their ignore files name, unless their configuration (at any
  depth: ESLint and Prettier read it from every directory up to the root), the
  package manifest or lock changed, or an ignore file uses a form this does
  not read. A change to an ESLint ratchet file also lints each file whose
  limits changed, and every file when a pattern or a top-level rule changed.
  A new page lints every file, since one that links to it may now have to use
  `next/link`.
- The web app's tests and scripts read a few files outside it (`READ_BY_WEB`),
  such as the examples in tests/fixtures/ that hold the server and the browser
  to one rule. A change to one counts as a change to the web app: the import
  graph has the files that a test imports, and the tests that read files from
  disk always run.
- `Web builds` is skipped when the web app's changes are only unit tests,
  Markdown, the ESLint ratchets, the backend's OpenAPI snapshot or those
  examples: the build,
  its runtime check and the browser tests read none of them, and the type
  check and ESLint that `next build` repeats run in `Web` on every such
  change.
- `Web builds` leaves VS Code out unless the change is to its files, the
  package manifest or lock, a configuration file or loader of the build, or
  the Content-Security-Policy. It takes more than half of a build's time, and
  few pull requests touch it. The run on `dev` after the merge has it, with its
  browser tests, and so does every image.

`readers` prints the test files a change under docs/ or apps/frontend/ can
affect: `tests/reads_docs_or_web.txt`, which `readers-check` keeps complete
from what `tests/support/repository_reads.py` saw in a full run, and every
test file whose source names one of the two directories, imports a module
under tests/ that does, directly or through other such modules, or sits below
a conftest.py that does.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

ROOT = Path(__file__).resolve().parents[1]
READERS = "tests/reads_docs_or_web.txt"
WEB = "apps/frontend/"
OPENAPI = "apps/backend/openapi.json"
#: The files outside the web app that its tests and scripts read. The `web`
#: filter of ci.yml's classifier names them too; a test derives both from what
#: the web app's sources name.
READ_BY_WEB = re.compile(
    rf"^{re.escape(OPENAPI)}$|^deploy/release/artifact_catalog\.json$"
    r"|^tests/fixtures/(?:(?:edit_line_counts|goal_reports|side_chat_job_receipt)\.json$"
    r"|trajectory(?:_events)?/)"
)

#: The checks themselves, and what they select with.
CI_ITSELF = re.compile(
    r"^(?:\.github/(?:workflows|actions)/"
    r"|scripts/ci_[\w-]*\.py$"
    r"|tests/reads_docs_or_web\.txt$"
    r"|tests/support/repository_reads\.py$"
    r"|apps/frontend/scripts/affected-unit-tests\.mjs$"
    r"|apps/frontend/test-discovery(?:-guard\.node-test)?\.mjs$)"
)
#: The changes after which the default tier runs only the readers.
DOCS_OR_WEB = re.compile(r"^(?:docs|apps/frontend)/")
#: A test file's source naming one of those directories. Python raises no
#: audit event for a bare existence check, so the recorded reads miss one. A
#: bare "docs" is also a common name for other things (an MCP server's alias),
#: so the word alone counts after a `/` or among the arguments of a call that
#: builds a path: `ROOT / "docs"`, `Path(ROOT, "docs")`,
#: `os.path.join(root, "apps", "frontend")`.
NAMES_DOCS_OR_WEB = re.compile(
    r"docs/|apps/frontend|/\s*[\"'](?:docs|frontend)[\"']"
    r"|\b(?:Path|PurePath|PosixPath|join|joinpath)\s*\([^()]*[\"'](?:docs|frontend)[\"']"
)
#: `from tests.support.x import y`, `from . import x`, `import tests.support.x`.
FROM_IMPORT = re.compile(r"^[ \t]*from[ \t]+(\.*[\w.]*)[ \t]+import[ \t]+(\([^)]*\)|[^\n]*)", re.M)
PLAIN_IMPORT = re.compile(r"^[ \t]*import[ \t]+([\w., \t]+)", re.M)

CODE = r"\.(?:js|jsx|ts|tsx|cjs|cjsx|cts|ctsx|mjs|mjsx|mts|mtsx)$"
#: Files whose effect on the web app's unit tests the import graph decides.
UNIT_TEST_INPUTS = re.compile(
    rf"^apps/frontend/(?:(?:src|scripts|e2e)/.*{CODE}|src/.*\.json$|.*\.md$"
    r"|eslint-ratchet\.json$|eslint-test-ratchet\.json$)"
    rf"|{READ_BY_WEB.pattern}"
)
#: Files read by the web app that no build, runtime check or browser test reads.
NOT_BUILT = re.compile(
    rf"^apps/frontend/(?!e2e/)(?:.*\.(?:test|spec){CODE}|.*\.md$"
    r"|eslint-ratchet\.json$|eslint-test-ratchet\.json$)"
    rf"|^{re.escape(OPENAPI)}$|^tests/fixtures/"
)
#: What VS Code on a task's workspace is made of: its own files, its packages,
#: what builds every module, the policy its page runs under with all that the
#: policy imports, and its browser tests. The app's modules that the editor
#: imports are left out: they reach the API client, and following them would
#: build VS Code for most pull requests.
VSCODE = re.compile(
    r"^apps/frontend/(?:package(?:-lock)?\.json$|tsconfig\.json$"
    r"|(?:next|postcss|tailwind)\.config\.[jt]s$|scripts/[\w-]*-loader\.js$"
    r"|src/app/vscode|src/components/features/agents/vscode/"
    r"|src/middleware\.ts$|src/config/(?:contentSecurityPolicy|extensionRegistry|env)\.ts$"
    r"|src/lib/(?:bootScript|sidebarPlace|theme)\.ts$"
    r"|e2e/(?:vscode\.spec|extensionRegistry|workspaceFiles)\.ts$)"
)
#: What decides how ESLint lints the web app. ESLint 8 merges every
#: .eslintrc from the linted file's directory up to the root, and a
#: package.json can carry an `eslintConfig`.
ESLINT_CONFIG = re.compile(
    r"(?:^|/)\.eslint(?:rc[^/]*|ignore)$"
    r"|^apps/frontend/(?:(?:.*/)?package\.json|package-lock\.json|tsconfig\.json)$"
)
#: The App Router's pages. `@next/next/no-html-link-for-pages` reads them all
#: from disk, so a new one can fail an unchanged file that links to it.
PAGE = re.compile(r"^apps/frontend/src/app/(?:.*/)?page\.[jt]sx?$")
#: The same for Prettier, which also reads .editorconfig and a package.json's
#: `prettier` key from every directory up to the root.
PRETTIER_CONFIG = re.compile(
    r"(?:^|/)(?:\.prettierrc[^/]*|prettier\.config\.[^/]+|\.prettierignore|\.editorconfig)$"
    r"|^apps/frontend/(?:(?:.*/)?package\.json|package-lock\.json)$"
)
RATCHETS = ("eslint-ratchet.json", "eslint-test-ratchet.json")
#: What `npm run lint` lints, by path relative to the web app (package.json).
ESLINT_FILES = re.compile(
    rf"^(?:(?:src|e2e|scripts)/.*{CODE}|[^/]*\.(?:test|spec){CODE}|.*/[^/]*\.(?:test|spec){CODE}"
    r"|playwright\.config\.ts|test-discovery-guard\.node-test\.mjs|test-discovery\.mjs)$"
)
#: What `npm run format:check` checks (package.json).
PRETTIER_FILES = re.compile(
    r"^(?:src/.*\.(?:ts|tsx|js|jsx|json|css|md)|e2e/.*\.(?:ts|mjs)|scripts/.*\.(?:js|mjs)"
    r"|playwright\.config\.ts|test-discovery-guard\.node-test\.mjs|test-discovery\.mjs)$"
)
#: What each tool ignores besides its ignore file. ESLint 8 skips dotfiles,
#: dot-directories and node_modules, and warns when one is named on its command
#: line, which fails a lint that allows no warning. Prettier skips
#: node_modules and version-control directories, and checks dotfiles.
ESLINT_IGNORES = ["node_modules/", ".*"]
PRETTIER_IGNORES = ["node_modules/", ".git/", ".sl/", ".svn/", ".hg/", ".jj/"]
GLOB = re.compile(r"[*?\[\]{}]|[@!+](?=\()|^!")
#: Past this many changed web app files, the web checks run in full rather
#: than pass the lists through job outputs and command lines.
MAX_LISTED = 400


@dataclass
class Plan:
    """What one pull request runs, and why."""

    pytest: str = "all"
    web_tests: str = "all"
    web_lint: str = "all"
    web_format: str = "all"
    web_build: bool = True
    web_vscode: bool = True
    web_changed: list[str] = field(default_factory=list)
    web_lint_files: list[str] = field(default_factory=list)
    web_format_files: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)

    def outputs(self) -> dict[str, str]:
        def compact(value: object) -> str:
            return json.dumps(value, separators=(",", ":"))

        return {
            "pytest": self.pytest,
            # The readers are a few dozen files: one VM runs them.
            "pytest_shards": compact([1] if self.pytest == "readers" else [1, 2]),
            "web_tests": self.web_tests,
            "web_lint": self.web_lint,
            "web_format": self.web_format,
            "web_build": str(self.web_build).lower(),
            "web_vscode": str(self.web_vscode).lower(),
            "web_changed": compact(self.web_changed),
            "web_lint_files": compact(self.web_lint_files),
            "web_format_files": compact(self.web_format_files),
        }


def _blocks(document: dict) -> tuple[dict, list[dict]]:
    overrides = document.get("overrides", [])
    return {key: value for key, value in document.items() if key != "overrides"}, overrides


def _patterns(block: dict) -> list[str]:
    files = block.get("files", [])
    return [files] if isinstance(files, str) else list(files)


def ratchet_changes(base: str | None, head: str | None) -> set[str] | None:
    """The files whose limits differ between two versions of a ratchet file.

    `None` when the difference reaches files no list can name: a top-level
    rule, a glob pattern, or a glob block moved among the others (later blocks
    win in ESLint, so moving one changes what the blocks around it mean).
    """
    try:
        before, after = json.loads(base or "{}"), json.loads(head or "{}")
    except json.JSONDecodeError:
        return None
    (top_before, blocks_before), (top_after, blocks_after) = _blocks(before), _blocks(after)
    if top_before != top_after:
        return None

    def globbed(blocks: list[dict]) -> list[tuple[int, dict]]:
        return [
            (index, block)
            for index, block in enumerate(blocks)
            if any(GLOB.search(pattern) for pattern in _patterns(block))
        ]

    if globbed(blocks_before) != globbed(blocks_after):
        return None

    def limits(blocks: list[dict]) -> dict[str, list[str]]:
        found: dict[str, list[str]] = {}
        for block in blocks:
            rest = json.dumps({k: v for k, v in block.items() if k != "files"}, sort_keys=True)
            for pattern in _patterns(block):
                found.setdefault(pattern, []).append(rest)
        return found

    old, new = limits(blocks_before), limits(blocks_after)
    return {pattern for pattern in old.keys() | new.keys() if old.get(pattern) != new.get(pattern)}


def _glob(pattern: str) -> str:
    """One gitignore glob, without its slashes at either end, as a regular expression."""
    parts = []
    index = 0
    while index < len(pattern):
        if index == 0 and pattern.startswith("**/"):
            parts.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("/**/", index):
            parts.append("/(?:.*/)?")
            index += 4
        elif pattern.startswith("**", index):
            parts.append(".*")
            index += 2
        else:
            char = pattern[index]
            parts.append("[^/]*" if char == "*" else "[^/]" if char == "?" else re.escape(char))
            index += 1
    return "".join(parts)


def ignore_pattern(lines: Iterable[str]) -> re.Pattern[str] | None:
    """The paths a gitignore-style file ignores, relative to its directory.

    None when it uses a form this does not read: a negation, an escape or a
    character class.
    """
    parts = [r"(?!)"]
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("!") or any(char in line for char in "\\[]"):
            return None
        directory = line.endswith("/")
        line = line.strip("/")
        anchored = "/" in line or raw.strip().startswith("/")
        prefix = "^" if anchored else "(?:^|/)"
        parts.append(prefix + _glob(line) + ("/" if directory else "(?:/|$)"))
    return re.compile("|".join(parts))


def _ignored(
    name: str, defaults: list[str], read_head: Callable[[str], str | None]
) -> re.Pattern[str] | None:
    """What a tool ignores in the web app, from its ignore file at the head."""
    text = read_head(WEB + name)
    return None if text is None else ignore_pattern([*defaults, *text.splitlines()])


def plan(
    changes: Iterable[tuple[str, str]],
    *,
    event: str,
    web: bool,
    read_base: Callable[[str], str | None],
    read_head: Callable[[str], str | None],
    exists: Callable[[str], bool],
) -> Plan:
    """Decide what a change runs.

    ``changes`` are (git status letter, path) pairs; ``read_base`` and
    ``read_head`` give a file's text at either end, and ``exists`` whether the
    head has it.
    """
    result = Plan()
    changes = list(changes)
    paths = [path for _, path in changes]
    if event != "pull_request":
        result.reasons.append(f"a {event} runs every check")
        return result
    itself = [path for path in paths if CI_ITSELF.search(path)]
    if itself:
        result.reasons.append(f"{itself[0]} changes CI itself: every check runs")
        return result

    elsewhere = [path for path in paths if not DOCS_OR_WEB.search(path)]
    if elsewhere:
        result.reasons.append(
            f"pytest: {elsewhere[0]} is outside docs/ and apps/frontend/, all run"
        )
    else:
        result.pytest = "readers"
        result.reasons.append(
            f"pytest: every change is under docs/ or apps/frontend/, so only the test files "
            f"that read them ({READERS} and the files that name them)"
        )

    if not web:
        result.reasons.append("web: no web app change, the web jobs are skipped")
        return result
    web_paths = [path for path in paths if path.startswith(WEB) or READ_BY_WEB.search(path)]
    if len(web_paths) > MAX_LISTED:
        result.reasons.append(f"web: {len(web_paths)} changed files, every web check runs in full")
        return result
    result.web_changed = web_paths
    local = [path[len(WEB) :] for path in web_paths if path.startswith(WEB)]

    unknown = [path for path in web_paths if not UNIT_TEST_INPUTS.search(path)]
    if unknown:
        result.reasons.append(f"web unit tests: {unknown[0]} can affect any test, all run")
    else:
        result.web_tests = "affected"
        result.reasons.append("web unit tests: the ones that import a changed module")

    present = [path for path in local if exists(WEB + path)]
    eslint_config = [path for path in paths if ESLINT_CONFIG.search(path)]
    new_pages = [path for status, path in changes if status == "A" and PAGE.search(path)]
    eslint_ignored = _ignored(".eslintignore", ESLINT_IGNORES, read_head)
    if eslint_config:
        result.reasons.append(f"ESLint: {eslint_config[0]} changed, every file is linted")
    elif new_pages:
        result.reasons.append(f"ESLint: {new_pages[0]} is a new page, every file is linted")
    elif eslint_ignored is None:
        result.reasons.append("ESLint: .eslintignore cannot be read here, every file is linted")
    else:
        lint = {
            path
            for path in present
            if ESLINT_FILES.search(path) and not eslint_ignored.search(path)
        }
        for ratchet in RATCHETS:
            if ratchet not in local:
                continue
            changed = ratchet_changes(read_base(WEB + ratchet), read_head(WEB + ratchet))
            if changed is None:
                result.reasons.append(f"ESLint: {ratchet} changed a shared limit, every file")
                break
            lint |= {
                path
                for path in changed
                if exists(WEB + path)
                and ESLINT_FILES.search(path)
                and not eslint_ignored.search(path)
            }
        else:
            result.web_lint = "changed"
            result.web_lint_files = sorted(lint)
            result.reasons.append(f"ESLint: {len(lint)} changed or re-limited files")

    prettier_config = [path for path in paths if PRETTIER_CONFIG.search(path)]
    prettier_ignored = _ignored(".prettierignore", PRETTIER_IGNORES, read_head)
    if prettier_config:
        result.reasons.append(f"Prettier: {prettier_config[0]} changed, every file is checked")
    elif prettier_ignored is None:
        result.reasons.append("Prettier: .prettierignore cannot be read here, every file")
    else:
        result.web_format = "changed"
        result.web_format_files = sorted(
            path
            for path in present
            if PRETTIER_FILES.search(path) and not prettier_ignored.search(path)
        )
        result.reasons.append(f"Prettier: {len(result.web_format_files)} changed files")

    built = [path for path in web_paths if not NOT_BUILT.search(path)]
    if built:
        result.reasons.append(f"Web builds: {built[0]} can change the build or the browser tests")
        editor = [path for path in built if VSCODE.search(path)]
        result.web_vscode = bool(editor)
        result.reasons.append(
            f"Web builds: with VS Code, for {editor[0]}"
            if editor
            else "Web builds: without VS Code, which no change is part of"
        )
    else:
        result.web_build = False
        result.reasons.append("Web builds: skipped, no change reaches the build or browser tests")
    return result


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", "-c", "core.quotePath=false", *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def _diff(base: str, head: str) -> list[tuple[str, str]] | None:
    try:
        text = _git("diff", "--no-renames", "--name-status", base, head)
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    pairs = []
    for line in text.splitlines():
        status, _, path = line.partition("\t")
        # Git still quotes a name with a quote, a backslash or a control
        # character, and no pattern here would match it.
        if path.startswith('"'):
            return None
        if path:
            pairs.append((status[:1], path))
    return pairs


def _show(revision: str, path: str) -> str | None:
    try:
        return _git("show", f"{revision}:{path}")
    except subprocess.CalledProcessError:
        return None


def _module(path: Path, root: Path) -> str:
    """The dotted name a Python file under the repository is imported by."""
    parts = path.relative_to(root).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def _imports(source: str, module: str, package: bool) -> set[str]:
    """The dotted names a module's source imports, each with its parents' names."""
    names: set[str] = set()
    here = module if package else module.rpartition(".")[0]
    for target, imported in FROM_IMPORT.findall(source):
        dots = len(target) - len(target.lstrip("."))
        if dots:
            base = here.rsplit(".", dots - 1)[0] if dots > 1 else here
            target = ".".join(part for part in (base, target.lstrip(".")) if part)
        names.add(target)
        for name in re.findall(r"\w+", re.sub(r"#[^\n]*", "", imported)):
            names.add(f"{target}.{name}")
    for imported in PLAIN_IMPORT.findall(source):
        names.update(name.split()[0] for name in imported.split(",") if name.strip())
    # Importing a module runs its packages' __init__ first.
    return {
        ".".join(name.split(".")[:end]) for name in names for end in range(1, name.count(".") + 2)
    }


def _naming_modules(root: Path) -> dict[str, Path]:
    """The Python files under tests/ that name docs/ or apps/frontend/, or import one that does."""
    files = {
        path: path.read_text(errors="replace")
        for path in (root / "tests").rglob("*.py")
        if "__pycache__" not in path.parts
    }
    modules = {_module(path, root): path for path in files}
    imports = {
        path: _imports(text, _module(path, root), path.name == "__init__.py") & modules.keys()
        for path, text in files.items()
    }
    naming = {_module(path, root) for path, text in files.items() if NAMES_DOCS_OR_WEB.search(text)}
    while True:
        more = {_module(path, root) for path, names in imports.items() if names & naming}
        if more <= naming:
            return {name: modules[name] for name in naming}
        naming |= more


def readers(root: Path = ROOT) -> list[str]:
    """The default-tier test files a change under docs/ or apps/frontend/ can affect."""
    listed = {
        line.strip()
        for line in (root / READERS).read_text().splitlines()
        if line.strip() and not line.startswith("#")
    }
    naming = _naming_modules(root).values()
    below = [path.parent for path in naming if path.name == "conftest.py"]
    named = {
        path.relative_to(root).as_posix()
        for path in (root / "tests").rglob("test_*.py")
        if path in naming or any(path.is_relative_to(directory) for directory in below)
    }
    return sorted(path for path in listed | named if (root / path).is_file())


def readers_check(directory: Path, root: Path = ROOT) -> list[str]:
    """Test files that read docs/ or apps/frontend/ in a full run and are not selected."""
    selected = set(readers(root))
    seen: dict[str, dict[str, str]] = {}
    for report in sorted(directory.glob("reads-*.json")):
        for path, reads in json.loads(report.read_text()).items():
            seen.setdefault(path, {}).update(reads)
    problems = []
    for path in sorted(seen):
        if path in selected or not path.startswith("tests/"):
            continue
        why = "; ".join(f"{kind} {what}" for kind, what in sorted(seen[path].items()))
        problems.append(f"{path}: {why}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    planning = commands.add_parser("plan")
    planning.add_argument("--event", required=True)
    planning.add_argument("--base", default="")
    planning.add_argument("--head", default="HEAD")
    planning.add_argument("--web", choices=["true", "false"], required=True)
    commands.add_parser("readers")
    checking = commands.add_parser("readers-check")
    checking.add_argument("directory", type=Path)
    args = parser.parse_args(argv)

    if args.command == "readers":
        print("\n".join(readers()))
        return 0
    if args.command == "readers-check":
        if not any(args.directory.glob("reads-*.json")):
            print(f"no reads were recorded in {args.directory}", file=sys.stderr)
            return 1
        problems = readers_check(args.directory)
        for problem in problems:
            print(f"::error title=Test reads docs/ or apps/frontend/::{problem}")
        if problems:
            print(
                f"Add each file above to {READERS}: a pull request that changes only docs/ "
                "or apps/frontend/ runs the test files listed there and no other.",
                file=sys.stderr,
            )
            return 1
        print(f"every test file that read docs/ or apps/frontend/ is selected for them ({READERS})")
        return 0

    changes = _diff(args.base, args.head) if args.event == "pull_request" and args.base else None
    if args.event == "pull_request" and changes is None:
        result = Plan(reasons=["the pull request's diff could not be read: every check runs"])
    else:
        head_files = set(_git("ls-tree", "-r", "--name-only", args.head).splitlines())
        result = plan(
            changes or [],
            event=args.event,
            web=args.web == "true",
            read_base=lambda path: _show(args.base, path),
            read_head=lambda path: _show(args.head, path),
            exists=head_files.__contains__,
        )
    for reason in result.reasons:
        print(reason, file=sys.stderr)
    for name, value in result.outputs().items():
        print(f"{name}={value}")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("### What this run checks\n\n")
            handle.writelines(f"- {reason}\n" for reason in result.reasons)
    return 0


if __name__ == "__main__":
    sys.exit(main())
