"""Unreviewed PR code never shares a runner or credential with publication.

A fork's never reaches a persistent runner at all.

Exercise the workflow's runner expressions for every cell rather than accepting
an expression merely because it contains a hosted runner somewhere. Runner-group
restrictions are also required in GitHub: a fork can propose workflow edits.
"""

from __future__ import annotations

import ast
import base64
import json
import os
import re
import shlex
import subprocess
from itertools import product
from pathlib import Path
from typing import Any

import pytest
import yaml
from scripts.ci_image_matrix import image_matrix

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml"
CACHE_WORKFLOW = WORKFLOW.with_name("pr-caches.yml")
POOLS_ONLINE = {
    "general": ["self-hosted", "Linux", "X64", "chameleon"],
    "arm64": ["self-hosted", "Linux", "ARM64", "image-verify-arm64"],
}
POOLS_OFFLINE = {"general": ["ubuntu-24.04"], "arm64": ["ubuntu-24.04-arm"]}


def _document() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def _cache_document() -> dict:
    return yaml.safe_load(CACHE_WORKFLOW.read_text())


def _expression(
    value: str,
    event: str,
    cell: dict,
    *,
    fork: bool = False,
    author: str = "collaborator",
    head_ref: str = "topic",
    runner_environment: str = "github-hosted",
    pools_online: bool = True,
) -> Any:
    """Evaluate the small Actions expression subset used for runner routing.

    An explicit AST allowlist avoids executing workflow text as Python and fails
    on new syntax until the routing test understands it.
    """
    source = value.removeprefix("${{").removesuffix("}}").strip()
    # What .github/actions/runner-pools outputs: the self-hosted labels when a
    # runner of the pool is online, the hosted VM otherwise.
    pools = dict(POOLS_ONLINE if pools_online else POOLS_OFFLINE)
    if "needs.changes.outputs.general" in source:
        # `changes` also decides where a pull request's general jobs run.
        pools["general"] = json.loads(
            _expression(
                _document()["jobs"]["changes"]["outputs"]["general"],
                event,
                cell,
                fork=fork,
                author=author,
                head_ref=head_ref,
                pools_online=pools_online,
            )
        )
    # The pool action does not run on a pull request, so it outputs nothing.
    picked = "" if event == "pull_request" else json.dumps(pools["general"])
    source = source.replace("steps.pools.outputs.general", repr(picked))
    for job in ("changes", "commit", "pools"):
        for pool, labels in pools.items():
            source = source.replace(
                f"needs.{job}.outputs.{pool}", repr(json.dumps(labels, separators=(",", ":")))
            )
    repository = "freeinference/cloud-agent"
    head_repository = "contributor/cloud-agent" if fork else repository
    for name, replacement in {
        "github.event.pull_request.head.repo.full_name": head_repository,
        "github.event.pull_request.user.login": author,
        "github.head_ref": head_ref,
        "github.repository": repository,
        "github.event_name": event,
        "runner.environment": runner_environment,
        "matrix.artifact.name": cell.get("name"),
        "matrix.artifact.arch": cell.get("arch"),
        "matrix.artifact.runner": cell.get("runner"),
    }.items():
        source = source.replace(name, repr(replacement))
    source = source.replace("&&", " and ").replace("||", " or ")

    # The one negated call in use; Python has no `!`.
    source = source.replace("!startsWith(", "not startsWith(")

    def evaluate(node: ast.AST) -> Any:
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.BoolOp):
            result = evaluate(node.values[0])
            for operand in node.values[1:]:
                if (isinstance(node.op, ast.And) and not result) or (
                    isinstance(node.op, ast.Or) and result
                ):
                    return result
                result = evaluate(operand)
            return result
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            left, right = evaluate(node.left), evaluate(node.comparators[0])
            if isinstance(node.ops[0], ast.Eq):
                return left == right
            if isinstance(node.ops[0], ast.NotEq):
                return left != right
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not evaluate(node.operand)
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "startsWith"
            and len(node.args) == 2
        ):
            return evaluate(node.args[0]).startswith(evaluate(node.args[1]))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "fromJSON"
            and len(node.args) == 1
            and not node.keywords
        ):
            return json.loads(evaluate(node.args[0]))
        raise AssertionError(f"unsupported runner routing syntax: {ast.dump(node)}")

    return evaluate(ast.parse(source, mode="eval").body)


def _runner_labels(
    job: dict, event: str, cell: dict, *, fork: bool = False, pools_online: bool = True
) -> list[str]:
    runs_on = job["runs-on"]
    if isinstance(runs_on, list):
        return runs_on
    return _expression(runs_on, event, cell, fork=fork, pools_online=pools_online)


def _cells(job: dict) -> list[dict]:
    cells = job.get("strategy", {}).get("matrix", {}).get("artifact", [{}])
    if isinstance(cells, str):
        assert cells == "${{ fromJSON(needs.changes.outputs.artifacts) }}"
        return image_matrix("all")
    return cells


def _trusted_labels(name: str, cell: dict, pools: dict[str, list[str]]) -> list[str]:
    # The x64 image cells and `mcp` run where the catalog says: `chameleon`
    # for the runner and tunnel, a hosted VM for the sandbox. The arm64 cells
    # prefer the arm64 pool. Kata qualification uses `chameleon` only, the
    # Docker checks and the database tests a hosted VM. The rest prefer their
    # self-hosted pool and fall back to a hosted VM.
    hosted = ["ubuntu-24.04"]
    special = {
        "kata": ["self-hosted", "Linux", "X64", "chameleon"],
        # The classifier gates every image job, and picks the pools.
        "changes": hosted,
        "gitleaks": hosted,
        "ci-gate": hosted,
        "test-docker": hosted,
        "test-db": hosted,
        "compose": pools["arm64"],
    }
    if name in {"artifacts", "mcp"}:
        return pools["arm64"] if cell.get("arch") == "arm64" else json.loads(cell["runner"])
    return special.get(name, pools["general"])


# The hosted-only cache warmer has its own workflow, so its completion cannot
# delay the CI workflow's verdict used by publication.
CACHE_WARMER = "pr-caches"
SANDBOX_CACHE = "type=gha,scope=sandbox-amd64"


