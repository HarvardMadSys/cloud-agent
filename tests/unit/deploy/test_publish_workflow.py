"""The publication workflow: what may reach it, and what it must not skip.

CI cannot show any of this, because CI is what it governs.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml
from deploy.release import (
    artifact_catalog,
    generate_artifact_contracts,
    publish_inputs as pi,
    release_manifest as rm,
)
from scripts.ci_image_matrix import image_matrix

REPO_ROOT = Path(__file__).resolve().parents[3]
PUBLISH = REPO_ROOT / ".github/workflows/publish.yml"
CI = REPO_ROOT / ".github/workflows/ci.yml"


@functools.cache
def workflow() -> dict[str, Any]:
    """Parsed once per process: every test here only reads it."""
    return yaml.safe_load(PUBLISH.read_text())


def triggers() -> dict[str, Any]:
    document = workflow()
    # YAML reads a bare `on` as the boolean true.
    return document.get("on") or document[True]


def job(name: str) -> dict[str, Any]:
    return workflow()["jobs"][name]


def steps(job_name: str) -> list[dict[str, Any]]:
    return job(job_name)["steps"]


def step(fragment: str, job_name: str = "artifacts") -> dict[str, Any]:
    for candidate in steps(job_name):
        if fragment in str(candidate.get("name", "")):
            return candidate
    raise AssertionError(f"no step in {job_name} matches {fragment!r}")


def position(fragment: str, job_name: str = "artifacts") -> int:
    for index, candidate in enumerate(steps(job_name)):
        if fragment in str(candidate.get("name", "")):
            return index
    raise AssertionError(f"no step in {job_name} matches {fragment!r}")


def live_lines(script: str) -> list[str]:
    return [
        line.strip()
        for line in script.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


# ---------------------------------------------------------------- reachability


def test_publication_is_never_reachable_from_a_pull_request() -> None:
    """No `pull_request`: a run is a push to dev, CI finishing on dev, or a hand."""
    assert set(triggers()) == {"push", "workflow_run", "workflow_dispatch"}
    assert triggers()["push"] == {"branches": ["dev"]}
    assert triggers()["workflow_run"] == {
        "workflows": ["CI"],
        "branches": ["dev"],
        "types": ["completed"],
    }
    assert workflow()["concurrency"]["cancel-in-progress"] is False


def test_the_gate_admits_a_push_to_dev_or_ci_finishing_green_on_one() -> None:
    condition = job("commit")["if"]
    for fragment in (
        "github.event_name == 'workflow_dispatch'",
        "(github.event_name == 'push' && github.ref == 'refs/heads/dev')",
        "github.event.workflow_run.event == 'push'",
        "github.event.workflow_run.head_branch == 'dev'",
        "github.event.workflow_run.head_repository.full_name == github.repository",
        "github.event.workflow_run.conclusion == 'success'",
    ):
        assert fragment in condition, fragment


def test_a_named_commit_must_be_on_dev_with_its_own_green_ci() -> None:
    """A dispatch can name anything. The job proves what the event would have said."""
    resolve = live_lines(str(step("Resolve the commit", "commit")["run"]))
    assert any(line.startswith("if ! git merge-base --is-ancestor") for line in resolve)
    assert "exit 1" in resolve
    assert 'echo "tag=agent-${sha}" >> "${GITHUB_OUTPUT}"' in resolve
    checkout = steps("commit")[0]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"]["ref"] == "dev", (
        "the ancestry check is against dev, whatever was dispatched"
    )

    required = step("Require the commit's own CI", "commit")
    # A push waits in the `ci` job instead.
    assert required["if"] == "github.event_name != 'push'"
    script = str(required["with"]["script"])
    for fragment in (
        "listWorkflowRuns",
        "workflow_id: 'ci.yml'",
        "head_sha: sha",
        "event: 'push'",
        "status: 'success'",
        "core.setFailed",
    ):
        assert fragment in script, fragment


def test_a_published_release_is_never_rebuilt_or_rewritten() -> None:
    script = str(step("Refuse to overwrite", "commit")["with"]["script"])
    assert "getReleaseByTag" in script
    assert "core.setOutput('existing', 'true')" in script
    assert "error.status !== 404" in script
    assert job("artifacts")["if"] == (
        "needs.commit.outputs.existing == '' && needs.commit.outputs.dropped == ''"
    )
    for name in ("acceptance", "ci"):
        assert job(name)["if"] == "needs.commit.outputs.existing == ''", name
    assert job("publish")["if"] == (
        "needs.commit.outputs.existing == '' && needs.ci.outputs.green == 'true'"
    )
    assert job("artifacts")["needs"] == "commit"
    assert job("acceptance")["needs"] == ["commit", "artifacts"]
    assert job("ci")["needs"] == ["commit", "acceptance"]
    assert job("publish")["needs"] == ["commit", "acceptance", "ci"]


def test_nothing_is_published_until_ci_passed_this_exact_commit() -> None:
    """A push builds alongside CI; only CI's own verdict on it releases it."""
    ci = job("ci")
    assert ci["permissions"] == {"actions": "read"}
    assert ci["outputs"] == {"green": "${{ steps.verdict.outputs.green }}"}
    wait = step("Wait for CI to conclude", "ci")
    assert wait["id"] == "verdict"
    assert wait["with"]["script"]
    script = live_lines(str(wait["with"]["script"]))
    joined = "\n".join(script)
    for fragment in (
        "listWorkflowRuns",
        "workflow_id: 'ci.yml'",
        "head_sha: sha,",
        "event: 'push',",
        "run.status === 'completed'",
        "const green = run.conclusion === 'success';",
        "core.setOutput('green', green ? 'true' : 'false');",
        "core.setFailed(",
    ):
        assert fragment in joined, fragment
    assert "status: 'success'" not in joined, "the wait must see a run that is still going"
    assert wait["env"]["SHA"] == "${{ needs.commit.outputs.sha }}"


