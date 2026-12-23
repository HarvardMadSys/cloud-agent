#!/usr/bin/env bash
#
# The job-started hook of the shared self-hosted CI fleet (`chameleon`
# runners): it refuses every job that would run code from another repository's
# pull request. A job is root on these machines, which other repositories' jobs
# share, and a fork's pull request can add a workflow that asks for them. Until the
# organization's runner groups keep forks out (issue #464 of
# HarvardMadSys/cloud-agent), this is the one boundary a fork cannot edit.
#
# deploy/ci-runner/provision.sh installs it, root-owned, and names it in every
# runner's .env as ACTIONS_RUNNER_HOOK_JOB_STARTED. The runner runs it with
# `bash -e`, as the runner account and outside any job container, before the
# job's first step.
#
# It refuses a job when:
#   * the event is pull_request, pull_request_target, pull_request_review or
#     pull_request_review_comment, and the pull request's head repository is
#     not the repository running the job: a fork, or a fork since deleted;
#   * the event is workflow_run, and the run that triggered it has such a head
#     repository;
#   * the payload of either cannot be read, or the runner names no event.
# Everything else runs, events that use the default branch's workflow files
# included: such a workflow must not check out a pull request's code here.
#
# Failing the hook fails the job, but later steps with `if: always()` or
# `if: failure()` still run, and so do `pre:` steps. So a refusal also kills the
# job's worker process (Runner.Worker, this hook's parent).

set -euo pipefail

# Prints `allow`, or `refuse: <why>`. Python's isolated mode ignores PYTHON*
# variables, the user's site directory and the working directory.
judge() {
  python3 -I - "$GITHUB_EVENT_NAME" "${GITHUB_REPOSITORY:-}" "${GITHUB_EVENT_PATH:-}" <<'PY'
import json
import re
import sys

event, repository, path = sys.argv[1:4]


def shown(name):
    """A repository name, reduced to the characters GitHub allows in one."""
    if not isinstance(name, str):
        return "(no name)"
    return re.sub(r"[^A-Za-z0-9._/-]", "?", name)[:200]


def foreign(subject, head, base):
    """Why `head` is not the repository running the job, or None if it is."""
    if not isinstance(head, dict):
        return f"the head repository of {subject} no longer exists"
    name = head.get("full_name")
    if not isinstance(name, str) or name.lower() != repository.lower():
        return f"{subject} comes from {shown(name)}, not {shown(repository)}"
    if not isinstance(base, dict) or head.get("id") is None or head.get("id") != base.get("id"):
        return f"the head repository of {subject} is not its base repository"
    if head.get("fork") is True and base.get("fork") is not True:
        return f"the head repository of {subject} is a fork"
    return None


def verdict():
    if not repository:
        return "the runner names no repository for this job"
    try:
        with open(path, encoding="utf-8") as payload_file:
            payload = json.load(payload_file)
    except (OSError, ValueError) as error:
        return f"cannot read the event payload ({type(error).__name__})"
    if not isinstance(payload, dict):
        return "the event payload is not a JSON object"
    if event == "workflow_run":
        run = payload.get("workflow_run")
        if not isinstance(run, dict):
            return "the event payload names no workflow run"
        subject = "the run that triggered this workflow"
        return foreign(subject, run.get("head_repository"), run.get("repository"))
    request = payload.get("pull_request")
    if not isinstance(request, dict):
        return "the event payload names no pull request"
    head, base = request.get("head"), request.get("base")
    return foreign(
        "the pull request",
        head.get("repo") if isinstance(head, dict) else None,
        base.get("repo") if isinstance(base, dict) else None,
    )


reason = verdict()
print("allow" if reason is None else f"refuse: {reason}")
PY
}

# Kills the hook's parent only when that is a job's worker, not a person trying
# it by hand.
stop_job() {
  local worker="$PPID" name=""
  read -r name 2>/dev/null <"/proc/${worker}/comm" || true
  if [[ "$name" != Runner.Worker ]]; then
    printf '::warning::%s\n' "The job-started hook found no Runner.Worker parent to stop, so a step that runs after a failure may still run."
    return 0
  fi
  # The worker sends the error to GitHub every half second or so.
  sleep 3
  kill -KILL "$worker" 2>/dev/null || true
}

# judge() reduces repository names, all it takes from the payload, to the
# characters GitHub allows, so the reason cannot carry a workflow command.
refuse() {
  printf '::error title=Job refused by this self-hosted runner::%s\n' \
    "${1^}. This runner takes no job for a pull request from another repository; run those on GitHub-hosted runners."
  stop_job
  exit 1
}

case "${GITHUB_EVENT_NAME:-}" in
  "") refuse "the runner names no event for this job" ;;
  pull_request* | workflow_run) ;;
  *) exit 0 ;;
esac

# Only an `allow` from a judge that ran to its end lets the job run.
verdict="$(judge)" || verdict=""
case "$verdict" in
  allow) exit 0 ;;
  "refuse: "*) refuse "${verdict#refuse: }" ;;
  *) refuse "this runner could not judge the event payload" ;;
esac