#: The jobs a pull request from this repository's own branches runs on the pool.
#: The image jobs stay hosted for every pull request.
GENERAL = {"lint", "test", "check", "web-build", "docs-build"}


def test_only_this_repositorys_pull_requests_reach_a_pool_and_only_for_general_jobs() -> None:
    """A fork's code runs on a VM made for it; a branch's general jobs use `chameleon`.

    The organization gets 20 hosted VMs at once, and pull requests queued for
    them while the pool stood idle.
    """
    wrong = []
    for name, job in _document()["jobs"].items():
        if name == "kata":
            continue  # Its explicit PR exclusion is checked below.
        for cell in _cells(job):
            hosted = "ubuntu-24.04-arm" if cell.get("arch") == "arm64" else "ubuntu-24.04"
            for fork in (True, False):
                pool = not fork and name in GENERAL
                expected = POOLS_ONLINE["general"] if pool else [hosted]
                labels = _runner_labels(job, "pull_request", cell, fork=fork)
                if labels != expected:
                    wrong.append((name, cell, "fork" if fork else "same repository", labels))
    assert not wrong


def test_a_dependabot_pull_request_stays_off_the_pool() -> None:
    """Its branch is in this repository, but the code it brings in is not from here."""
    general = "${{ fromJSON(needs.changes.outputs.general) }}"
    assert _expression(general, "pull_request", {}, author="dependabot[bot]") == ["ubuntu-24.04"]
    # Nor does the same branch when a person opens its pull request.
    branch = "dependabot/npm_and_yarn/apps/frontend/vite-9"
    assert _expression(general, "pull_request", {}, head_ref=branch) == ["ubuntu-24.04"]
    assert _expression(general, "pull_request", {}) == POOLS_ONLINE["general"]


def test_a_pull_request_on_the_pool_saves_no_dependency_cache() -> None:
    """Every pool runner has cache paths, and so cache entries, of its own.

    Saved per pull request as well, they would evict dev's node_modules and
    sandbox layers, which every pull request restores, from the 10GB limit.
    """
    checked = set()
    for name in GENERAL:
        for step in _document()["jobs"][name]["steps"]:
            uses, options = step.get("uses", ""), step.get("with", {})
            if uses.startswith("astral-sh/setup-uv@"):
                option, off, on = "save-cache", False, True
            elif uses.startswith("actions/setup-node@"):
                if options.get("package-manager-cache") is False:
                    assert "cache" not in options, name
                    continue
                option, off, on = "cache", "", "npm"
            else:
                assert not re.match(r"actions/cache(/save)?@", uses), (name, uses)
                continue
            for event, environment, expected in (
                ("pull_request", "self-hosted", off),
                ("push", "self-hosted", on),
                ("push", "github-hosted", on),
            ):
                value = _expression(options[option], event, {}, runner_environment=environment)
                assert value == expected, (name, event, environment)
            checked.add(name)
    assert checked == GENERAL


def test_trusted_events_prefer_self_hosted_pools_and_fall_back_to_hosted() -> None:
    wrong = []
    for name, job in _document()["jobs"].items():
        for cell in _cells(job):
            for event in ("push", "workflow_dispatch"):
                for online, pools in ((True, POOLS_ONLINE), (False, POOLS_OFFLINE)):
                    labels = _runner_labels(job, event, cell, pools_online=online)
                    if labels != _trusted_labels(name, cell, pools):
                        wrong.append((name, cell, event, f"online={online}", labels))
    assert not wrong


#: A GitHub-hosted VM of each architecture, the only runners publication uses.
HOSTED = {"amd64": ["ubuntu-24.04"], "arm64": ["ubuntu-24.04-arm"]}


def test_publication_runs_only_on_github_hosted_vms() -> None:
    """CI's preference for the self-hosted pools stops at publication.

    Every publish job holds a publishing credential or decides what a later one
    publishes, and the pools' machines run other repositories' jobs and keep
    what one job leaves for the next. So whichever of their runners are online,
    each job and cell runs on a hosted VM of its architecture; the acceptance
    starts the arm64 control and web images.
    """
    for event, online in product(("push", "workflow_run", "workflow_dispatch"), (True, False)):
        jobs = yaml.safe_load(WORKFLOW.with_name("publish.yml").read_text())["jobs"]
        for name, job in jobs.items():
            for cell in _cells(job):
                expected = HOSTED["arm64" if name == "acceptance" else cell.get("arch", "amd64")]
                assert _runner_labels(job, event, cell, pools_online=online) == expected, (
                    name,
                    cell.get("name"),
                )


def test_the_cache_warmer_cannot_delay_ci() -> None:
    """An optional cache warmer must not hold up the CI verdict Publish waits on.

    `pr-caches` runs dev's reviewed code on a hosted VM so that a pull request's
    caches match its own VM. Its separate workflow prevents a queued or slow
    hosted job from delaying the CI workflow's completion, which Publish waits
    for even after CI Gate has passed: an optional job in CI would still delay
    that workflow-level signal, so Publish waits for the CI workflow alone.
    """
    ci = _document()
    jobs = ci["jobs"]
    document = _cache_document()
    triggers = document.get("on") or document[True]
    assert triggers == {"push": {"branches": ["dev"]}}
    assert document["permissions"] == {"contents": "read"}
    assert set(document["jobs"]) == {CACHE_WARMER}
    assert CACHE_WARMER not in jobs
    assert document["name"] != ci["name"]
    warmer = document["jobs"][CACHE_WARMER]
    assert warmer["if"] == "github.event_name == 'push' && github.ref == 'refs/heads/dev'"
    assert warmer["runs-on"] == ["ubuntu-24.04"]
    assert warmer["continue-on-error"] is True
    assert "needs" not in warmer
    for name, job in jobs.items():
        needs = job.get("needs", [])
        assert CACHE_WARMER not in ([needs] if isinstance(needs, str) else needs), name
    assert warmer.get("permissions", document["permissions"]) == {"contents": "read"}
    assert "secrets." not in json.dumps(document)
    build = next(
        step for step in warmer["steps"] if "docker/build-push-action" in step.get("uses", "")
    )
    assert build["with"]["push"] is False
    assert build["with"]["outputs"] == "type=cacheonly", "the warmer exports layers, never an image"
    # What a cold hosted pull request imports (below).
    assert build["with"]["file"] == "deploy/sandbox/Dockerfile.agent-sandbox"
    assert build["with"]["cache-from"] == SANDBOX_CACHE
    assert build["with"]["cache-to"] == f"{SANDBOX_CACHE},mode=max"
    publish = yaml.safe_load(WORKFLOW.with_name("publish.yml").read_text())
    publish_triggers = publish.get("on") or publish[True]
    assert publish_triggers["workflow_run"]["workflows"] == [ci["name"]]
    assert publish_triggers["workflow_run"]["types"] == ["completed"]
    scripts = "\n".join(
        step.get("with", {}).get("script", "")
        for job in publish["jobs"].values()
        for step in job.get("steps", [])
    )
    assert set(re.findall(r"workflow_id:\s*'([^']+)'", scripts)) == {WORKFLOW.name}