#: Runs a step's script as actions/github-script does, on a clock its own waits advance. The last
#: poll's answer repeats, and a null one is an API error.
_SCRIPT_HARNESS = """
const [script, polls] = [process.argv[1], JSON.parse(process.argv[2])];
let now = 0;
let polled = 0;
const seen = { outputs: {}, queries: [] };
Date.now = () => now;
globalThis.setTimeout = (resume, wait) => { now += wait; queueMicrotask(resume); };
const listWorkflowRuns = async (query) => {
  seen.queries.push(query);
  const runs = polls[Math.min(polled++, polls.length - 1)];
  if (runs === null) throw new Error('API rate limit exceeded');
  return { data: { workflow_runs: runs.map(([id, status, conclusion]) => ({ id, status, conclusion })) } };
};
const github = { rest: { actions: { listWorkflowRuns } } };
const context = { repo: { owner: 'o', repo: 'r' } };
const say = () => {};
const core = {
  setOutput: (k, v) => { seen.outputs[k] = v; },
  setFailed: (why) => { seen.failed = why; },
  notice: say, info: say, warning: say,
};
const AsyncFunction = (async () => {}).constructor;
new AsyncFunction('github', 'context', 'core', script)(github, context, core).then(() => {
  console.log(JSON.stringify({ ...seen, minutes: now / 60000 }));
});
"""
_PENDING = [7, "pending", None]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
@pytest.mark.parametrize(
    ("polls", "builds", "polled"),
    [
        pytest.param([[_PENDING], [_PENDING], [[7, "queued", None]]], True, 3, id="gets-its-turn"),
        pytest.param([[], [[7, "in_progress", None]]], True, 2, id="not-created-yet"),
        pytest.param([[[7, "completed", "success"]]], True, 1, id="already-green"),
        pytest.param([[_PENDING], [[7, "completed", "cancelled"]]], False, 2, id="replaced"),
        pytest.param([[[7, "completed", "failure"]]], False, 1, id="already-failed"),
        pytest.param(
            [[[3, "completed", "cancelled"], [7, "in_progress", None]]], True, 1, id="newest-run"
        ),
        pytest.param([None, [_PENDING], [[7, "queued", None]]], True, 3, id="api-error"),
        pytest.param([[_PENDING]], True, 180, id="no-turn-within-the-hour"),
    ],
)
def test_a_push_builds_only_once_its_ci_run_has_its_turn(
    polls: list[Any], builds: bool, polled: int
) -> None:
    """A newer push cancels a run still waiting its turn, and nothing publishes that commit."""
    wait = step("Wait until the commit's CI has its turn", "commit")
    assert wait["if"] == "github.event_name == 'push' && steps.existing.outputs.existing == ''"
    assert wait["env"] == {"SHA": "${{ steps.target.outputs.sha }}"}
    assert job("commit")["outputs"]["dropped"] == "${{ steps.turn.outputs.dropped }}"
    assert wait["id"] == "turn"

    ran = subprocess.run(
        ["node", "-e", _SCRIPT_HARNESS, wait["with"]["script"], json.dumps(polls)],
        env={**os.environ, "SHA": "c0ffee"},
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )

    seen = json.loads(ran.stdout)
    assert seen["outputs"] == ({} if builds else {"dropped": "true"})
    # The whole query: a `status` in it would hide the runs that are waiting or cancelled.
    query = {"owner": "o", "repo": "r", "workflow_id": "ci.yml", "head_sha": "c0ffee"}
    assert seen["queries"] == [{**query, "event": "push", "per_page": 20}] * polled
    assert seen["minutes"] < job("commit")["timeout-minutes"]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
