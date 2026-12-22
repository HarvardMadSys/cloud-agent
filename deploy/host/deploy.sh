#!/usr/bin/env bash
#
# Deploy the runner host: runner, sandbox manager and tunnels. The guards and
# the recovery are here; the bring-up and its checks are `sandbox_host.sh`'s.
#
# Usage:  deploy.sh [--phase prepare|activate] <sha>
#
# With no `--phase` it runs both. A release prepares the control plane's
# database between them:
#
#   prepare   the stray-stack guard, then what the rollout does while the old
#             generation still serves: pull or build, the Kata smoke test, the
#             candidate kernel and observer check.
#   activate  drain, replace, prove, record, and the fallback to the recorded
#             generation if that fails.
#
#   DEPLOY_ROOT   required: where the deployed checkout lives. No default,
#                 because the path differs per machine.
#   SOURCE_REPO   a local clone holding <sha> (default: $GITHUB_WORKSPACE)
#   COMPOSE_PROJECT  this stack's compose project (default: from the deploy root's .env)
#   AGENT_DEPLOY_MODE=artifacts uses AGENT_RELEASE_MANIFEST and the packaged
#   recipe; DEPLOY_ROOT remains the persistent deployment/configuration root.
set -euo pipefail

AGENT_DEPLOY_MODE="${AGENT_DEPLOY_MODE:-source}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SANDBOX_HOST_SCRIPT="deploy/host/sandbox_host.sh"
PHASE=all
while [ "$#" -gt 0 ]; do
  case "$1" in
    --phase)
      [ "$#" -ge 2 ] || { printf '[deploy-host] ERROR: --phase needs a value\n' >&2; exit 1; }
      PHASE="$2"; shift 2 ;;
    --phase=*) PHASE="${1#--phase=}"; shift ;;
    *) break ;;
  esac
done
case "${PHASE}" in
  all|prepare|activate) ;;
  *) printf '[deploy-host] ERROR: unknown phase %s; expected prepare or activate\n' "${PHASE}" >&2; exit 1 ;;
esac
runs_phase() { [ "${PHASE}" = all ] || [ "${PHASE}" = "$1" ]; }

SHA="${1:-${DEPLOY_SHA:-}}"
SOURCE_REPO="${SOURCE_REPO:-${GITHUB_WORKSPACE:-}}"
DEPLOY_ROOT="${DEPLOY_ROOT:-}"
DEPLOY_PROTOCOL="shared-live-exact-sha-v4"

log() { printf '[deploy-host] %s\n' "$*"; }
die() { printf '[deploy-host] ERROR: %s\n' "$*" >&2; exit 1; }

case "$AGENT_DEPLOY_MODE" in
  source) [ -n "${SHA}" ] || die "no commit given: deploy.sh <sha>" ;;
  artifacts) ;;
  *) die "AGENT_DEPLOY_MODE must be source or artifacts" ;;
esac
export AGENT_DEPLOY_MODE
[ -n "${DEPLOY_ROOT}" ] || die "DEPLOY_ROOT is not set"

cd "${DEPLOY_ROOT}" 2>/dev/null || die "${DEPLOY_ROOT} does not exist"

# The last generation that passed every host check, read before this script
# overwrites it. `PREVIOUS` is only where the checkout stood, which after a
# failed deploy is the commit that failed.
RECORDED="$(cat .deployed-sha 2>/dev/null || true)"

if [[ "$AGENT_DEPLOY_MODE" == "artifacts" ]]; then
  [ -f .env ] || die ".env is missing from ${DEPLOY_ROOT}"
  source "$SCRIPT_DIR/../release/artifact_env.sh"
  prepare_artifact_deployment host
  SANDBOX_HOST_SCRIPT="$SCRIPT_DIR/sandbox_host.sh"
  APP_DIR="$PWD"
  export APP_DIR
  PREVIOUS="$(cat .deployed-sha 2>/dev/null || echo unknown)"
  log "previous: ${PREVIOUS}"
  log "target:   ${SHA}"