def test_only_a_hosted_cell_imports_the_sandbox_layers() -> None:
    """A cold hosted VM imports what dev exported; a warm persistent builder never does.

    On a persistent builder the import downloads layers it already holds. No cell
    exports, either: a pull request must not be able to write what another one
    restores, and the persistent pools' uploads are too slow to carry it. A
    push's cell imports from dev's scope, which no pull request can write.
    """
    for event, runner_environment in product(
        ("pull_request", "push"), ("github-hosted", "self-hosted")
    ):
        jobs = _document()["jobs"]
        for name in ("artifacts", "mcp"):
            builds = [
                s for s in jobs[name]["steps"] if "docker/build-push-action" in s.get("uses", "")
            ]
            assert len(builds) == 2, name  # the build and its retry
            for build in builds:
                assert "cache-to" not in build["with"], name
                for cell in _cells(jobs[name]):
                    expected = (
                        SANDBOX_CACHE
                        if runner_environment == "github-hosted" and cell["name"] == "sandbox"
                        else ""
                    )
                    imported = _expression(
                        build["with"]["cache-from"],
                        event,
                        cell,
                        runner_environment=runner_environment,
                    )
                    assert imported == expected, (name, cell["name"])


def test_the_gate_waits_for_every_ci_job() -> None:
    """A job the gate does not wait for is a check that cannot fail a commit."""
    jobs = _document()["jobs"]
    gate = jobs["ci-gate"]
    assert set(gate["needs"]) == set(jobs) - {"ci-gate"}
    report = next(
        step
        for step in gate["steps"]
        if step.get("name") == "Every job succeeded or was deliberately skipped"
    )
    for need in gate["needs"]:
        assert f"${{{{ needs.{need}.result }}}}" in report["env"]["RESULTS"], need


def test_only_a_pull_request_cancels_its_run_in_progress() -> None:
    """A dev push waits for the run in progress instead of cancelling it.

    A pull request's new head supersedes the old one. A dev run is what releases
    its commits, and cancelling it on every push released nothing while merges
    kept arriving. GitHub keeps one run pending per group and replaces it with
    each newer push, so a burst still comes down to two runs.
    """
    concurrency = _document()["concurrency"]
    assert concurrency["group"] == "ci-${{ github.event_name }}-${{ github.ref }}"
    decides = concurrency["cancel-in-progress"]
    assert isinstance(decides, str), "a fixed value cannot treat the events differently"
    cancels = {"pull_request": True, "push": False, "workflow_dispatch": False}
    assert {event: _expression(decides, event, {}) for event in cancels} == cancels


def test_every_ci_job_stops_within_an_hour() -> None:
    """A queued push waits for the run in progress, however long a job in it takes.

    Without a limit, a job stuck on a broken runner would hold every later push
    for GitHub's 360-minute default. Cancelling on the next push used to be
    what freed one.
    """
    for name, job in _document()["jobs"].items():
        limit = job.get("timeout-minutes")
        assert isinstance(limit, int) and 0 < limit <= 60, (name, limit)


def test_every_release_job_has_a_time_limit() -> None:
    """A hung build would otherwise hold its VM, and the release, for six hours."""
    for workflow in ("publish.yml", "sync-main.yml"):
        jobs = yaml.safe_load(WORKFLOW.with_name(workflow).read_text())["jobs"]
        for name, job in jobs.items():
            assert isinstance(job.get("timeout-minutes"), int), (workflow, name)


def test_the_release_waits_for_a_queued_ci_run_and_the_one_ahead_of_it() -> None:
    """A push's CI run can wait for the whole run ahead of it, then take its own.

    So the publish job's wait covers two runs at CI's largest job limit. A commit
    that outlasts it is published by `workflow_run` instead, which attests no
    sandbox once dev has moved past the commit, and Hosts refuse that release.
    """
    longest = max(job["timeout-minutes"] for job in _document()["jobs"].values())
    wait = yaml.safe_load(WORKFLOW.with_name("publish.yml").read_text())["jobs"]["ci"]
    (verdict,) = [step for step in wait["steps"] if step.get("id") == "verdict"]
    (deadline,) = re.findall(r"Date\.now\(\) \+ (\d+) \* 60 \* 1000", verdict["with"]["script"])
    assert int(deadline) >= 2 * longest
    assert wait["timeout-minutes"] > int(deadline)


