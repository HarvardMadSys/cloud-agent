"""What a pull request's CI narrows to, and that anything unclear runs in full.

`scripts/ci_affected.py` decides it in the `changes` job, and the web steps of
ci.yml act on its outputs. A wrong choice in one direction passes a pull
request that breaks a check it skipped, so every rule here that narrows is
pinned beside a case that must not.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml
from scripts import ci_affected
from scripts.ci_affected import Plan, plan, ratchet_changes
from tests.unit.deploy.test_artifacts_workflow import _classify_paths

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/ci.yml"
WEB = "apps/frontend/"


def _plan(*paths: str, event: str = "pull_request", status: str = "M", **texts: str) -> Plan:
    """The plan for these changed paths.

    `texts` gives the `base`/`head` text of a ratchet, and `eslintignore` or
    `prettierignore` the head's ignore file in place of the repository's.
    """
    web = any(path.startswith(WEB) or ci_affected.READ_BY_WEB.search(path) for path in paths)

    def read_head(path: str) -> str | None:
        name = path.rpartition("/.")[2]
        if name in ("eslintignore", "prettierignore"):
            return texts.get(name, (ROOT / path).read_text())
        return texts.get("head")

    return plan(
        [(status, path) for path in paths],
        event=event,
        web=web,
        read_base=lambda _: texts.get("base"),
        read_head=read_head,
        exists=lambda _: status != "D",
    )


@pytest.mark.parametrize("event", ["push", "merge_group"])
def test_only_a_pull_request_narrows(event: str) -> None:
    result = _plan(f"{WEB}src/components/Button.tsx", "docs/index.md", event=event)
    assert result == Plan(reasons=result.reasons)
    assert result.outputs()["pytest"] == "all"
    assert result.outputs()["web_build"] == "true"


@pytest.mark.parametrize(
    "path",
    [
        ".github/workflows/ci.yml",
        ".github/actions/runner-pools/action.yml",
        "scripts/ci_affected.py",
        "scripts/ci_shard.py",
        "tests/reads_docs_or_web.txt",
        "tests/support/repository_reads.py",
        f"{WEB}scripts/affected-unit-tests.mjs",
        f"{WEB}test-discovery.mjs",
        f"{WEB}test-discovery-guard.node-test.mjs",
    ],
)
def test_a_change_to_ci_itself_runs_everything(path: str) -> None:
    result = _plan(f"{WEB}src/components/Button.tsx", path)
    assert result.web_tests == "all"  # narrowed, only the ones the component affects
    assert result.outputs() == Plan().outputs()


@pytest.mark.parametrize(
    ("paths", "selection"),
    [
        (["docs/developer/development.md"], "readers"),
        ([f"{WEB}src/components/Button.tsx", "docs/index.md"], "readers"),
        # Markdown elsewhere is read by deployment and credential tests.
        (["deploy/release/README.md"], "all"),
        ([ci_affected.OPENAPI], "all"),
        (["docs/index.md", "apps/backend/cloud_agent/__init__.py"], "all"),
        (["docsite/index.md"], "all"),
        (["apps/frontend-admin/x.ts"], "all"),
    ],
)
def test_the_default_tier_narrows_only_for_docs_and_the_web_app(
    paths: list[str], selection: str
) -> None:
    result = _plan(*paths)
    assert result.pytest == selection
    assert result.outputs()["pytest_shards"] == ("[1]" if selection == "readers" else "[1,2]")


def test_a_change_without_the_web_app_leaves_its_checks_alone() -> None:
    result = _plan("docs/index.md")
    assert (result.web_tests, result.web_lint, result.web_format) == ("all", "all", "all")
    assert result.web_changed == []


@pytest.mark.parametrize(
    "path",
    [
        "src/components/Button.tsx",
        "src/config/audit.json",
        "src/README.md",
        "scripts/standalone-harness.mjs",
        "e2e/run-state.spec.ts",
        "eslint-ratchet.json",
    ],
)
def test_a_module_change_runs_the_unit_tests_that_import_it(path: str) -> None:
    result = _plan(WEB + path)
    assert result.web_tests == "affected"
    assert result.web_changed == [WEB + path]


def test_a_change_the_import_graph_cannot_follow_runs_every_unit_test() -> None:
    paths = [
        "package.json",
        "package-lock.json",
        "vitest.config.ts",
        "vitest.setup.ts",
        "tsconfig.json",
        "next.config.js",
        "tailwind.config.ts",
        "postcss.config.js",
        "playwright.config.ts",
        ".eslintrc.json",
        ".prettierrc",
        "src/design/globals.css",
        "src/app/(agents)/admin/runs/RunsTableScroll.module.css",
        "public/logo.svg",
        "src/assets/icon.png",
        "next-env.d.ts",
    ]
    assert not [path for path in paths if _plan(WEB + path).web_tests != "all"]


def test_lint_and_format_take_only_the_changed_files_they_cover() -> None:
    result = _plan(
        f"{WEB}src/components/Button.tsx",
        f"{WEB}src/design/globals.css",
        f"{WEB}src/README.md",
        f"{WEB}e2e/run-state.spec.ts",
        f"{WEB}scripts/standalone-harness.mjs",
        f"{WEB}next.config.js",
        f"{WEB}public/logo.svg",
        f"{WEB}src/.hidden/x.ts",
        f"{WEB}src/build/x.ts",
        f"{WEB}src/lib/out/x.ts",
        f"{WEB}src/vendor/x.min.js",
    )
    assert result.web_lint == result.web_format == "changed"
    # ESLint skips dot-directories; .prettierignore names out/ and *.min.js,
    # and .eslintignore neither.
    assert result.web_lint_files == [
        "e2e/run-state.spec.ts",
        "scripts/standalone-harness.mjs",
        "src/components/Button.tsx",
        "src/lib/out/x.ts",
        "src/vendor/x.min.js",
    ]
    assert result.web_format_files == [
        "e2e/run-state.spec.ts",
        "scripts/standalone-harness.mjs",
        "src/.hidden/x.ts",
        "src/README.md",
        "src/components/Button.tsx",
        "src/design/globals.css",
    ]


@pytest.mark.parametrize(
    ("pattern", "ignored", "kept"),
    [
        ("build", ["build/a.ts", "src/build/a.ts", "build"], ["src/builder/a.ts", "rebuild"]),
        ("/build", ["build/a.ts"], ["src/build/a.ts"]),
        ("out/", ["src/out/a.ts"], ["src/out"]),
        ("*.min.js", ["a.min.js", "src/b.min.js"], ["a.min.jsx", "amin.js"]),
        ("src/**/gen", ["src/gen/a.ts", "src/a/b/gen/c.ts"], ["gen/a.ts"]),
        ("**/fixtures", ["fixtures/a", "src/fixtures/a"], ["src/fixtures2/a"]),
        ("lib/**", ["lib/a/b.ts"], ["src/lib/a.ts"]),
        ("a?.ts", ["a1.ts", "src/ab.ts"], ["a.ts", "a12.ts"]),
    ],
)
def test_the_ignore_files_are_read_as_git_reads_them(
    pattern: str, ignored: list[str], kept: list[str]
) -> None:
    compiled = ci_affected.ignore_pattern(["# comment", "", pattern])
    assert compiled is not None
    assert [path for path in ignored if not compiled.search(path)] == []
    assert [path for path in kept if compiled.search(path)] == []


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("eslintignore", "build\n!build/keep.ts\n"),
        ("eslintignore", "[ab].ts\n"),
        ("prettierignore", "a\\ b\n"),
        ("prettierignore", None),
    ],
)
def test_an_ignore_file_this_cannot_read_checks_every_file(name: str, text: str | None) -> None:
    result = _plan(f"{WEB}src/components/Button.tsx", **{name: text})
    lint, format_ = (result.web_lint, result.web_format)
    assert (lint if name == "eslintignore" else format_) == "all"
    assert (format_ if name == "eslintignore" else lint) == "changed"


def test_deleted_files_are_not_named_to_the_linters() -> None:
    result = _plan(f"{WEB}src/components/Gone.tsx", status="D")
    assert result.web_lint == "changed" and result.web_lint_files == []
    assert result.web_format_files == []
    assert result.web_changed == [f"{WEB}src/components/Gone.tsx"]


@pytest.mark.parametrize(
    ("path", "lint", "format_"),
    [
        (".eslintignore", "all", "changed"),
        ("tsconfig.json", "all", "changed"),
        (".prettierignore", "changed", "all"),
        ("package-lock.json", "all", "all"),
        ("src/legacy/.eslintrc.json", "all", "changed"),
        ("src/legacy/.prettierrc.json", "changed", "all"),
        ("src/legacy/prettier.config.mjs", "changed", "all"),
        ("src/.editorconfig", "changed", "all"),
        ("src/legacy/package.json", "all", "all"),
    ],
)
def test_a_configuration_change_checks_every_file(path: str, lint: str, format_: str) -> None:
    result = _plan(WEB + path, f"{WEB}src/components/Button.tsx")
    assert (result.web_lint, result.web_format) == (lint, format_)


@pytest.mark.parametrize(
    ("path", "lint", "format_"),
    [
        ("apps/.eslintrc.json", "all", "changed"),
        (".editorconfig", "changed", "all"),
        ("apps/backend/package.json", "changed", "changed"),
    ],
)
def test_a_configuration_above_the_web_app_checks_every_file(
    path: str, lint: str, format_: str
) -> None:
    """ESLint 8 and Prettier read their configuration up to the root."""
    result = _plan(path, f"{WEB}src/components/Button.tsx")
    assert (result.web_lint, result.web_format) == (lint, format_)


@pytest.mark.parametrize(
    ("path", "status", "lint"),
    [
        ("src/app/(agents)/reports/page.tsx", "A", "all"),
        ("src/app/page.tsx", "A", "all"),
        ("src/app/page.tsx", "M", "changed"),
        ("src/app/(agents)/reports/layout.tsx", "A", "changed"),
        ("src/components/homepage.tsx", "A", "changed"),
    ],
)
def test_a_new_page_lints_the_files_that_may_link_to_it(path: str, status: str, lint: str) -> None:
    assert _plan(WEB + path, status=status).web_lint == lint


RATCHET = {
    "rules": {"max-lines": ["error", 300]},
    "overrides": [
        {"files": ["src/**/*.test.tsx"], "rules": {"max-lines": ["error", 900]}},
        {"files": ["src/a.tsx", "src/b.tsx"], "rules": {"complexity": ["error", 20]}},
        {"files": ["src/c.tsx"], "rules": {"max-lines": ["error", 500]}},
    ],
}


def _ratchet(**changes: object) -> str:
    document = json.loads(json.dumps(RATCHET))
    for index, block in changes.items():
        document["overrides"][int(index[1:])] = block
    return json.dumps(document)


def test_a_ratchet_change_lints_the_files_whose_limits_changed() -> None:
    lowered = _ratchet(o2={"files": ["src/c.tsx"], "rules": {"max-lines": ["error", 450]}})
    assert ratchet_changes(json.dumps(RATCHET), lowered) == {"src/c.tsx"}
    removed = _ratchet(o1={"files": ["src/a.tsx"], "rules": {"complexity": ["error", 20]}})
    assert ratchet_changes(json.dumps(RATCHET), removed) == {"src/b.tsx"}
    assert ratchet_changes(json.dumps(RATCHET), json.dumps(RATCHET)) == set()


@pytest.mark.parametrize(
    "after",
    [
        json.dumps({**RATCHET, "rules": {"max-lines": ["error", 250]}}),
        _ratchet(o0={"files": ["src/**/*.test.tsx"], "rules": {"max-lines": ["error", 800]}}),
        _ratchet(o0={"files": ["src/**/*.test.ts"], "rules": {"max-lines": ["error", 900]}}),
        json.dumps({**RATCHET, "overrides": [*RATCHET["overrides"][1:], RATCHET["overrides"][0]]}),
        "{not json",
    ],
)
def test_a_ratchet_change_no_list_can_name_lints_everything(after: str) -> None:
    assert ratchet_changes(json.dumps(RATCHET), after) is None
    result = _plan(f"{WEB}eslint-ratchet.json", base=json.dumps(RATCHET), head=after)
    assert result.web_lint == "all"


def test_the_ratchet_files_feed_the_lint_list() -> None:
    lowered = _ratchet(o2={"files": ["src/c.tsx"], "rules": {"max-lines": ["error", 450]}})
    result = _plan(f"{WEB}eslint-test-ratchet.json", base=json.dumps(RATCHET), head=lowered)
    assert result.web_lint_files == ["src/c.tsx"]
    assert not result.web_build


@pytest.mark.parametrize(
    ("path", "built"),
    [
        ("src/components/Button.test.tsx", False),
        ("eslint-ratchet.json", False),
        ("src/components/Button.tsx", True),
        ("e2e/helpers.test.ts", True),
        ("package.json", True),
    ],
)
def test_the_builds_skip_only_changes_no_build_reads(path: str, built: bool) -> None:
    assert _plan(WEB + path).web_build is built


@pytest.mark.parametrize(
    "path",
    [
        "src/components/features/agents/vscode/startEditor.ts",
        "src/app/vscode/[jobId]/page.tsx",
        "src/app/vscode-extension-host/route.ts",
        "scripts/vscode-worker-loader.js",
        "src/config/contentSecurityPolicy.ts",
        "src/config/extensionRegistry.ts",
        "src/middleware.ts",
        "scripts/preload-nonce-loader.js",
        "src/config/env.ts",
        "src/lib/bootScript.ts",
        "next.config.js",
        "postcss.config.js",
        "tailwind.config.ts",
        "tsconfig.json",
        "package.json",
        "package-lock.json",
        "e2e/vscode.spec.ts",
        "e2e/extensionRegistry.ts",
        "e2e/workspaceFiles.ts",
    ],
)
def test_a_change_to_vs_code_builds_it(path: str) -> None:
    assert (ROOT / WEB / path).is_file()
    assert _plan(f"{WEB}src/components/Button.tsx", WEB + path).web_vscode


def test_whatever_the_security_policy_imports_builds_vs_code() -> None:
    source = ROOT / WEB / "src"
    todo, seen = [source / "middleware.ts"], set()
    while todo:
        path = todo.pop()
        seen.add(path)
        for name in re.findall(r"from '((?:@/|\.)[^']+)'", path.read_text()):
            start = source if name.startswith("@/") else path.parent
            imported = (start / f"{name.removeprefix('@/')}.ts").resolve()
            todo += [imported] if imported not in seen else []
    assert len(seen) > 1
    missing = [str(path) for path in seen if not _plan(str(path.relative_to(ROOT))).web_vscode]
    assert missing == []


def test_other_changes_build_the_web_app_without_vs_code() -> None:
    result = _plan(f"{WEB}src/components/Button.tsx", "docs/index.md")
    assert result.web_build and not result.web_vscode
    assert result.outputs()["web_vscode"] == "false"


@pytest.mark.parametrize(
    ("diff", "vscode"),
    [
        ("M\tapps/frontend/src/components/Button.tsx", "false"),
        ("M\tapps/frontend/src/components/features/agents/vscode/startEditor.ts", "true"),
        ('A\tapps/frontend/src/a.ts\nA\t"apps/frontend/src/a\\"b.ts"', "true"),
        (None, "true"),
    ],
    ids=["another file", "its own file", "a name git quotes", "no diff"],
)
def test_vs_code_is_left_out_only_when_the_changed_files_are_known(
    diff: str | None,
    vscode: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """From the command line, as the `changes` job runs it: a diff that fails has no list."""

    def git(command: str, *_: str) -> str:
        if command == "diff" and diff is None:
            raise subprocess.CalledProcessError(128, "git diff")
        return diff if command == "diff" and diff else ""

    monkeypatch.setattr(ci_affected, "_git", git)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    command = ["plan", "--event", "pull_request", "--base", "base", "--web", "true"]
    assert ci_affected.main(command) == 0
    outputs = dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines())
    assert outputs["web_build"] == "true"
    assert outputs["web_vscode"] == vscode


#: A path in quotes that climbs, `'../x'`; not a locator's step to its parent.
CLIMBS = re.compile(r"""(?<!locator\()(['"`])((?:\.\.?/)*\.\.(?:/[^'"`\n]*)?)\1""")


def _read_outside_the_web_app() -> dict[str, str]:
    """Each tracked file outside apps/frontend/ that its code names, and one file that names it.

    A folder stands for the entries of it that the same source names, or else for all it holds.
    """
    tracked = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True
    ).stdout.split("\0")
    found: dict[str, str] = {}
    for path in tracked:
        code = path.startswith(WEB) and re.search(ci_affected.CODE, path)
        if not code or ci_affected.CI_ITSELF.search(path) or not (ROOT / path).is_file():
            continue
        source = (ROOT / path).read_text()
        starts = [os.path.dirname(path)] + [WEB] * ("process.cwd()" in source)
        for start, (_, climb) in itertools.product(starts, CLIMBS.findall(source)):
            target = os.path.normpath(os.path.join(start, climb))
            if f"{target}/".startswith(WEB):
                continue
            entries = {
                f"{target}/{name}"
                for name in re.findall(r"""['"`]([\w.-]+)['"`]""", source)
                if (ROOT / target / name).exists()
            }
            for read in entries or {target}:
                found |= {file: path for file in tracked if f"{file}/".startswith(f"{read}/")}
    return found


def test_a_change_to_a_file_that_the_web_app_reads_runs_its_checks() -> None:
    """A new one needs a place in `READ_BY_WEB` and in the `web` filter of ci.yml."""
    read = _read_outside_the_web_app()
    assert {ci_affected.OPENAPI, "tests/fixtures/trajectory/subagent.json"} <= read.keys()
    skipped = {
        path: source
        for path, source in read.items()
        if not ci_affected.READ_BY_WEB.search(path) or _classify_paths([path])["web"] != "true"
    }
    assert skipped == {}
    # And no other file does, so a change to the backend's own costs no web job.
    others = {
        path
        for folder in ("tests/fixtures", "deploy/release")
        for path in (str(file.relative_to(ROOT)) for file in (ROOT / folder).rglob("*"))
        if ci_affected.READ_BY_WEB.search(path) and path not in read
    }
    assert others == set()
    assert _classify_paths(["tests/fixtures/file_tool_calls.json"])["web"] == "false"


@pytest.mark.parametrize(
    ("path", "built"),
    [
        ("tests/fixtures/trajectory/subagent.json", False),
        ("deploy/release/artifact_catalog.json", True),
    ],
)
def test_a_file_that_the_web_app_reads_reaches_the_tests_that_read_it(
    path: str, built: bool
) -> None:
    result = _plan(path, f"{WEB}src/lib/trajectory/apply.ts")
    assert result.web_tests == "affected"
    assert path in result.web_changed
    assert _plan(path).web_build == built


def test_a_huge_change_runs_the_web_checks_in_full() -> None:
    paths = [f"{WEB}src/c{index}.ts" for index in range(ci_affected.MAX_LISTED + 1)]
    result = _plan(*paths)
    assert result.pytest == "readers"  # still narrowed, unlike a full run
    assert (result.web_tests, result.web_lint, result.web_format) == ("all", "all", "all")
    assert result.web_build and result.web_vscode and result.web_changed == []


def test_the_outputs_are_single_lines() -> None:
    result = _plan(f"{WEB}src/a b.tsx", f"{WEB}src/(agents)/[id]/page.tsx")
    for name, value in result.outputs().items():
        assert "\n" not in value, name
    assert json.loads(result.outputs()["web_changed"]) == result.web_changed


def _script_globs(name: str) -> str:
    return json.loads((ROOT / WEB / "package.json").read_text())["scripts"][name]


def test_the_changed_file_patterns_follow_the_package_scripts() -> None:
    """A changed `lint` or `format:check` script needs these patterns changed with it."""
    assert _script_globs("lint") == (
        "eslint src e2e scripts playwright.config.ts test-discovery-guard.node-test.mjs "
        'test-discovery.mjs "**/*.{test,spec}.{js,jsx,ts,tsx,cjs,cjsx,cts,ctsx,mjs,mjsx,mts,mtsx}" '
        "--ext .js,.jsx,.ts,.tsx,.cjs,.cjsx,.cts,.ctsx,.mjs,.mjsx,.mts,.mtsx --max-warnings 0"
    )
    assert _script_globs("format:check") == (
        'prettier --check "src/**/*.{ts,tsx,js,jsx,json,css,md}" "e2e/**/*.{ts,mjs}" '
        '"scripts/**/*.{js,mjs}" playwright.config.ts test-discovery-guard.node-test.mjs '
        "test-discovery.mjs"
    )


def test_the_changed_file_patterns_cover_what_the_scripts_check() -> None:
    tracked = subprocess.run(
        ["git", "ls-files", "-z", "--", WEB],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split("\0")
    local = [path[len(WEB) :] for path in tracked]
    linted = {path for path in local if ci_affected.ESLINT_FILES.search(path)}
    formatted = {path for path in local if ci_affected.PRETTIER_FILES.search(path)}
    assert {"playwright.config.ts", "test-discovery.mjs", "src/middleware.ts"} <= linted
    assert not {path for path in linted if path.endswith((".json", ".css", ".md"))}
    assert {"src/design/globals.css", "playwright.config.ts"} <= formatted
    assert not {path for path in formatted if path.startswith("e2e/") and path.endswith(".tsx")}
    assert "next.config.js" not in linted | formatted


def test_the_readers_are_listed_once_in_order_and_exist() -> None:
    lines = [
        line
        for line in (ROOT / ci_affected.READERS).read_text().splitlines()
        if line and not line.startswith("#")
    ]
    assert lines == sorted(set(lines))
    assert all((ROOT / line).is_file() for line in lines), "remove the files that are gone"
    selected = ci_affected.readers()
    assert set(lines) <= set(selected)
    assert "tests/unit/test_environment_inventory.py" in selected


def test_the_readers_include_every_test_file_that_names_docs_or_the_web_app(
    tmp_path: Path,
) -> None:
    (tmp_path / "tests/unit").mkdir(parents=True)
    (tmp_path / ci_affected.READERS).write_text("# header\ntests/unit/test_listed.py\n")
    (tmp_path / "tests/unit/test_listed.py").write_text("")
    (tmp_path / "tests/unit/test_names.py").write_text('ROOT / "apps/frontend" / "x"\n')
    (tmp_path / "tests/unit/test_docs.py").write_text('read("docs/index.md")\n')
    (tmp_path / "tests/unit/test_joined.py").write_text('ROOT / "apps" / "frontend"\n')
    (tmp_path / "tests/unit/test_path.py").write_text("Path('docs').exists()\n")
    (tmp_path / "tests/unit/test_rooted.py").write_text('Path(ROOT, "docs").exists()\n')
    (tmp_path / "tests/unit/test_os_join.py").write_text(
        'os.path.isdir(os.path.join(\n    root,\n    "apps",\n    "frontend",\n))\n'
    )
    (tmp_path / "tests/unit/test_joinpath.py").write_text('ROOT.joinpath("apps", "frontend")\n')
    (tmp_path / "tests/unit/test_mcp.py").write_text(
        '{"docs": "https://example.org"}\nConnection(alias="docs")\n'
    )
    (tmp_path / "tests/unit/test_other.py").write_text("import cloud_agent\n")
    (tmp_path / "tests/unit/helper.py").write_text('"docs/"\n')
    assert ci_affected.readers(tmp_path) == [
        "tests/unit/test_docs.py",
        "tests/unit/test_joined.py",
        "tests/unit/test_joinpath.py",
        "tests/unit/test_listed.py",
        "tests/unit/test_names.py",
        "tests/unit/test_os_join.py",
        "tests/unit/test_path.py",
        "tests/unit/test_rooted.py",
    ]


def test_the_readers_include_the_test_files_whose_helpers_name_them(tmp_path: Path) -> None:
    """A helper under tests/ can check that a path exists for the test that imports it."""
    files = {
        ci_affected.READERS: "",
        "tests/__init__.py": "",
        "tests/support/__init__.py": "",
        "tests/support/paths.py": 'WEB = ROOT / "apps" / "frontend"\n',
        "tests/support/indirect.py": "from .paths import WEB\n",
        "tests/support/other.py": "VALUE = 1\n",
        "tests/unit/test_direct.py": "from tests.support.paths import WEB\n",
        "tests/unit/test_package.py": (
            "from tests.support import (\n    other,  # first\n    paths,\n)\n"
        ),
        "tests/unit/test_through.py": "import tests.support.indirect as indirect\n",
        "tests/unit/test_shared.py": "from tests.unit.test_direct import WEB\n",
        "tests/unit/test_unrelated.py": "from tests.support.other import VALUE\n",
        "tests/web/conftest.py": 'DOCS = "docs/index.md"\n',
        "tests/web/deeper/test_below.py": "",
    }
    for path, text in files.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text)
    assert ci_affected.readers(tmp_path) == [
        "tests/unit/test_direct.py",
        "tests/unit/test_package.py",
        "tests/unit/test_shared.py",
        "tests/unit/test_through.py",
        "tests/web/deeper/test_below.py",
    ]


def test_the_reads_check_names_each_unselected_reader(tmp_path: Path) -> None:
    (tmp_path / "tests/unit").mkdir(parents=True)
    (tmp_path / ci_affected.READERS).write_text("tests/unit/test_listed.py\n")
    for name in ("test_listed.py", "test_new.py", "test_quiet.py"):
        (tmp_path / "tests/unit" / name).write_text("")
    reads = tmp_path / "reads"
    reads.mkdir()
    (reads / "reads-gw0-1.json").write_text(
        json.dumps(
            {
                "tests/unit/test_listed.py": {"opens": "docs/index.md"},
                "tests/unit/test_new.py": {"lists": "apps/frontend/src"},
            }
        )
    )
    (reads / "reads-gw1-2.json").write_text(
        json.dumps({"tests/unit/test_new.py": {"opens": "docs/a.md"}, "conftest.py": {}})
    )
    assert ci_affected.readers_check(reads, tmp_path) == [
        "tests/unit/test_new.py: lists apps/frontend/src; opens docs/a.md"
    ]


def test_the_reads_check_fails_when_nothing_was_recorded(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert ci_affected.main(["readers-check", str(tmp_path)]) == 1
    assert "no reads were recorded" in capsys.readouterr().err


def test_an_unreadable_pull_request_diff_runs_everything(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    status = ci_affected.main(
        ["plan", "--event", "pull_request", "--base", "0" * 40, "--head", "HEAD", "--web", "true"]
    )
    assert status == 0
    captured = capsys.readouterr()
    outputs = dict(line.split("=", 1) for line in captured.out.splitlines())
    assert outputs == Plan().outputs()
    assert "could not be read" in captured.err
    assert "could not be read" in summary.read_text()


def test_a_diff_with_a_name_git_quotes_is_unreadable(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = ["M\tapps/frontend/src/a.ts", 'A\t"apps/frontend/src/a\\"b.ts"']
    monkeypatch.setattr(ci_affected, "_git", lambda *_: "\n".join(lines))
    assert ci_affected._diff("base", "head") is None
    monkeypatch.setattr(ci_affected, "_git", lambda *_: lines[0])
    assert ci_affected._diff("base", "head") == [("M", "apps/frontend/src/a.ts")]


def test_a_push_plans_everything_from_the_command_line(capsys: pytest.CaptureFixture[str]) -> None:
    assert ci_affected.main(["plan", "--event", "push", "--base", "", "--web", "true"]) == 0
    outputs = dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines())
    assert outputs == Plan().outputs()


def _steps(job: str) -> dict[str, dict]:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    return {step.get("name"): step for step in jobs[job]["steps"]}


def test_every_output_reaches_the_jobs_that_read_it() -> None:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    outputs = jobs["changes"]["outputs"]
    for name in Plan().outputs():
        assert outputs[name] == f"${{{{ steps.affected.outputs.{name} }}}}"
    step = _steps("changes")["Select what a pull request's changes can affect"]
    assert "ci_affected.py plan" in step["run"] and "tee -a" in step["run"]
    assert step["env"]["PR_BASE_SHA"] == "${{ github.event.pull_request.base.sha }}"


#: Doubles for the tools the web steps call; each records its arguments.
DOUBLES = r"""
npm() { printf 'npm %s\n' "$*" >> "$COMMAND_LOG"; return "${TOOL_STATUS:-0}"; }
npx() { printf 'npx %s\n' "$*" >> "$COMMAND_LOG"; return "${TOOL_STATUS:-0}"; }
node() { printf 'node %s\n' "$*" >> "$COMMAND_LOG"; printf '%s' "${SELECTED}"; }
"""


def _run_step(step: str, tmp_path: Path, **env: str) -> tuple[int, list[str]]:
    log = tmp_path / "commands"
    log.write_text("")
    completed = subprocess.run(
        ["bash", "-c", DOUBLES + _steps("check")[step]["run"]],
        cwd=tmp_path,
        env={**os.environ, "COMMAND_LOG": str(log), "SHARD": "2/2", **env},
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.returncode, log.read_text().splitlines()


def _tests(tmp_path: Path, *paths: str) -> str:
    """Test files in the web app's place, as the selector prints them."""
    for path in paths:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text("")
    return "".join(f"{path}\n" for path in paths)


@pytest.mark.parametrize(("step", "script"), [("ESLint", "lint"), ("Prettier", "format:check")])
def test_the_linters_run_in_full_unless_told_the_files(
    tmp_path: Path, step: str, script: str
) -> None:
    for scope in ("all", ""):
        ran = _run_step(step, tmp_path, SCOPE=scope, FILES='["src/a.ts"]')
        assert ran == (0, [f"npm run {script}"]), scope


@pytest.mark.parametrize(
    ("step", "command"),
    [("ESLint", "npx eslint --max-warnings 0 --"), ("Prettier", "npx prettier --check --")],
)
def test_the_linters_check_the_changed_files_and_fail_with_them(
    tmp_path: Path, step: str, command: str
) -> None:
    files = '["src/a b.ts","src/(agents)/[id]/page.tsx"]'
    assert _run_step(step, tmp_path, SCOPE="changed", FILES=files) == (
        0,
        [f"{command} src/a b.ts src/(agents)/[id]/page.tsx"],
    )
    status, _ = _run_step(step, tmp_path, SCOPE="changed", FILES=files, TOOL_STATUS="1")
    assert status != 0
    assert _run_step(step, tmp_path, SCOPE="changed", FILES="[]") == (0, [])


def test_the_unit_tests_run_the_selected_files_in_this_shard(tmp_path: Path) -> None:
    status, commands = _run_step(
        "Tests",
        tmp_path,
        SELECTION="affected",
        CHANGED='["apps/frontend/src/a.ts","apps/backend/openapi.json"]',
        SELECTED=_tests(tmp_path, "src/a.test.ts", "src/(agents)/page.test.tsx"),
    )
    assert status == 0
    # Without --passWithNoTests: a run that finds no test file fails.
    assert commands == [
        "node scripts/affected-unit-tests.mjs apps/frontend/src/a.ts apps/backend/openapi.json",
        "npm run test -- --shard=2/2 src/a.test.ts src/(agents)/page.test.tsx",
    ]
    status, _ = _run_step(
        "Tests",
        tmp_path,
        SELECTION="affected",
        CHANGED='["apps/frontend/src/a.ts"]',
        SELECTED=_tests(tmp_path, "src/a.test.ts", "src/b.test.ts"),
        TOOL_STATUS="1",
    )
    assert status != 0, "a failing narrowed run fails the step"


def test_fewer_selected_files_than_shards_run_whole_in_the_first(tmp_path: Path) -> None:
    """Vitest fails a shard of more shards than files, so only shard 1 runs them."""
    selected = _tests(tmp_path, "src/a.test.ts")
    first = _run_step(
        "Tests", tmp_path, SELECTION="affected", CHANGED="[]", SELECTED=selected, SHARD="1/2"
    )
    assert first == (0, ["node scripts/affected-unit-tests.mjs ", "npm run test -- src/a.test.ts"])
    second = _run_step(
        "Tests", tmp_path, SELECTION="affected", CHANGED="[]", SELECTED=selected, SHARD="2/2"
    )
    assert second == (0, ["node scripts/affected-unit-tests.mjs "])


def test_no_affected_unit_test_passes_only_when_the_selector_says_so(tmp_path: Path) -> None:
    assert _run_step("Tests", tmp_path, SELECTION="affected", CHANGED="[]", SELECTED="NONE\n") == (
        0,
        ["node scripts/affected-unit-tests.mjs "],
    )


@pytest.mark.parametrize(
    "selected",
    [
        "",
        "src/missing.test.ts\n",
        "src/a.ts\n",
        "every unit test runs\nALL\n",
        "NONE\nsrc/a.test.ts\n",
    ],
)
def test_the_unit_tests_fail_on_output_the_selector_should_not_print(
    tmp_path: Path, selected: str
) -> None:
    """An empty output is what a selector that never ran its main() printed."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src/a.ts").write_text("")
    (tmp_path / "src/a.test.ts").write_text("")
    status, commands = _run_step(
        "Tests", tmp_path, SELECTION="affected", CHANGED="[]", SELECTED=selected
    )
    assert status != 0
    assert not [command for command in commands if command.startswith("npm")]


@pytest.mark.parametrize(("selection", "selected"), [("affected", "ALL\n"), ("all", ""), ("", "")])
def test_the_unit_tests_run_in_full_when_the_selection_says_so(
    tmp_path: Path, selection: str, selected: str
) -> None:
    status, commands = _run_step(
        "Tests", tmp_path, SELECTION=selection, CHANGED='["apps/frontend/x"]', SELECTED=selected
    )
    assert status == 0
    assert commands[-1] == "npm run test -- --shard=2/2"


def test_the_builds_are_skipped_only_when_the_classifier_says_so() -> None:
    """An empty output, as from a failed step, runs them, and with VS Code."""
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    assert jobs["web-build"]["if"] == (
        "needs.changes.outputs.web == 'true' && needs.changes.outputs.web_build != 'false'"
    )
    assert jobs["web-build"]["env"]["CLOUD_AGENT_BUILD_WITHOUT_VSCODE"] == (
        "${{ needs.changes.outputs.web_vscode == 'false' && '1' || '' }}"
    )