@pytest.mark.parametrize(
    ("polls", "outputs", "failed"),
    [
        pytest.param(
            [None, [[7, "in_progress", None]], None, [[7, "completed", "success"]]],
            {"green": "true"},
            False,
            id="api-errors-on-the-way",
        ),
        pytest.param([None], {}, True, id="the-api-never-answers"),
    ],
)
def test_the_release_waits_for_cis_verdict_through_api_errors(
    polls: list[Any], outputs: dict[str, str], failed: bool
) -> None:
    """One failed request lost the release after every image was built and accepted."""
    wait = step("Wait for CI to conclude", "ci")
    ran = subprocess.run(
        ["node", "-e", _SCRIPT_HARNESS, wait["with"]["script"], json.dumps(polls)],
        env={**os.environ, "SHA": "c0ffee"},
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )

    seen = json.loads(ran.stdout)
    assert seen["outputs"] == outputs
    assert ("failed" in seen) is failed
    assert seen["minutes"] < job("ci")["timeout-minutes"]


# --------------------------------------------------------------------- matrix


def test_the_matrix_is_the_one_ci_verifies() -> None:
    """Both workflows consume projections of the reviewed catalog.

    The same cells, field for field, except the runner.
    """
    mine = job("artifacts")["strategy"]["matrix"]["artifact"]
    assert yaml.safe_load(CI.read_text())["jobs"]["artifacts"]["strategy"]["matrix"][
        "artifact"
    ] == ("${{ fromJSON(needs.changes.outputs.artifacts) }}")
    assert mine == [entry.matrix_cell(publish=True) for entry in artifact_catalog.artifacts()]
    verified = image_matrix("all")
    assert [cell["name"] for cell in mine] == [cell["name"] for cell in verified]
    for published, checked in zip(mine, verified, strict=True):
        assert {**published, "runner": ""} == {**checked, "runner": ""}, published["name"]
    assert generate_artifact_contracts.stale_outputs() == []
    assert job("artifacts")["strategy"]["fail-fast"] is False
    # The cells are the ones the collector assembles into the manifest.
    assert (
        {cell["name"] for cell in mine}
        == set(pi.expected_cells())
        == {
            "control",
            "web-root",
            "runner",
            "sandbox",
            "tunnel",
        }
    )


def test_every_checkout_pins_the_vetted_commit() -> None:
    for job_name in ("artifacts", "acceptance", "publish"):
        checkouts = [
            s for s in steps(job_name) if str(s.get("uses", "")).startswith("actions/checkout@")
        ]
        assert checkouts, job_name
        for checkout in checkouts:
            assert checkout["with"]["ref"] == "${{ needs.commit.outputs.sha }}", job_name


# ---------------------------------------------------------------------- cells


def test_every_cell_pushes_by_digest_under_the_registry_prefix() -> None:
    for fragment in (
        "Build ${{ matrix.artifact.name }} and push it by digest",
        "Build ${{ matrix.artifact.name }} and push it by digest (retry)",
    ):
        build = step(fragment)
        outputs = str(build["with"]["outputs"])
        for option in ("push-by-digest=true", "name-canonical=true", "push=true"):
            assert option in outputs, f"{fragment}: {option}"
        assert "name=${{ env.PUBLISH_REPOSITORY }}" in outputs
        assert "tags" not in build["with"], "a tag can be moved; the manifest names digests"
        assert build["with"].get("load") is not True
        assert build["with"]["platforms"] == "linux/${{ matrix.artifact.arch }}"
        assert "SOURCE_COMMIT=${{ env.SHA }}" in str(build["with"]["build-args"])

    for key in ("IMAGE_REPOSITORY", "SANDBOX_REPOSITORY"):
        assert workflow()["env"][key].startswith(rm.REGISTRY_PREFIX), key
    naming = str(step("Name this cell")["run"])
    assert 'if [ "${{ matrix.artifact.name }}" = "sandbox" ]' in naming
    assert "PUBLISH_REPOSITORY=${SANDBOX_REPOSITORY}" in naming
    assert "PUBLISH_REPOSITORY=${IMAGE_REPOSITORY}" in naming
    assert "SHA=${{ needs.commit.outputs.sha }}" in naming