def test_warmed_dependency_caches_use_the_paths_pull_requests_restore() -> None:
    """The cache service keys an entry by its path; a different path never hits."""
    jobs = _document()["jobs"]
    warmer_job = _cache_document()["jobs"][CACHE_WARMER]
    warmer = "\n".join(step.get("run", "") for step in warmer_job["steps"])
    for name in ("lint", "test", "test-db", "artifacts", "mcp", "compose"):
        assert any(
            'echo "UV_CACHE_DIR=${RUNNER_TEMP}/uv-cache"' in step.get("run", "")
            for step in jobs[name]["steps"]
        ), name
    for name in ("check", "web-build"):
        assert any(
            'echo "npm_config_cache=${RUNNER_TEMP}/npm-cache"' in step.get("run", "")
            for step in jobs[name]["steps"]
        ), name
    assert 'echo "UV_CACHE_DIR=${RUNNER_TEMP}/uv-cache"' in warmer
    assert 'echo "npm_config_cache=${RUNNER_TEMP}/npm-cache"' in warmer
    node = next(step for step in warmer_job["steps"] if step.get("name") == "Set up Node")
    checks = next(
        step["with"] for step in jobs["check"]["steps"] if step.get("name") == "Set up Node"
    )
    # What a pull request on a hosted VM, a fork's included, restores.
    cache = _expression(checks["cache"], "pull_request", {}, fork=True)
    assert node["with"] == {**checks, "cache": cache}


def _uses(step: dict, action: str) -> bool:
    return step.get("uses", "").startswith(f"{action}@")


def test_only_the_warmer_saves_the_web_caches_and_only_pull_requests_restore_them() -> None:
    """A pull request cannot write an entry another one restores, and a push restores none.

    The warmer saves under the key the pull-request jobs restore, from the
    same path; any other key or path would never hit.
    """
    jobs = _document()["jobs"]
    warmer = _cache_document()["jobs"][CACHE_WARMER]["steps"]
    for job in jobs.values():
        for step in job.get("steps", []):
            assert not _uses(step, "actions/cache"), "actions/cache saves after the job"
            assert not _uses(step, "actions/cache/save"), "only the warmer saves"
            if _uses(step, "actions/cache/restore"):
                assert step["if"].startswith("github.event_name == 'pull_request'"), step

    def restores(job: str, path: str) -> list[dict]:
        return [
            step["with"]
            for step in jobs[job]["steps"]
            if _uses(step, "actions/cache/restore") and step["with"]["path"] == path
        ]

    lookup = next(step for step in warmer if step.get("name") == "Look up node_modules")
    assert lookup["with"]["lookup-only"] is True
    save = next(step for step in warmer if step.get("name") == "Save node_modules")
    assert save["with"] == {
        "path": "apps/frontend/node_modules",
        "key": "${{ steps.node-modules.outputs.cache-primary-key }}",
    }
    names = [step.get("name") for step in warmer]
    assert names.index("Fill the npm cache and node_modules") < names.index("Save node_modules")
    for job in ("check", "web-build"):
        (restored,) = restores(job, "apps/frontend/node_modules")
        assert restored == {"path": lookup["with"]["path"], "key": lookup["with"]["key"]}
        assert "restore-keys" not in restored, "only an exact match is that tree"
        install = next(
            step for step in jobs[job]["steps"] if step.get("name") == "Install dependencies"
        )
        assert install["if"] == "steps.node-modules.outputs.cache-hit != 'true'"
        assert install["run"] == "npm ci"

    saved = next(step for step in warmer if step.get("name") == "Save TypeScript's build info")
    (restored,) = restores("check", "apps/frontend/tsconfig.tsbuildinfo")
    assert saved["with"]["path"] == restored["path"]
    assert saved["with"]["key"] == "web-tsbuildinfo-${{ github.sha }}"
    assert restored["restore-keys"] == "web-tsbuildinfo-"


def test_pr_workflow_has_only_read_permissions_and_no_privileged_event_trigger() -> None:
    document = _document()
    triggers = document.get("on") or document[True]
    assert set(triggers) == {"push", "pull_request", "workflow_dispatch"}
    assert triggers["push"] == {"branches": ["main", "dev"]}
    assert document["permissions"] == {"contents": "read"}
    for name, job in document["jobs"].items():
        assert job.get("permissions", document["permissions"]) == {"contents": "read"}, name
        assert "secrets." not in json.dumps(job.get("env", {})), name
        assert "secrets." not in json.dumps(job.get("services", {})), name
        for step in job["steps"]:
            if "secrets." in json.dumps(step):
                condition = str(step.get("if"))
                if name == "artifacts":
                    # Its login also asks for a reviewed branch; `kata`'s job does.
                    condition = condition.removesuffix(
                        " && (github.ref == 'refs/heads/dev' || github.ref == 'refs/heads/main')"
                    )
                    assert condition != step["if"], "the login names no branch"
                assert condition == "github.event_name != 'pull_request'", name


#: Every workflow this repository runs, publication and synchronisation included.
WORKFLOWS = sorted([*WORKFLOW.parent.glob("*.yml"), *WORKFLOW.parent.glob("*.yaml")])
_PINNED = re.compile(r"[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-f]{40}")
_PINNED_LINE = re.compile(r"(?:-\s+)?uses:\s+\S+@[0-9a-f]{40} # v\d+(?:\.\d+)*")


def test_every_action_is_pinned_to_a_commit() -> None:
    """A tag can be moved to other code; a commit cannot.

    Publication runs these actions beside `packages: write`, `contents: write`
    and the Docker Hub token, on persistent runners where whatever a moved tag
    delivers can also outlive the job. Each reference therefore names the
    commit, and a comment names the release it is, which is how a person or an
    update tool knows what to move it to.
    """
    problems = []
    for workflow in WORKFLOWS:
        text = workflow.read_text()
        jobs = yaml.safe_load(text)["jobs"].values()
        references = [job["uses"] for job in jobs if "uses" in job]
        references += [
            step["uses"] for job in jobs for step in job.get("steps", []) if "uses" in step
        ]
        assert references, f"{workflow.name} uses no action; the check would prove nothing"
        remote = [reference for reference in references if not reference.startswith("./")]
        problems += [
            f"{workflow.name}: {reference} is not a commit"
            for reference in remote
            if not _PINNED.fullmatch(reference)
        ]
        lines = [
            line.strip()
            for line in text.splitlines()
            if re.match(r"\s*(?:-\s+)?uses:\s+(?!\./)", line)
        ]
        assert len(lines) == len(remote), workflow.name
        problems += [
            f"{workflow.name}: {line!r} names no release"
            for line in lines
            if not _PINNED_LINE.fullmatch(line)
        ]
    assert not problems, "\n".join(problems)


def _syncs(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if re.match(r"\s*uv sync\b", line)]