else
  git rev-parse --git-dir >/dev/null 2>&1 \
    || die "${DEPLOY_ROOT} is not the git checkout required by AGENT_DEPLOY_MODE=source"

  # `git reset --hard` would silently destroy a fix made only on this host.
  DIRTY="$(git status --porcelain --untracked-files=no)"
  if [ -n "${DIRTY}" ]; then
    printf '[deploy-host] local modifications in %s:\n%s\n' "${DEPLOY_ROOT}" "${DIRTY}" >&2
    if [ "${ALLOW_DIRTY:-0}" != "1" ]; then
      die "refusing to overwrite them. Get them into git, or re-run with ALLOW_DIRTY=1 to discard."
    fi
    log "ALLOW_DIRTY=1 — discarding the above"
  fi

  [ -f .env ] || die ".env is missing from ${DEPLOY_ROOT} — it holds this host's credentials and is deliberately not in git"

  # From the runner's own checkout on this machine, so the host needs no deploy
  # key.
  [ -n "${SOURCE_REPO}" ] \
    || die "no SOURCE_REPO and no GITHUB_WORKSPACE — point SOURCE_REPO at a local clone holding ${SHA}"
  SOURCE_HEAD="$(git -C "${SOURCE_REPO}" rev-parse HEAD)"
  [ "${SOURCE_HEAD}" = "${SHA}" ] \
    || die "SOURCE_REPO is at ${SOURCE_HEAD}, not the requested ${SHA} — refusing to deploy something other than what was asked for"
  TARGET_DEPLOY_PROTOCOL="$(git -C "${SOURCE_REPO}" show "${SHA}:deploy/DEPLOY_PROTOCOL" 2>/dev/null || true)"
  [ "${TARGET_DEPLOY_PROTOCOL}" = "${DEPLOY_PROTOCOL}" ] \
    || die "target ${SHA} does not implement ${DEPLOY_PROTOCOL}; it is pre-fence or protocol-incompatible, so online deployment was refused before changing the host"

  PREVIOUS="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
  log "previous: ${PREVIOUS}"
  log "target:   ${SHA}"

  git fetch --quiet "${SOURCE_REPO}" HEAD
  git reset --hard --quiet FETCH_HEAD
  NOW="$(git rev-parse HEAD)"
  [ "${NOW}" = "${SHA}" ] || die "checkout landed on ${NOW}, expected ${SHA}"
  log "checkout now at ${NOW}"
fi

# Heartbeats carry this once sandbox_host.sh has proved the host; the control
# plane's compatibility fence waits for it.
AGENT_DEPLOYMENT_SHA="${SHA}"
export AGENT_DEPLOYMENT_SHA

# From the environment or .env, as sandbox_host.sh reads it, so the guard below
# and the bring-up agree on which containers are ours.
from_env() {
  local value
  if [[ "$AGENT_DEPLOY_MODE" == "artifacts" ]]; then
    if [[ "${!1+x}" == "x" ]]; then
      printf '%s' "${!1}"
    else
      artifact_env_value "$1"
    fi
    return 0
  fi
  value="$(grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- || true)"
  # One quoted pair is syntax, or the guard would inspect a different stack from
  # the one sandbox_host.sh owns.
  value="${value%\"}"; value="${value#\"}"
  value="${value%\'}"; value="${value#\'}"
  printf '%s' "$value"
}
COMPOSE_PROJECT="${COMPOSE_PROJECT:-$(from_env COMPOSE_PROJECT)}"
[ -n "${COMPOSE_PROJECT}" ] \
  || die "COMPOSE_PROJECT is not set — put it in ${DEPLOY_ROOT}/.env (e.g. freeinference-cloud-agent-sandbox-staging) or pass it in the environment"
export COMPOSE_PROJECT

# Refuse a second stack of this deployment under another project name. The
# control plane stores one `sandbox_manager_url` per host, so a job claimed in
# one stack would have its files served from the other and look empty.
# Staging and production may share a machine: name the other project in
# `SIBLING_COMPOSE_PROJECTS` (comma-separated).
EXPECTED_PROJECT="${COMPOSE_PROJECT}"
SIBLING_COMPOSE_PROJECTS="${SIBLING_COMPOSE_PROJECTS:-$(from_env SIBLING_COMPOSE_PROJECTS)}"
KNOWN="${EXPECTED_PROJECT},${SIBLING_COMPOSE_PROJECTS}"
STRAY="$(docker ps --format '{{.Label "com.docker.compose.project"}} {{.Names}}' 2>/dev/null \
  | awk -v known="${KNOWN}" '
      BEGIN { n = split(known, k, ","); for (i = 1; i <= n; i++) if (k[i] != "") ok[k[i]] = 1 }
      !($1 in ok) && $2 ~ /-(runner|sandbox-manager|mcp-tunnel|control-plane-tunnel)-[0-9]+$/ {
        print "  " $2 "  (project: " $1 ")"
      }')"
if [ -n "${STRAY}" ]; then
  printf '[deploy-host] containers from another compose project are running this same stack:\n%s\n' "${STRAY}" >&2
  if [[ "$AGENT_DEPLOY_MODE" == "artifacts" ]]; then
    die "refusing to add a second stack; name legitimate siblings in SIBLING_COMPOSE_PROJECTS or stop the stray stack"
  fi
  if [ "${ALLOW_STRAY_STACK:-0}" != "1" ]; then
    die "refusing to add a second stack beside them. If that is the other environment, add its project to SIBLING_COMPOSE_PROJECTS. Otherwise stop it first:
  docker compose -p <that project> -f deploy/host/docker-compose.sandbox.yml --env-file .env down
Or set ALLOW_STRAY_STACK=1 if you genuinely want both."
  fi
  log "ALLOW_STRAY_STACK=1 — starting anyway"
fi