def test_only_the_first_build_and_the_cache_may_fail_quietly() -> None:
    """The first build is retried, and a build without a cache only takes longer."""
    quiet = [s["name"] for s in steps("artifacts") if s.get("continue-on-error")]
    assert quiet == [
        "Take the release cache this workflow signed",
        "Build ${{ matrix.artifact.name }} and push it by digest",
        "Read the digest of the cache this build stored",
        "Sign the cache this build stored",
    ]
    retry = step("(retry)")
    assert retry["if"] == "steps.push.outcome == 'failure'"
    assert "continue-on-error" not in retry
    digest = str(step("Record the digest")["run"])
    assert "FIRST:-${RETRY:-}" in digest
    assert "sha256:[0-9a-f]{64}" in digest and "exit 1" in digest


def test_the_smoke_runs_on_the_bytes_the_registry_holds() -> None:
    """Push, pull the digest back, start that. Not the builder's copy."""
    assert (
        position("Record the digest")
        < position("Pull the pushed digest")
        < position("Start it")
        < position("Record what this cell published")
        < position("Tag the digest")
        < position("Hand the record")
    )
    pull = str(step("Pull the pushed digest")["run"])
    assert 'docker pull "${IMAGE_REF}"' in pull
    assert 'docker tag "${IMAGE_REF}" "${IMAGE_TAG}"' in pull
    smoke = str(step("Start it")["run"])
    assert "deploy/release/smoke.py" in smoke
    assert '--image "${IMAGE_TAG}"' in smoke
    assert '--revision "${SHA}"' in smoke
    assert "${{ matrix.artifact.smoke_args }}" in smoke


def test_the_sandbox_is_attested_by_the_digest_it_was_pushed_as() -> None:
    """A Host is given a sandbox digest only if this attestation names it.

    Signed by dev's copy, for the commit the run was started for, after the
    smoke and before the tag.
    """
    attest = step("Attest the sandbox's build provenance")
    assert attest["uses"] == (
        "actions/attest-build-provenance@4d101475d8b20a2381f78447822ac1eab6504dd8"
    )
    assert attest["with"] == {
        "subject-name": "${{ env.PUBLISH_REPOSITORY }}",
        "subject-digest": "${{ env.IMAGE_DIGEST }}",
    }
    condition = " ".join(str(attest["if"]).split())
    for clause in (
        "matrix.artifact.name == 'sandbox'",
        "github.ref == 'refs/heads/dev'",
        "github.sha == needs.commit.outputs.sha",
    ):
        assert clause in condition, clause
    assert not attest.get("continue-on-error")
    recorded = str(step("Record the digest")["run"])
    assert 'echo "IMAGE_DIGEST=${digest}" >> "${GITHUB_ENV}"' in recorded
    assert position("Start it") < position("Attest the sandbox") < position("Tag the digest")


def test_the_sandbox_s_tag_names_the_digest_its_attestation_names() -> None:
    """The tag Hosts look up must name the attested digest.

    `imagetools create` copies an image index as it is. A build told
    `provenance: false` would push a single manifest, which it wraps in a new
    index under a digest nothing attests.
    """
    for fragment in (
        "Build ${{ matrix.artifact.name }} and push it by digest",
        "Build ${{ matrix.artifact.name }} and push it by digest (retry)",
    ):
        options = step(fragment)["with"]
        assert "provenance" not in options, fragment
        assert "attests" not in options, fragment
    tag = str(step("Tag the digest")["run"])
    assert "imagetools create --tag" in tag and '"${IMAGE_REF}"' in tag
    # An annotation would make it write a new index, as a manifest would.
    assert "--annotation" not in tag


def test_cleanup_is_scoped_to_this_cell_and_always_runs() -> None:
    cleanup = step("Drop this run's")
    assert cleanup["if"] == "always()"
    run = str(cleanup["run"])
    assert 'label=io.hybridinference.smoke.run=${SUFFIX}"' in run
    assert run.index("docker rm") < run.index("docker image rm")
    assert "docker image rm -f" not in run
    assert 'docker image rm "${IMAGE_REF}"' in run
    naming = str(step("Name this cell")["run"])
    assert (
        "GITHUB_RUN_ID" in naming
        and "GITHUB_RUN_ATTEMPT" in naming
        and "matrix.artifact.name" in naming
    )