def test_every_uv_install_is_the_ci_pin_and_every_sync_refuses_a_stale_lock() -> None:
    """A bare `uv sync` re-resolves a uv.lock that no longer matches pyproject.toml.

    The images install the committed lock as it stands, so a job that tested a
    fresh resolution would vouch for packages no image ships. `--locked` makes
    that job fail instead, on every event and in every workflow.

    setup-uv without a `version` installs whichever uv release is newest that
    day. The jobs that only `uv run` install uv too, and some hold more than a
    read-only token while it runs: publication's cells beside `packages: write`
    and the signing identity, CI's trusted cells on the persistent runners. So
    every install names the one version CI pins, whether or not its job syncs,
    and each job that syncs installs it once, so all of them judge the lock alike.
    """
    problems = []
    for workflow in WORKFLOWS:
        document = yaml.safe_load(workflow.read_text())
        syncing, installing = [], []
        for name, job in document["jobs"].items():
            where = f"{workflow.name}: {name}"
            steps = job.get("steps", [])
            installs = [s for s in steps if "astral-sh/setup-uv@" in str(s.get("uses", ""))]
            for step in installs:
                if step.get("with", {}).get("version") != "${{ env.UV_VERSION }}":
                    problems.append(f"{where} installs another uv than CI pins")
            installing += installs
            syncs = [command for step in steps for command in _syncs(str(step.get("run", "")))]
            problems += [f"{where}: {sync}" for sync in syncs if "--locked" not in sync.split()]
            if syncs:
                syncing.append(name)
                if len(installs) != 1:
                    problems.append(f"{where} syncs and installs uv {len(installs)} times")
        if installing and document["env"]["UV_VERSION"] != _document()["env"]["UV_VERSION"]:
            problems.append(f"{workflow.name} pins another uv than ci.yml")
        if workflow.name in {"ci.yml", "publish.yml", "pr-caches.yml"}:
            assert syncing, f"{workflow.name} no longer syncs; the check would prove nothing"
            assert installing, f"{workflow.name} installs no uv; the check would prove nothing"
    assert not problems, "\n".join(problems)


def test_every_uv_command_of_ci_runs_the_images_python() -> None:
    """uv prefers the newest Python that a runner has to the one the workflow installs.

    It reads ``UV_PYTHON``, so the workflow that tests and the one that fills its caches set that
    one name for their whole run, and nothing in them names another version.
    """
    root = WORKFLOW.parents[2]
    shipped = {
        version
        for path in (root / "deploy").rglob("Dockerfile*")
        for version in re.findall(r"^FROM python:(\d+\.\d+)", path.read_text(), re.MULTILINE)
    }
    assert len(shipped) == 1
    for name in ("ci.yml", "pr-caches.yml"):
        workflow = WORKFLOW.with_name(name)
        text = workflow.read_text()
        assert {yaml.safe_load(text)["env"]["UV_PYTHON"]} == shipped, workflow.name
        assert len(re.findall(r"\bUV_PYTHON\s*[:=]", text)) == 1, workflow.name
        installed = re.findall(r"uv python install (.*)", text)
        assert set(installed) <= {"${{ env.UV_PYTHON }}"}, workflow.name
        assert not re.search(r"python-version|uv (?:run|sync|venv)\b[^\n]* --python\b", text)


def test_the_local_launcher_refuses_a_stale_lock_like_ci() -> None:
    """`make ci` is the local copy of these jobs; it must fail where they fail."""
    launcher = (WORKFLOW.parents[2] / "scripts/ci-local.sh").read_text()
    syncs = _syncs(launcher)
    assert syncs
    for command in syncs:
        assert "--locked" in command.split(), command


def test_no_checkout_leaves_its_token_for_the_steps_after_it() -> None:
    """A persisted token is one every later step can read and use.

    actions/checkout keeps it in a credentials file that git reads in the
    workspace. In a pull request's jobs the next steps are unreviewed code;
    in publication they are dependencies running beside `packages: write`
    or `contents: write`. No job fetches or pushes after its checkout but
    sync-main's, and that push is handed the token itself (below).
    """
    keeping = []
    for workflow in WORKFLOWS:
        checkouts = [
            (name, step)
            for name, job in yaml.safe_load(workflow.read_text())["jobs"].items()
            for step in job.get("steps", [])
            if str(step.get("uses", "")).startswith("actions/checkout@")
        ]
        assert checkouts, f"{workflow.name} checks nothing out; the check would prove nothing"
        keeping += [
            (workflow.name, name)
            for name, step in checkouts
            if step.get("with", {}).get("persist-credentials") is not False
        ]
    assert not keeping


_RECORDING_GIT = r"""#!/bin/sh
{
  printf 'call\n'
  printf 'argv %s\n' "$*"
  printf 'count %s\n' "${GIT_CONFIG_COUNT:-}"
  printf 'key %s\n' "${GIT_CONFIG_KEY_0:-}"
  printf 'value %s\n' "${GIT_CONFIG_VALUE_0:-}"
} >> "$GIT_CALLS"
if [ "$1" = rev-parse ]; then echo 0123456789abcdef0123456789abcdef01234567; fi
exit 0
"""


def test_sync_main_pushes_from_a_hosted_runner_alone() -> None:
    """The one job with a `contents: write` token never runs on the shared fleet.

    The `chameleon` machines also run other repositories' jobs, as accounts in
    the docker group, in reused workspaces: any of them could read the push's
    environment or leave a git hook for it.
    """
    jobs = yaml.safe_load(WORKFLOW.with_name("sync-main.yml").read_text())["jobs"]
    assert jobs["sync"]["runs-on"] == ["ubuntu-24.04"]
    assert all(job.get("runs-on") == ["ubuntu-24.04"] for job in jobs.values())