# `sandbox_host.sh up` is not transactional: it invalidates this host's
# shared-live marker and drains the runners before it checks the replacement. A
# failed check then leaves a host that advertises nothing and claims nothing
# (29.6 hours on staging, issue #259). So a failed rollout redeploys the commit
# `.deployed-sha` records, and still exits non-zero.

#: An empty or `pending:` marker advertises nothing, the only state worth
#: interrupting a failed deploy to repair: a rollout that died earlier left the
#: previous generation running.
advertises_a_generation() {
  local current
  current="$(cat .shared-live-ready 2>/dev/null || true)"
  [[ -n "${current}" && "${current}" != pending:* ]]
}

#: Uses the recorded generation's own script, compose file and build recipe.
#: Fails without touching the tree when this host cannot produce that
#: generation.
restore_recorded_generation() {
  local recorded="$1" target_protocol
  if [[ "${AGENT_DEPLOY_MODE}" != "source" ]]; then
    log "cannot restore ${recorded} in ${AGENT_DEPLOY_MODE} mode: this script is handed one release manifest and has no older one to hand itself"
    return 1
  fi
  # bash reads a script by byte offset, so the reset must not rewrite this file
  # while it runs.
  if [[ "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/" == "${DEPLOY_ROOT}/"* ]]; then
    log "refusing to restore from inside ${DEPLOY_ROOT}: a restore resets that tree while this file is still being read. Dispatch the workflow with sha=${recorded} instead."
    return 1
  fi
  # The clone may still hold a commit this tree has collected.
  git fetch --quiet "${SOURCE_REPO}" "${recorded}" 2>/dev/null || true
  if ! git cat-file -e "${recorded}^{commit}" 2>/dev/null; then
    log "recorded generation ${recorded} is neither in ${DEPLOY_ROOT} nor fetchable from ${SOURCE_REPO}"
    return 1
  fi
  # The fence the target passed above.
  target_protocol="$(git show "${recorded}:deploy/DEPLOY_PROTOCOL" 2>/dev/null || true)"
  if [[ "${target_protocol}" != "${DEPLOY_PROTOCOL}" ]]; then
    log "recorded generation ${recorded} implements '${target_protocol:-no protocol}', not ${DEPLOY_PROTOCOL}; refusing to cross a protocol boundary"
    return 1
  fi
  log "restoring the recorded generation ${recorded}"
  git reset --hard --quiet "${recorded}" || return 1
  AGENT_DEPLOYMENT_SHA="${recorded}"
  export AGENT_DEPLOYMENT_SHA
  DEFER_SHARED_READY_MARKER=1 bash "$SANDBOX_HOST_SCRIPT" up || return 1
  printf '%s\n' "${recorded}" > .deployed-sha || return 1
  bash "$SANDBOX_HOST_SCRIPT" mark-ready "${recorded}"
}

# Includes the refusal to start runners on a host that cannot isolate them.
if ! runs_phase activate; then
  log "handing over to sandbox_host.sh prepare"
  DEFER_SHARED_READY_MARKER=1 bash "$SANDBOX_HOST_SCRIPT" prepare
  log "phase ${PHASE} complete; this host still serves ${RECORDED:-nothing} and nothing was drained"
  exit 0
fi

# `activate` when a deployer already ran `prepare`.
ROLLOUT_PHASE=up
runs_phase prepare || ROLLOUT_PHASE=activate
log "handing over to sandbox_host.sh ${ROLLOUT_PHASE}"
ROLLOUT_STATUS=0
DEFER_SHARED_READY_MARKER=1 bash "$SANDBOX_HOST_SCRIPT" "$ROLLOUT_PHASE" || ROLLOUT_STATUS=$?

if [ "${ROLLOUT_STATUS}" -ne 0 ]; then
  if advertises_a_generation; then
    die "the rollout of ${SHA} failed, but this host is still advertising the generation it was serving: nothing was interrupted and the queue is still being served"
  fi
  log "the rollout of ${SHA} failed after invalidating this host's marker: it advertises no deployment and will claim no work"
  if [ -z "${RECORDED}" ]; then
    die "the rollout of ${SHA} failed and .deployed-sha records no generation to fall back to. This host advertises no deployment and will claim no work until a rollout completes; roll back with a compatible commit."
  fi
  # The recorded generation may equal the target: rolling it out again is the
  # cheapest recovery.
  if restore_recorded_generation "${RECORDED}"; then
    die "the rollout of ${SHA} failed and this host is serving ${RECORDED} again. The failure is still reported: this attempt did not pass its checks."
  fi
  die "the rollout of ${SHA} failed AND falling back to ${RECORDED} failed. This host advertises no deployment and will claim no work until a rollout completes."
fi

printf '%s\n' "${SHA}" > .deployed-sha
bash "$SANDBOX_HOST_SCRIPT" mark-ready "${SHA}"
log "deployed ${SHA} (was ${PREVIOUS})"