_RECORDING_DOCKER = r"""#!/bin/sh
printf '%s\n' "$*" >> "$DOCKER_CALLS"
if [ "$1" = ps ]; then printf '%s\n' $EXISTING_CONTAINERS; fi
exit 0
"""


def run_builder_step(tmp_path: Path, existing: list[str]) -> tuple[dict[str, str], list[str]]:
    """Execute the cell's builder step against a recording `docker`.

    Returns what the step exported and every docker invocation it made.
    """
    script = str(step("Make this job's own builder")["run"]).replace(
        "${{ matrix.artifact.name }}", "sandbox"
    )
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(_RECORDING_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    calls = tmp_path / "docker-calls"
    github_env = tmp_path / "github-env"
    env = {
        **os.environ,
        "BASH_ENV": "/dev/null",
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "DOCKER_CALLS": str(calls),
        "EXISTING_CONTAINERS": " ".join(existing),
        "GITHUB_REPOSITORY": "HarvardMadSys/cloud-agent",
        "GITHUB_RUN_ID": "123",
        "GITHUB_RUN_ATTEMPT": "2",
        "GITHUB_ENV": str(github_env),
        "RUNNER_TEMP": str(tmp_path / "job-temp"),
        "RUNNER_WORKSPACE": str(tmp_path / "persistent-runner" / "work"),
        "RUNNER_NAME": "image-verify-x64-1",
    }
    subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script],
        cwd=tmp_path,
        env=env,
        check=True,
    )
    outputs = dict(line.split("=", 1) for line in github_env.read_text().splitlines())
    return outputs, calls.read_text().splitlines()


def test_each_cell_builds_through_a_fresh_builder_no_other_job_used(tmp_path: Path) -> None:
    """A release must not consume layer or cache-mount state another job left.

    The only layers it reuses are the signed cache's, from the registry.
    """
    outputs, calls = run_builder_step(tmp_path, existing=[])
    builder = "publish-harvardmadsys-cloud-agent-image-verify-x64-1-123-2-sandbox"
    assert outputs["BUILDER"] == builder
    assert outputs["BUILDX_CONFIG"] == str(tmp_path / "job-temp" / "buildx")
    assert not (tmp_path / "persistent-runner").exists(), "touched the runner's _work state"
    assert f"buildx create --name {builder} --driver docker-container --use" in calls
    assert f"buildx inspect {builder} --bootstrap" in calls
    assert not any("ci-" in call or call.startswith("buildx use") for call in calls), calls


def test_a_cell_sweeps_only_its_own_runners_orphaned_publish_builders(tmp_path: Path) -> None:
    prefix = "buildx_buildkit_publish-harvardmadsys-cloud-agent-image-verify-x64-1-"
    orphan = f"{prefix}99-1-web-root0"
    kept = [
        "buildx_buildkit_ci-image-verify-x64-10",
        "buildx_buildkit_publish-harvardmadsys-cloud-agent-image-verify-x64-2-7-1-tunnel0",
        f"{prefix}b-7-1-tunnel0",
    ]
    _, calls = run_builder_step(tmp_path, existing=[orphan, *kept])
    removed = {call.split()[-1] for call in calls if call.startswith(("rm ", "volume rm "))}
    assert removed == {orphan, f"{orphan}_state"}


def test_the_cells_builder_is_removed_whatever_happened() -> None:
    """Its state volume goes with it, so the next job cannot read what it built."""
    cleanup = step("Drop this job's builder")
    assert cleanup["if"] == "always()"
    assert 'docker buildx rm "${BUILDER}"' in str(cleanup["run"])
    assert "--keep-state" not in str(cleanup["run"])
    assert steps("artifacts")[-1] == cleanup
    assert position("Make this job's own builder") < position(
        "Build ${{ matrix.artifact.name }} and push it by digest"
    )


def run_cache_step(tmp_path: Path, fragment: str, **env: str) -> dict[str, str]:
    """Execute one of the sandbox cell's cache steps, and return what it exported or put out."""
    script = str(step(fragment)["run"]).replace("${{ matrix.artifact.name }}", "sandbox")
    written = tmp_path / "written"
    written.write_text("")
    subprocess.run(
        ["bash", "--noprofile", "--norc", "-c", script],
        env={
            **os.environ,
            "BASH_ENV": "/dev/null",
            "GITHUB_ENV": str(written),
            "GITHUB_OUTPUT": str(written),
            "GITHUB_REPOSITORY": "HarvardMadSys/cloud-agent",
            "GITHUB_SERVER_URL": "https://github.com",
            "PUBLISH_REPOSITORY": "ghcr.io/harvardmadsys/cloud-agent-sandbox",
            "RUNNER_TEMP": str(tmp_path),
            **env,
        },
        check=True,
    )
    return dict(line.split("=", 1) for line in written.read_text().splitlines())