def test_sync_main_hands_its_token_to_the_push_alone(tmp_path: Path) -> None:
    """The fast-forward pushes with the header checkout would have persisted.

    Run with a recording git: the push alone carries it, in git's environment
    for that one command, never in an argument (any account on a shared runner
    can read a process's arguments) and never in a file.
    """
    sync = yaml.safe_load(WORKFLOW.with_name("sync-main.yml").read_text())["jobs"]["sync"]
    step = next(s for s in sync["steps"] if s.get("name") == "Fast-forward main to dev")
    assert step["env"] == {"PUSH_TOKEN": "${{ secrets.GITHUB_TOKEN }}"}
    script = step["run"]
    assert "${{" not in script, "the token reaches the script through its environment"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "git").write_text(_RECORDING_GIT)
    (bin_dir / "git").chmod(0o755)
    calls = tmp_path / "git-calls"
    # Longer than base64 writes on one line, so a wrapped header would show.
    token = "ghs_" + "recorded0123456789" * 6
    inherited = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG")}
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script],
        cwd=tmp_path,
        env={
            **inherited,
            "BASH_ENV": "/dev/null",
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "GIT_CALLS": str(calls),
            "PUSH_TOKEN": token,
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        },
        capture_output=True,
        text=True,
        check=True,
    )
    records = [
        {key: value for key, _, value in (line.partition(" ") for line in block.splitlines())}
        for block in calls.read_text().split("call\n")[1:]
    ]
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    pushes = [record for record in records if record["argv"].startswith("push")]
    assert [record["argv"] for record in pushes] == ["push origin main"]
    assert pushes[0]["count"] == "1"
    assert pushes[0]["key"] == "http.https://github.com/.extraheader"
    assert pushes[0]["value"] == f"AUTHORIZATION: basic {basic}"
    for record in records:
        assert token not in record["argv"] and basic not in record["argv"], record["argv"]
        if record is not pushes[0]:
            assert record["count"] == record["value"] == "", record["argv"]
    # The runner masks the header; nothing else names it or the token.
    printed = result.stdout.replace(f"::add-mask::{basic}\n", "") + result.stderr
    assert token not in printed and basic not in printed


def _builder_script(job: str) -> str:
    return next(
        step["run"]
        for step in _document()["jobs"][job]["steps"]
        if step.get("name") == "Reuse this runner's builder, or make one"
    ).replace("${{ matrix.artifact.name }}", "sandbox")


@pytest.mark.parametrize(
    ("event", "environment"),
    [
        ("pull_request", "github-hosted"),
        ("push", "self-hosted"),
        # A trusted event that fell back to a hosted VM: its runner name has
        # spaces, which buildx refuses, and the VM is discarded anyway.
        ("push", "github-hosted"),
    ],
)
def test_builder_configuration_is_disposable_for_prs_and_persistent_for_pushes(
    tmp_path: Path, event: str, environment: str
) -> None:
    """Execute both branches without contacting a daemon or a registry."""
    script = _builder_script("artifacts")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text("#!/bin/sh\nexit 0\n")
    docker.chmod(0o755)
    runner_temp = tmp_path / "job-temp"
    runner_workspace = tmp_path / "persistent-runner" / "work"
    github_env = tmp_path / "github-env"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_EVENT_NAME": event,
        "GITHUB_REPOSITORY": "HarvardMadSys/cloud-agent",
        "GITHUB_RUN_ID": "123",
        "GITHUB_RUN_ATTEMPT": "2",
        "GITHUB_ENV": str(github_env),
        "RUNNER_TEMP": str(runner_temp),
        "RUNNER_WORKSPACE": str(runner_workspace),
        "RUNNER_NAME": "GitHub Actions 1000050955"
        if environment == "github-hosted"
        else "trusted-runner",
        "RUNNER_ENVIRONMENT": environment,
    }
    subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env, check=True)
    outputs = dict(line.split("=", 1) for line in github_env.read_text().splitlines())
    if environment == "github-hosted":
        assert outputs["BUILDX_CONFIG"] == str(runner_temp / "buildx")
        assert outputs["BUILDER"] == "ci-123-2-sandbox"
        assert not runner_workspace.parent.exists()
    else:
        assert outputs["BUILDX_CONFIG"] == str(
            runner_workspace.parent / "buildx" / "trusted-runner"
        )
        assert outputs["BUILDER"] == "ci-trusted-runner"


@pytest.mark.parametrize("removal_fails", [False, True])
def test_a_persistent_builder_caps_its_cache_and_is_recreated_when_the_cap_changes(
    tmp_path: Path, removal_fails: bool
) -> None:
    """buildkitd keeps up to 100GB per builder by default; one per runner filled a disk.

    The jobs sharing a runner's builder set it up identically: two configs for
    one builder would have each job recreate it, cold, for the other.
    """
    script = _builder_script("artifacts")
    assert script == _builder_script("mcp")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    calls = tmp_path / "docker-calls"
    made = shlex.quote(str(tmp_path / "made"))
    docker = bin_dir / "docker"
    # Records each call. A builder exists from `buildx create` until `buildx rm`,
    # which leaves it in place (and fails) when the removal is to fail.
    docker.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> {shlex.quote(str(calls))}\n'
        'case "$1 $2" in\n'
        f'  "buildx create") touch {made} ;;\n'
        f'  "buildx inspect") [ -e {made} ] || exit 1 ;;\n'
        f'  "buildx rm") [ -e "$REMOVAL_FAILS" ] && exit 1; rm -f {made} ;;\n'
        "esac\n"
        "exit 0\n"
    )
    docker.chmod(0o755)
    runner_workspace = tmp_path / "persistent-runner" / "work"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_EVENT_NAME": "push",
        "GITHUB_REPOSITORY": "HarvardMadSys/cloud-agent",
        "GITHUB_RUN_ID": "123",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_ENV": str(tmp_path / "github-env"),
        "RUNNER_TEMP": str(tmp_path / "job-temp"),
        "RUNNER_WORKSPACE": str(runner_workspace),
        "RUNNER_NAME": "trusted-runner",
        "RUNNER_ENVIRONMENT": "self-hosted",
        "REMOVAL_FAILS": str(tmp_path / "removal-fails"),
    }
    config = runner_workspace.parent / "buildx" / "trusted-runner" / "buildkitd.toml"

    def run() -> list[str]:
        calls.write_text("")
        subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env, check=True)
        return calls.read_text().splitlines()

    def creates(log: list[str]) -> list[str]:
        return [call for call in log if call.startswith("buildx create")]

    first = run()
    assert 'maxUsedSpace = "20GB"' in config.read_text()
    assert [f"--buildkitd-config {config}" in call for call in creates(first)] == [True]

    # The same cap again: the warm builder is kept.
    second = run()
    assert not [call for call in second if call.startswith("buildx rm")]
    assert not creates(second)

    # A builder made under another cap is replaced by one made under this one.
    config.write_text(config.read_text().replace("20GB", "100GB"))
    if removal_fails:
        (tmp_path / "removal-fails").touch()
    third = run()
    assert "buildx rm ci-trusted-runner" in third
    if removal_fails:
        # Nothing recorded, so the next job tries the removal again.
        assert not creates(third)
        assert '"100GB"' in config.read_text()
        assert not config.with_name("buildkitd.toml.next").exists()
        (tmp_path / "removal-fails").unlink()
        third = run()
        assert "buildx rm ci-trusted-runner" in third
    rebuilt = creates(third)
    assert len(rebuilt) == 1 and f"--buildkitd-config {config}" in rebuilt[0]
    assert third.index("buildx rm ci-trusted-runner") < third.index(rebuilt[0])
    assert 'maxUsedSpace = "20GB"' in config.read_text()


def test_the_test_database_leaves_no_volume_on_a_persistent_runner() -> None:
    """postgres declares its data directory a volume; the runner removes services without it."""
    service = _document()["jobs"]["test-db"]["services"]["postgres"]
    assert "--tmpfs /var/lib/postgresql/data:rw,size=4g" in service["options"]


_ROOT = Path(__file__).parents[2]


def test_removed_containers_take_their_anonymous_volumes() -> None:
    """`docker rm -f` leaves an image's declared volumes behind on a persistent runner."""
    for workflow in ("ci.yml", "publish.yml"):
        text = (_ROOT / ".github" / "workflows" / workflow).read_text()
        assert not re.findall(r"docker rm -f(?![a-z])", text), workflow


def test_what_ci_runs_removes_containers_with_their_volumes() -> None:
    """The scripts and live tests CI runs on persistent runners, not just the workflows.

    A forced removal without its volumes is how the smoke job's postgres left a
    data volume per run on spark2 after the workflows themselves were fixed.
    """
    removals = r"""(?<!["']image["'], )(?<!["']volume["'], )["']rm["'],\s*["'](?:-f|--force)["'](?!,\s*["']--volumes)"""
    scripts = [
        path
        for directory in ("deploy/release", "tests/external")
        for path in sorted((_ROOT / directory).glob("*.py"))
    ]
    assert scripts
    assert not [path.name for path in scripts if re.search(removals, path.read_text())]


def test_sandbox_disk_cleanup_runs_only_for_hosted_sandbox_cells() -> None:
    """Persistent runners and other artifact cells must retain their SDKs and caches."""
    for event, runner_environment in product(
        ("pull_request", "push"), ("github-hosted", "self-hosted")
    ):
        artifacts = _document()["jobs"]["artifacts"]
        cleanup = [step for step in artifacts["steps"] if step.get("name", "").startswith("Free ")]
        assert len(cleanup) == 2
        for cell in _cells(artifacts):
            expected = runner_environment == "github-hosted" and cell["name"] == "sandbox"
            for step in cleanup:
                assert (
                    _expression(step["if"], event, cell, runner_environment=runner_environment)
                    is expected
                )


GIB_IN_KIB = 1024 * 1024
FREED = [
    "sudo",
    "rm",
    "-rf",
    "/usr/local/lib/android",
    "/usr/share/dotnet",
    "/opt/ghc",
    "/opt/hostedtoolcache/CodeQL",
    "docker",
    "buildx",
    "prune",
    "--builder",
    "ci-pr-123-2-sandbox",
    "--all",
    "--force",
]


@pytest.mark.parametrize(
    ("available_kib", "expected"),
    [
        (None, FREED),  # a df that says nothing is treated as a full disk
        (39 * GIB_IN_KIB, FREED),  # a private repository's runner
        (41 * GIB_IN_KIB, []),
    ],
    ids=["unreadable", "tight", "just-enough"],
)
def test_sandbox_disk_cleanup_keeps_loaded_images_and_other_builder_caches(
    tmp_path: Path, available_kib: int | None, expected: list[str]
) -> None:
    """Execute cleanup with command recorders instead of SDK files or a Docker daemon.

    Only a runner short of space pays the 90s deletion. Whatever it frees, it
    frees nothing else: no loaded image, no other builder's cache.
    """
    steps = _document()["jobs"]["artifacts"]["steps"]
    sdks = next(
        step
        for step in steps
        if step.get("name") == "Free unused SDKs on the hosted sandbox runner"
    )
    cache = next(
        step
        for step in steps
        if step.get("name") == "Free the hosted sandbox builder's unused cache"
    )
    builder = next(
        step for step in steps if step.get("name") == "Reuse this runner's builder, or make one"
    )
    retry = next(
        step for step in steps if step.get("name") == "Build ${{ matrix.artifact.name }} (retry)"
    )
    uv = next(step for step in steps if step.get("name") == "Install uv")
    assert steps.index(sdks) < steps.index(builder)
    assert steps.index(retry) < steps.index(cache) < steps.index(uv)

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    commands = tmp_path / "commands"
    for tool in ("sudo", "docker"):
        executable = bin_dir / tool
        executable.write_text(
            '#!/bin/sh\nprintf "%s\\n" "${0##*/}" "$@" >> "$CLEANUP_COMMAND_LOG"\n'
        )
        executable.chmod(0o755)
    # `df --output=avail -k /` prints a header and the free KiB.
    df = bin_dir / "df"
    df.write_text(
        "#!/bin/sh\nexit 0\n"
        if available_kib is None
        else f'#!/bin/sh\nprintf "     Avail\\n %s\\n" {available_kib}\n'
    )
    df.chmod(0o755)
    # Define recorders inside Bash so managed shell startup cannot reorder PATH
    # and expose the host's real sudo, Docker, or df commands.
    recorders = "\n".join(
        f'{tool}() {{ {shlex.quote(str(bin_dir / tool))} "$@"; }}'
        for tool in ("sudo", "docker", "df")
    )
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "CLEANUP_COMMAND_LOG": str(commands),
        "BUILDER": "ci-pr-123-2-sandbox",
        "IMAGE_TAG": "sandbox:ci-123-2-sandbox",
    }
    for step in (sdks, cache):
        subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)
        subprocess.run(
            ["bash", "-c", f"{recorders}\n{step['run']}"],
            cwd=tmp_path,
            env=env,
            check=True,
        )
    recorded = commands.read_text().splitlines() if commands.exists() else []
    assert recorded == expected