def test_both_builds_take_the_signed_cache_and_store_a_new_one() -> None:
    """Every stage's layers, and a failed export never fails the release."""
    for fragment in (
        "Build ${{ matrix.artifact.name }} and push it by digest",
        "Build ${{ matrix.artifact.name }} and push it by digest (retry)",
    ):
        build = step(fragment)["with"]
        assert build["cache-from"] == "${{ steps.cache.outputs.from }}", fragment
        assert build["cache-to"] == (
            "type=registry,ref=${{ env.RELEASE_CACHE }},mode=max,ignore-error=true"
        ), fragment
    assert step("Take the release cache")["id"] == "cache"
    assert (
        position("Name the release cache")
        < position("Take the release cache")
        < position("Build ${{ matrix.artifact.name }} and push it by digest")
    )


def test_the_release_cache_sits_in_the_cells_package_and_turns_over_weekly(
    tmp_path: Path,
) -> None:
    """A week's name, so no reused layer holds packages older than a week.

    ISO year with ISO week: `%Y-w%V` would reuse January's cache in late
    December. A cache is signed as this cell's and this week's.
    """
    assert "date -u +%G-w%V" in str(step("Name the release cache")["run"])
    named = run_cache_step(tmp_path, "Name the release cache")
    cache = re.fullmatch(
        r"ghcr\.io/harvardmadsys/cloud-agent-sandbox:(buildcache-sandbox-\d{4}-w\d{2})",
        named.pop("RELEASE_CACHE"),
    )
    assert cache
    assert named == {"CACHE_STATEMENT": f"https://github.com/HarvardMadSys/cloud-agent/{cache[1]}"}


@pytest.mark.parametrize(
    ("stored", "signed"),
    [
        pytest.param(True, True, id="signed"),
        pytest.param(True, False, id="not-signed"),
        pytest.param(False, False, id="none-this-week"),
    ],
)
def test_a_build_takes_only_a_cache_that_dev_s_workflow_signed(
    stored: bool, signed: bool, tmp_path: Path
) -> None:
    """By the digest of the manifest that was checked. Without one it builds cold."""
    named = run_cache_step(tmp_path, "Name the release cache")
    manifest = tmp_path / "manifest"
    if stored:
        manifest.write_bytes(b'{"schemaVersion":2,"layers":[]}')
    call = tmp_path / "gh-call"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in {
        "docker": f"""[ "$*" = 'buildx imagetools inspect --raw {named["RELEASE_CACHE"]}' ] \\
            && cat {manifest}""",
        "gh": f"""printf '%s\\n' "$@" > {call}; exit {0 if signed else 1}""",
    }.items():
        (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_dir / name).chmod(0o755)

    taken = run_cache_step(
        tmp_path,
        "Take the release cache",
        PATH=f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        **named,
    )

    digest = hashlib.sha256(manifest.read_bytes()).hexdigest() if stored else ""
    assert taken == (
        {"from": f"type=registry,ref=ghcr.io/harvardmadsys/cloud-agent-sandbox@sha256:{digest}"}
        if signed
        else {}
    )
    if not stored:
        assert not call.exists()
        return
    command, action, checked, *policy = call.read_text().splitlines()
    assert (command, action) == ("attestation", "verify")
    assert Path(checked).read_bytes() == manifest.read_bytes()
    assert dict(zip(policy[::2], policy[1::2], strict=True)) == {
        "--repo": "HarvardMadSys/cloud-agent",
        "--signer-workflow": "HarvardMadSys/cloud-agent/.github/workflows/publish.yml",
        "--source-ref": "refs/heads/dev",
        "--predicate-type": named["CACHE_STATEMENT"],
    }


_CACHE_DIGEST = f"sha256:{'c' * 64}"


@pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq")
@pytest.mark.parametrize(
    ("described", "digest"),
    [
        pytest.param(json.dumps({"digest": _CACHE_DIGEST}), _CACHE_DIGEST, id="as-buildx-does"),
        pytest.param({"digest": _CACHE_DIGEST}, _CACHE_DIGEST, id="as-an-object"),
        pytest.param(None, None, id="export-failed"),
    ],
)
def test_the_cache_to_sign_is_the_one_the_build_says_it_stored(
    described: Any, digest: str | None, tmp_path: Path
) -> None:
    """Two releases can overlap, so the tag may name the other one's."""
    metadata = {"containerimage.digest": f"sha256:{'1' * 64}"}
    if described is not None:
        metadata["cache.manifest"] = described
    read = run_cache_step(tmp_path, "Read the digest of the cache", METADATA=json.dumps(metadata))
    assert read == ({"digest": digest} if digest else {})


def test_a_cache_is_signed_on_dev_with_a_statement_of_its_own() -> None:
    """The one the next release asks for, and never the one a Host does."""
    read = step("Read the digest of the cache")
    assert read["id"] == "stored"
    assert read["if"] == "github.ref == 'refs/heads/dev'"
    assert read["env"]["METADATA"] == (
        "${{ steps.push.outputs.metadata || steps.push_retry.outputs.metadata }}"
    )
    sign = step("Sign the cache")
    assert sign["if"] == "steps.stored.outputs.digest != ''"
    assert sign["uses"] == step("Attest the sandbox's build provenance")["uses"]
    assert sign["with"] == {
        "subject-name": "${{ env.PUBLISH_REPOSITORY }}",
        "subject-digest": "${{ steps.stored.outputs.digest }}",
        "predicate-type": "${{ env.CACHE_STATEMENT }}",
        "predicate": '{"tag": "${{ env.RELEASE_CACHE }}"}',
    }
    # The two steps that ask GitHub: a slow answer must not use up the job's hour.
    for asking in (step("Take the release cache"), sign):
        assert asking["timeout-minutes"] == 3


def test_no_other_workflow_touches_the_release_cache() -> None:
    """CI and the pull-request caches neither read nor write what releases reuse."""
    for path in PUBLISH.parent.glob("*.yml"):
        if path == PUBLISH:
            continue
        text = path.read_text()
        assert "buildcache-" not in text, path.name
        assert "RELEASE_CACHE" not in text, path.name
        assert "type=registry" not in text, path.name


def test_every_uv_installed_here_is_ci_s_pinned_one_and_none_is_restored() -> None:
    """Not whichever release setup-uv would fetch today, and nothing cached.

    CI's jobs on the shared machines can write the Actions cache.
    """
    installs = [
        (name, candidate)
        for name, body in workflow()["jobs"].items()
        for candidate in body["steps"]
        if str(candidate.get("uses", "")).startswith("astral-sh/setup-uv@")
    ]
    assert sorted(name for name, _ in installs) == ["acceptance", "artifacts", "publish"]
    for name, install in installs:
        assert install["with"]["version"] == "${{ env.UV_VERSION }}", name
        assert install["with"]["enable-cache"] is False, name
    assert workflow()["env"]["UV_VERSION"] == yaml.safe_load(CI.read_text())["env"]["UV_VERSION"]
    document = str(workflow())
    assert "actions/cache" not in document
    assert "type=gha" not in document


# ------------------------------------------------------------------- publish


def test_write_permissions_sit_only_where_writing_happens() -> None:
    assert workflow()["permissions"] == {"contents": "read"}
    assert job("commit")["permissions"] == {"contents": "read", "actions": "read"}
    # `id-token` and `attestations` are for signing the caches and the sandbox's provenance.
    assert job("artifacts")["permissions"] == {
        "contents": "read",
        "packages": "write",
        "id-token": "write",
        "attestations": "write",
    }
    assert job("ci")["permissions"] == {"actions": "read"}
    assert job("publish")["permissions"] == {"contents": "write"}


def test_the_publish_job_has_no_escape_hatch() -> None:
    assert "always()" not in str(job("publish").get("if", ""))
    for candidate in steps("publish"):
        assert not candidate.get("continue-on-error"), candidate.get("name")
        assert "always()" not in str(candidate.get("if", "")), candidate.get("name")
    collect = step("Collect the documents", "publish")["with"]
    assert collect == {"name": "release-documents", "path": "release"}