def test_real_kata_probe_is_unreachable_from_pull_requests_and_reported_as_skipped() -> None:
    """A green PR is never presented as qualification of a deployment host."""
    jobs = _document()["jobs"]
    kata = jobs["kata"]
    assert "github.event_name != 'pull_request'" in str(kata.get("if", ""))
    assert "github.ref == 'refs/heads/dev'" in kata["if"]
    assert kata["runs-on"] == ["self-hosted", "Linux", "X64", "chameleon"]
    report = next(
        step
        for step in jobs["ci-gate"]["steps"]
        if step.get("name") == "Report the pull request qualification boundary"
    )
    assert report["if"] == "github.event_name == 'pull_request'"
    assert "skipped" in report["run"] and "GITHUB_STEP_SUMMARY" in report["run"]


# The persistent pools run under accounts that have no sudo, beside other
# repositories' runner accounts on the same machines. So every workflow is
# checked for every event and cell that routes a job to them: a step that calls
# sudo must be unreachable there, Chromium's system packages (which Playwright
# installs through sudo) are a hosted runner's alone, and no step uses a fixed
# name in the machines' shared /tmp.
SUDO = re.compile(r"(?:^|[\s;&|(!`{])sudo(?=\s|$)")
SHARED_TMP = re.compile(r"(?:^|[\s=:'\"(])/tmp/")


def _script(step: dict) -> str:
    """A step's shell without its comment lines, which may name sudo freely."""
    lines = str(step.get("run", "")).splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith("#"))


def _self_hosted_routes(document: dict) -> list[tuple[str, dict, str, dict]]:
    """Every (job, event, cell) of a workflow whose runner labels are self-hosted."""
    triggers = document.get("on") or document[True]
    events = [triggers] if isinstance(triggers, str) else sorted(triggers)
    return [
        (name, job, event, cell)
        for name, job in document["jobs"].items()
        for event in events
        for cell in _cells(job)
        if "self-hosted" in _runner_labels(job, event, cell)
    ]


def test_no_self_hosted_step_can_call_sudo_or_use_a_fixed_name_in_the_shared_tmp() -> None:
    """A sudo step is unreachable wherever its job lands on a persistent runner.

    Every runner account on a machine shares its sticky /tmp. A file another
    account left at a fixed name there cannot be replaced (fs.protected_regular),
    so the step fails on whichever account comes second. RUNNER_TEMP belongs to
    one runner process, and mktemp picks a fresh name.
    """
    problems, guarded = [], set()
    for path in WORKFLOWS:
        for name, job, event, cell in _self_hosted_routes(yaml.safe_load(path.read_text())):
            for step in job.get("steps", []):
                script = _script(step)
                where = (path.name, name, step.get("name"), event, cell.get("name"))
                if SHARED_TMP.search(script):
                    problems.append(("a fixed name in /tmp", *where))
                if not SUDO.search(script):
                    continue
                if "if" not in step or (
                    _expression(step["if"], event, cell, runner_environment="self-hosted")
                    is not False
                ):
                    problems.append(("sudo", *where))
                guarded.add(path)
    assert not problems
    # The SDK cleanup that `artifacts` runs only on its hosted sandbox cell,
    # seen through the image cells that run on a pool: the check above did
    # see the step it exists for.
    assert WORKFLOW in guarded


@pytest.mark.parametrize(
    ("environment", "build"), [("github-hosted", "true"), ("self-hosted", "false")]
)
def test_only_a_hosted_runner_installs_the_browser_system_packages(
    tmp_path: Path, environment: str, build: str
) -> None:
    """`playwright install --with-deps` apt-installs Chromium's libraries through sudo.

    A persistent runner has them provisioned and no sudo to install them with,
    so it downloads the browser alone. The step runs here with recorders in place
    of npx, npm, node and sudo, as each kind of runner would run it. They are
    programs on PATH, since `timeout` and the build's own shell run them.
    """
    steps = {
        id(step): step
        for job in _document()["jobs"].values()
        for step in job.get("steps", [])
        if "playwright install" in _script(step)
    }
    assert len(steps) == 1
    (step,) = steps.values()
    script = re.sub(r"\$\{\{\s*runner\.environment\s*\}\}", environment, step["run"])
    assert "${{" not in script
    commands = tmp_path / "commands"
    recorders = tmp_path / "bin"
    recorders.mkdir()
    for tool in ("npx", "npm", "node", "sudo"):
        recorder = recorders / tool
        recorder.write_text(
            f'#!/bin/sh\nprintf "%s\\n" "{tool} $*" >> {shlex.quote(str(commands))}\n'
        )
        recorder.chmod(0o755)
    env = {key: value for key, value in os.environ.items() if key != "BASH_ENV"}
    # The first shard builds the app while the browser downloads.
    env |= {
        "BUILD": build,
        "RUNNER_TEMP": str(tmp_path),
        "PATH": f"{recorders}{os.pathsep}{env['PATH']}",
    }
    subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env, check=True)
    recorded = commands.read_text().splitlines()
    builds = [line for line in recorded if line.startswith("node ")]
    assert builds == (["node e2e/server.mjs --build-only"] if build == "true" else [])
    installs = [line for line in recorded if line.startswith("npx playwright install")]
    assert installs == [
        "npx playwright install --with-deps chromium"
        if environment == "github-hosted"
        else "npx playwright install chromium"
    ]
    assert not [line for line in recorded if line.startswith("sudo")]