def test_the_manifest_names_the_run_and_the_recipe_asset() -> None:
    """Generated in the acceptance job, because that is the job that deploys it."""
    package = str(step("Package the recipe", "acceptance")["run"])
    assert "build_recipe.py --output release/recipe.tar.gz" in package
    assert "RECIPE_SHA256=$(sha256sum release/recipe.tar.gz" in package

    assemble = str(step("Assemble the manifest", "acceptance")["run"])
    assert "publish_inputs assemble" in assemble and "--cells cells" in assemble

    manifest = str(step("Write the manifest", "acceptance")["run"])
    assert "deploy/release/release_manifest.py" in manifest
    assert (
        '--recipe-url "${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/releases/download/${TAG}/recipe.tar.gz"'
        in manifest
    )
    assert '--recipe-sha256 "${RECIPE_SHA256}"' in manifest
    assert (
        '--publisher-run-url "${GITHUB_SERVER_URL}/${GITHUB_REPOSITORY}/actions/runs/${GITHUB_RUN_ID}"'
        in manifest
    )
    assert (
        position("Package the recipe", "acceptance")
        < position("Assemble the manifest", "acceptance")
        < position("Write the manifest", "acceptance")
        < position("Deploy it", "acceptance")
        < position("Hand the documents", "acceptance")
    )
    summary = str(step("Record what a distribution will pin", "publish")["run"])
    assert "MANIFEST_SHA256=$(sha256sum release/release.json" in summary
    assert (
        position("Record what a distribution will pin", "publish")
        < position("Write the release notes", "publish")
        < position("Publish the release", "publish")
    )


# ------------------------------------------------------------------ acceptance


def test_the_documents_are_generated_once_and_carried_forward() -> None:
    """Two copies of a manifest is one sha256 over bytes nobody deployed."""
    hand = step("Hand the documents", "acceptance")["with"]
    assert hand["name"] == "release-documents"
    assert "release/recipe.tar.gz" in hand["path"] and "release/release.json" in hand["path"]
    assert hand["if-no-files-found"] == "error"

    published = [str(s.get("run", "")) for s in steps("publish")]
    assert not any("release_manifest.py" in run for run in published), (
        "publish must attach the documents the acceptance deployed, not write new ones"
    )
    assert not any("build_recipe.py" in run for run in published)


def test_the_acceptance_may_pull_the_release_but_never_write_one() -> None:
    assert job("acceptance")["permissions"] == {"contents": "read", "packages": "read"}
    registries = [
        s["with"].get("registry", "docker.io")
        for s in steps("acceptance")
        if str(s.get("uses", "")).startswith("docker/login-action")
    ]
    assert sorted(registries) == ["docker.io", "ghcr.io"], (
        "the stack pulls Postgres and nginx from Docker Hub and the release's own images from GHCR"
    )
    assert job("acceptance")["runs-on"] == ["ubuntu-24.04-arm"], (
        "the acceptance starts the control and web images, which are built for arm64, and "
        "writes the documents `publish` attaches, so it runs on a hosted VM"
    )


def test_the_acceptance_cleans_up_whatever_happened() -> None:
    cleanup = step("Drop this acceptance's stack", "acceptance")
    assert cleanup["if"] == "always()"
    run = str(cleanup["run"])
    assert "docker rm -f" in run and "docker volume rm" in run
    assert "${PROJECT}-refusal" in run, "the negative case gets a project of its own, and a cleanup"
    naming = str(step("Name this acceptance", "acceptance")["run"])
    assert "GITHUB_RUN_ID" in naming and "GITHUB_RUN_ATTEMPT" in naming
    assert 'echo "DOCKER_CONFIG=${RUNNER_TEMP}/docker-config" >> "${GITHUB_ENV}"' in naming


def test_a_release_becomes_visible_only_with_both_assets_on_it() -> None:
    script = str(step("Publish the release", "publish")["with"]["script"])
    assert "const assets = ['recipe.tar.gz', 'release.json'];" in script
    assert (
        script.index("draft: true")
        < script.index("uploadReleaseAsset")
        < script.index("draft: false")
    )
    assert "target_commitish: sha" in script
    assert "tag_name: tag" in script
    assert "make_latest: 'false'" in script
    assert "uploaded.data.state !== 'uploaded'" in script
    assert "deleteRelease" in script, (
        "a draft that could not be completed is deleted, not left half-made"
    )
    summary = str(step("What a distribution pins", "publish")["run"])
    assert "${MANIFEST_SHA256}" in summary and "GITHUB_STEP_SUMMARY" in summary


def test_each_cell_logs_in_to_a_config_of_its_own() -> None:
    """Runners on one host share $HOME, and login-action's post step logs out of it."""
    naming = str(step("Name this cell")["run"])
    assert 'echo "DOCKER_CONFIG=${RUNNER_TEMP}/docker-config" >> "${GITHUB_ENV}"' in naming
    assert (
        position("Name this cell") < position("Log in to Docker Hub") < position("Log in to GHCR")
    )
