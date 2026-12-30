#!/usr/bin/env bash
#
# Deploy the control plane, web app and MCP relay to this machine. Running it
# twice with the same SHA is a no-op that still proves the stack is healthy.
#
# Usage:  deploy.sh [--phase prepare|prepare-database|activate|abandon] <sha>
#
# With no `--phase` it runs the first three in order. They are separate because
# a release interleaves them with the runner host's: both sides prepare, this
# side prepares the database, the host publishes its generation, and only then
# does this side activate.
#
#   prepare           build or pull the images, and check with the new one that
#                     AGENT_EGRESS_PROTECTED_CIDRS is readable. Replaces nothing.
#   prepare-database  start Postgres, migrate, and on a cold machine start the
#                     API and MCP relay the host's readiness probe needs. The
#                     running API must work with the new schema.
#   activate          the compatibility fence, the stack, the health checks and
#                     the record of what is deployed.
#   abandon           stop what this deployment started and never activated, for
#                     when the other machine failed.
#
#   SOURCE_REPO   a local clone holding <sha> (default: $GITHUB_WORKSPACE)
#   DEPLOY_ROOT   where the deployed checkout lives (default /srv/freeinference-cloud-agent)
#   COMPOSE_PROJECT  compose project name (default cloudagent)
#   ALLOW_DIRTY=1 deploy over local modifications instead of refusing
#   AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE  optional absolute path to an
#                         operator-owned private Compose override, appended last.
#                         Set in the deployment's .env; only artifacts mode also
#                         takes it from the environment
#   AGENT_DEPLOY_DRAINING_HOST  optional exact host that must stay idle and
#                              draining through the compatibility fence
#   AGENT_DEPLOY_MODE=artifacts uses AGENT_RELEASE_MANIFEST and the packaged
#   recipe; DEPLOY_ROOT remains the persistent deployment/configuration root.
set -euo pipefail

AGENT_DEPLOY_MODE="${AGENT_DEPLOY_MODE:-source}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PHASE=all
while [ "$#" -gt 0 ]; do
  case "$1" in
    --phase)
      [ "$#" -ge 2 ] || { printf '[deploy] ERROR: --phase needs a value\n' >&2; exit 1; }
      PHASE="$2"; shift 2 ;;
    --phase=*) PHASE="${1#--phase=}"; shift ;;
    *) break ;;
  esac
done
case "${PHASE}" in
  all|prepare|prepare-database|activate|abandon) ;;
  *) printf '[deploy] ERROR: unknown phase %s; expected prepare, prepare-database, activate, abandon\n' "${PHASE}" >&2; exit 1 ;;
esac
# Each phase is a separate process, so the setup below runs in all of them.
runs_phase() { [ "${PHASE}" = all ] || [ "${PHASE}" = "$1" ]; }

SHA="${1:-${DEPLOY_SHA:-}}"
SOURCE_REPO="${SOURCE_REPO:-${GITHUB_WORKSPACE:-}}"
DEPLOY_ROOT="${DEPLOY_ROOT:-/srv/freeinference-cloud-agent}"
COMPOSE_PROJECT="${COMPOSE_PROJECT:-cloudagent}"
COMPOSE_FILE="deploy/control-plane/docker-compose.yml"
HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-180}"
SHARED_READY_TIMEOUT="${SHARED_READY_TIMEOUT:-900}"
DEPLOY_PROTOCOL="shared-live-exact-sha-v4"
# Read by deployment orchestrators, which refuse a recipe without it:
# AGENT_DEPLOY_DRAIN_FENCE_V2

log() { printf '[deploy] %s\n' "$*"; }
die() { printf '[deploy] ERROR: %s\n' "$*" >&2; exit 1; }

case "$AGENT_DEPLOY_MODE" in
  source) [ -n "${SHA}" ] || die "no commit given: deploy.sh <sha>" ;;
  artifacts) ;;
  *) die "AGENT_DEPLOY_MODE must be source or artifacts" ;;
esac
[[ "${HEALTH_TIMEOUT}" =~ ^[1-9][0-9]*$ ]] \
  || die "HEALTH_TIMEOUT must be a positive integer (got '${HEALTH_TIMEOUT}')"
[[ "${SHARED_READY_TIMEOUT}" =~ ^[1-9][0-9]*$ ]] \
  || die "SHARED_READY_TIMEOUT must be a positive integer (got '${SHARED_READY_TIMEOUT}')"

cd "${DEPLOY_ROOT}" 2>/dev/null || die "${DEPLOY_ROOT} does not exist"

if [[ "$AGENT_DEPLOY_MODE" == "artifacts" ]]; then
  source "$SCRIPT_DIR/../release/artifact_env.sh"
  prepare_artifact_deployment control-plane
  COMPOSE_PROJECT="$(artifact_env_value COMPOSE_PROJECT)"
  COMPOSE_PROJECT="${COMPOSE_PROJECT:-cloudagent}"
  PREVIOUS="$(cat .deployed-sha 2>/dev/null || echo unknown)"
  log "previous: ${PREVIOUS}"
  log "target:   ${SHA}"
else
  git rev-parse --git-dir >/dev/null 2>&1 \
    || die "${DEPLOY_ROOT} is not the git checkout required by AGENT_DEPLOY_MODE=source"

  # `git reset --hard` would silently destroy a fix made only on this host
  # (#29). Untracked files (.env, .deployed-sha) survive it.
  DIRTY="$(git status --porcelain --untracked-files=no)"
  if [ -n "${DIRTY}" ]; then
    printf '[deploy] local modifications in %s:\n%s\n' "${DEPLOY_ROOT}" "${DIRTY}" >&2
    if [ "${ALLOW_DIRTY:-0}" != "1" ]; then
      die "refusing to overwrite them. Get them into git, or re-run with ALLOW_DIRTY=1 to discard."
    fi
    log "ALLOW_DIRTY=1 — discarding the above"
  fi

  PREVIOUS="$(git rev-parse HEAD 2>/dev/null || echo unknown)"
  log "previous: ${PREVIOUS}"
  log "target:   ${SHA}"

  # From the runner's own checkout on this machine, so the host needs no deploy
  # key.
  [ -n "${SOURCE_REPO}" ] \
    || die "no SOURCE_REPO and no GITHUB_WORKSPACE — point SOURCE_REPO at a local clone holding ${SHA}"
  [ -d "${SOURCE_REPO}/.git" ] || [ -f "${SOURCE_REPO}/.git" ] \
    || die "SOURCE_REPO=${SOURCE_REPO} is not a git repository"

  SOURCE_HEAD="$(git -C "${SOURCE_REPO}" rev-parse HEAD)"
  [ "${SOURCE_HEAD}" = "${SHA}" ] \
    || die "SOURCE_REPO is at ${SOURCE_HEAD}, not the requested ${SHA} — refusing to deploy something other than what was asked for"
  TARGET_DEPLOY_PROTOCOL="$(git -C "${SOURCE_REPO}" show "${SHA}:deploy/DEPLOY_PROTOCOL" 2>/dev/null || true)"
  [ "${TARGET_DEPLOY_PROTOCOL}" = "${DEPLOY_PROTOCOL}" ] \
    || die "target ${SHA} does not implement ${DEPLOY_PROTOCOL}; it is pre-fence or protocol-incompatible, so online deployment was refused before changing the deployment"

  log "fetching ${SHA} from ${SOURCE_REPO}"
  git fetch --quiet "${SOURCE_REPO}" HEAD
  git reset --hard --quiet FETCH_HEAD

  NOW="$(git rev-parse HEAD)"
  [ "${NOW}" = "${SHA}" ] || die "checkout landed on ${NOW}, expected ${SHA}"
  log "checkout now at ${NOW}"
fi

# One value from the deployment's untracked .env.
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
  value="${value%\"}"; value="${value#\"}"
  value="${value%\'}"; value="${value#\'}"
  printf '%s' "$value"
}

# The API compares it with the host's generation. Exported for every Compose
# call, the cold-start bootstrap included.
AGENT_DEPLOYMENT_SHA="${SHA}"
export AGENT_DEPLOYMENT_SHA

# Server setup needs the machine's address, not the container's hostname or the
# public proxy.
AGENT_CONTROL_PLANE_SSH_HOST="${AGENT_CONTROL_PLANE_SSH_HOST:-$(from_env AGENT_CONTROL_PLANE_SSH_HOST)}"
AGENT_CONTROL_PLANE_SSH_HOST="${AGENT_CONTROL_PLANE_SSH_HOST:-$(hostname -f 2>/dev/null || hostname)}"
export AGENT_CONTROL_PLANE_SSH_HOST

# Deployment state, not release content: an absolute path, so a new checkout
# cannot retarget it, and only here, so host deployments never inherit
# credentials meant for the API.
AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE="$(from_env AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE)"
if [[ -n "${AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE}" ]]; then
  [[ "${AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE}" = /* ]] \
    || die "AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE must be an absolute path"
  [[ -f "${AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE}" ]] \
    || die "AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE must name a regular file"
  [[ -r "${AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE}" ]] \
    || die "AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE is not readable"
fi

compose() {
  if [[ "$AGENT_DEPLOY_MODE" == "artifacts" ]]; then
    case "$1" in
      build) die "artifact deployments cannot build images" ;;
      up) shift; set -- up --no-build --pull never "$@" ;;
      run) shift; set -- run --pull never "$@" ;;
    esac
  fi
  local command=(docker compose -p "${COMPOSE_PROJECT}")
  [ ! -f .env ] || command+=(--env-file .env)
  command+=(-f "${COMPOSE_FILE}")
  if [[ -n "${AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE}" ]]; then
    command+=(-f "${AGENT_CONTROL_PLANE_COMPOSE_OVERRIDE_FILE}")
  fi
  if [[ "${WATCH_READINESS:-0}" == "1" && -n "${DEPLOY_PEER_JOB:-}" ]]; then
    python3 "$SCRIPT_DIR/../watch_peer.py" --peer "$DEPLOY_PEER_JOB" \
      --container "$READINESS_CONTAINER" -- "${command[@]}" "$@"
  else
    "${command[@]}" "$@"
  fi
}

# CI jobs on this machine share $HOME, where buildx keeps the current builder,
# and setup-buildx-action deletes the builder it made current. A build here
# would die with it, so use a config directory of our own, whose builder is
# always the daemon's.
export BUILDX_CONFIG="${DEPLOY_ROOT}/.buildx"

# The deployment keys belong to the Compose `keys` service
# (apps/backend/cloud_agent/deployment/deployment_keys.py).

# These defaults match the compose file.
CP_PORT="$(from_env AGENT_CONTROL_PLANE_PORT)"; CP_PORT="${CP_PORT:-8000}"
MCP_PORT="$(from_env AGENT_MCP_RELAY_PORT)"; MCP_PORT="${MCP_PORT:-8001}"
MODEL_PORT="$(from_env AGENT_MODEL_RELAY_PORT)"; MODEL_PORT="${MODEL_PORT:-8002}"
GITHUB_PORT="$(from_env AGENT_GITHUB_RELAY_PORT)"; GITHUB_PORT="${GITHUB_PORT:-8443}"
WEB_PORT="$(from_env AGENT_WEB_PORT)";          WEB_PORT="${WEB_PORT:-3002}"
EDGE_PORT="$(from_env AGENT_EDGE_PORT)";        EDGE_PORT="${EDGE_PORT:-3003}"
ACTIVE_SERVICES="$(compose config --services)"

# The address a service is published on, when it is not every one.
probe_host() {
  local bind; bind="$(from_env "$1")"
  case "${bind}" in
    ''|0.0.0.0) printf '127.0.0.1' ;;
    '[::]') printf '[::1]' ;;
    *) printf '%s' "${bind}" ;;
  esac
}

# Any further argument is curl's, in place of its refusal of an error status.
wait_for() {
  local name="$1" url="$2" deadline=$((SECONDS + HEALTH_TIMEOUT))
  shift 2
  [ "$#" -gt 0 ] || set -- --fail
  log "waiting for ${name} at ${url}"
  while :; do
    if curl -sS "$@" --max-time 5 "${url}" >/dev/null 2>&1; then
      log "${name}: ok"
      return 0
    fi
    [ "${SECONDS}" -lt "${deadline}" ] || break
    sleep 3
  done
  printf '[deploy] %s never became healthy; last 40 lines per service:\n' "${name}" >&2
  compose logs --tail 40 >&2 || true
  die "${name} health check timed out after ${HEALTH_TIMEOUT}s (deployed ${SHA}, previous ${PREVIOUS})"
}

# The services this deployment started because they were not running, so a
# failure stops exactly those and restores the state it found.
BOOTSTRAP_RECORD=".bootstrapped-services"
BOOTSTRAP_SERVICES=()
cleanup_failed_bootstrap() {
  local status=$?
  if [ "${status}" -ne 0 ] && [ "${#BOOTSTRAP_SERVICES[@]}" -gt 0 ]; then
    log "deployment failed; restoring previously stopped bootstrap services"
    compose stop "${BOOTSTRAP_SERVICES[@]}" >/dev/null 2>&1 || true
    rm -f "${BOOTSTRAP_RECORD}"
  fi
}
trap cleanup_failed_bootstrap EXIT

# For a deployer whose host failed: undo only what this deployment started.
abandon_bootstrap() {
  local started=()
  if [ -f "${BOOTSTRAP_RECORD}" ]; then
    while IFS= read -r bootstrapped; do
      [ -n "${bootstrapped}" ] && started+=("${bootstrapped}")
    done < "${BOOTSTRAP_RECORD}"
  fi
  if [ "${#started[@]}" -eq 0 ]; then
    log "this deployment started no services of its own; nothing to undo"
    rm -f "${BOOTSTRAP_RECORD}"
    return 0
  fi
  log "stopping what this deployment started and never activated: ${started[*]}"
  compose stop "${started[@]}"
  rm -f "${BOOTSTRAP_RECORD}"
}

if [ "${PHASE}" = abandon ]; then
  abandon_bootstrap
  log "abandoned; the deployment that was running here is untouched"
  exit 0
fi

if runs_phase prepare; then
  if [[ "$AGENT_DEPLOY_MODE" == "artifacts" ]]; then
    log "pulling release images"
    compose pull
  else
    log "building images"
    # Without the flag, buildx regenerates the attestation on every build, and
    # on the containerd image store Compose then replaces every container for an
    # unchanged image.
    compose build --provenance=false
  fi
  # Read by the new image, which does not start with a value it cannot read. Here
  # rather than at activation: by then the database is migrated and hosts may
  # already run this release.
  log "checking AGENT_EGRESS_PROTECTED_CIDRS"
  compose run --rm --no-deps control-plane \
    python -c 'from cloud_agent_shared.egress import protected_cidrs; protected_cidrs()' \
    || die "the new release cannot read AGENT_EGRESS_PROTECTED_CIDRS (see the error above); correct it and deploy again. Nothing was migrated or replaced"
fi

# Only the database, migrated before the fence: `compose run --no-deps` cannot
# find a Postgres container that does not exist, and a full `up` would replace
# the API before compatibility is proved.
if runs_phase prepare-database; then
  log "starting deployment database"
  # `--wait`, or Alembic races Postgres initialization on a fresh volume.
  compose up -d --wait --wait-timeout "${HEALTH_TIMEOUT}" postgres
  log "migrating deployment database"
  compose run --rm --no-deps migrate

fi

# When no API is running, start the target's early so the host can enroll,
# heartbeat and release the fence; an API that is running stays.
# Both phases call this. Activation repeats it because an earlier failed one may
# have stopped these services, and the fence needs an API to accept a new
# heartbeat.
# The record only grows until the gate or the cleanup clears it: finding a
# service running may mean an earlier phase of this deployment started it.
ensure_bootstrap_listeners() {
  # A listing that failed says nothing about what runs. Read as "nothing runs",
  # it would replace a serving API here and stop it when the deployment fails.
  # Before the record is read, so that a failure here stops nothing either.
  # Spelled out because tests/unit/test_control_plane_deploy.py matches these
  # two probes by their exact text.
  if ! RUNNING_CONTROL_ID="$(compose ps --status running -q control-plane)" \
      || ! RUNNING_MCP_ID="$(compose ps --status running -q mcp-relay)"; then
    die "docker compose ps failed, so what is running is unknown; nothing that was serving has been replaced or stopped. Check that 'docker compose ps' answers on this machine, then run the same deployment again"
  fi

  if [ "${#BOOTSTRAP_SERVICES[@]}" -eq 0 ] && [ -f "${BOOTSTRAP_RECORD}" ]; then
    while IFS= read -r bootstrapped; do
      [ -n "${bootstrapped}" ] && BOOTSTRAP_SERVICES+=("${bootstrapped}")
    done < "${BOOTSTRAP_RECORD}"
    [ "${#BOOTSTRAP_SERVICES[@]}" -eq 0 ] \
      || log "this deployment already started: ${BOOTSTRAP_SERVICES[*]}"
  fi

  local missing=()
  if [ -z "${RUNNING_CONTROL_ID}" ]; then
    missing+=(control-plane)
    BOOTSTRAP_SERVICES+=(control-plane)
  fi
  if [ -z "${RUNNING_MCP_ID}" ]; then
    missing+=(mcp-relay)
    BOOTSTRAP_SERVICES+=(mcp-relay)
  fi
  if [ "${#missing[@]}" -gt 0 ]; then
    log "starting missing target services for parallel host readiness: ${missing[*]}"
    # The host's readiness probes both, and the full `up` that would start them
    # waits for that readiness. Both are loopback-bound by default; web
    # stays down until the gate.
    compose up -d --no-deps "${BOOTSTRAP_SERVICES[@]}"
    printf '%s\n' "${BOOTSTRAP_SERVICES[@]}" > "${BOOTSTRAP_RECORD}"
    if [ -z "${RUNNING_CONTROL_ID}" ]; then
      wait_for "bootstrap control plane" "http://$(probe_host AGENT_CONTROL_PLANE_BIND):${CP_PORT}/healthz"
    fi
    if [ -z "${RUNNING_MCP_ID}" ]; then
      wait_for "bootstrap MCP relay" "http://$(probe_host AGENT_MCP_RELAY_BIND):${MCP_PORT}/healthz"
    fi
  fi
}

# After the migration. A second guard rather than a call in the block above,
# because tests pin the order of this script's text.
if runs_phase prepare-database; then
  ensure_bootstrap_listeners
fi

if ! runs_phase activate; then
  log "phase ${PHASE} complete; nothing serving was replaced"
  exit 0
fi

# The host publishes the target SHA once its local checks pass. This waits for
# that and proves the control plane can dial every eligible sandbox manager
# before replacing the live API.
# First restore what an earlier phase started or a failed attempt stopped: the
# fence needs an API that accepts heartbeats.
ensure_bootstrap_listeners

log "waiting for target ${SHA} host readiness and reverse sandbox_manager probes"
READINESS_CONTAINER="${COMPOSE_PROJECT}-readiness-${GITHUB_RUN_ID:-manual}-${GITHUB_RUN_ATTEMPT:-1}"
READINESS_ARGS=()
if [[ -n "${DEPLOY_PEER_JOB:-}" ]]; then
  READINESS_ARGS=(--name "$READINESS_CONTAINER")
fi
READINESS_MODE_ARGS=()
if [[ -n "${AGENT_DEPLOY_DRAINING_HOST:-}" ]]; then
  READINESS_MODE_ARGS=(--draining-host "${AGENT_DEPLOY_DRAINING_HOST}")
fi
WATCH_READINESS=1 compose run --rm --no-deps ${READINESS_ARGS[@]+"${READINESS_ARGS[@]}"} control-plane \
  python -m cloud_agent.deployment.deploy_readiness \
    --timeout-seconds "${SHARED_READY_TIMEOUT}" \
    --expected-deployment-sha "${SHA}" \
    ${READINESS_MODE_ARGS[@]+"${READINESS_MODE_ARGS[@]}"}

# The gate passed: these now belong to the target stack, and a later failure
# must not stop them alone.
BOOTSTRAP_SERVICES=()
rm -f "${BOOTSTRAP_RECORD}"

log "starting"
# Keep the original activation time when retrying an already healthy release.
if [[ "$(cat .deployed-sha 2>/dev/null || true)" == "${SHA}" && -s .deployed-at ]]; then
  AGENT_WEB_DEPLOYED_AT="$(cat .deployed-at)"
else
  AGENT_WEB_DEPLOYED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
fi
export AGENT_WEB_DEPLOYED_AT
compose up -d --remove-orphans

wait_for "control plane" "http://$(probe_host AGENT_CONTROL_PLANE_BIND):${CP_PORT}/healthz"
wait_for "MCP relay"     "http://$(probe_host AGENT_MCP_RELAY_BIND):${MCP_PORT}/healthz"
if grep -qx model-relay <<<"${ACTIVE_SERVICES}"; then
  wait_for "model relay" "http://$(probe_host AGENT_MODEL_RELAY_BIND):${MODEL_PORT}/healthz"
fi
if grep -qx github-relay <<<"${ACTIVE_SERVICES}"; then
  # Every path is GitHub's, so it has no health route: an answer of any status
  # over TLS is its liveness. Its certificate is for github.com, not this host.
  wait_for "GitHub relay" "https://$(probe_host AGENT_GITHUB_RELAY_BIND):${GITHUB_PORT}/" --insecure
fi
wait_for "web"           "http://$(probe_host AGENT_WEB_BIND):${WEB_PORT}/"
if grep -qx edge <<<"${ACTIVE_SERVICES}"; then
  # Compose recreates a service when its definition changes, not when a file it
  # mounts does, and a replaced file is a new inode the running container never
  # sees. Without this the edge would keep routing by the old release's rules.
  EDGE_CONFIG="$(from_env AGENT_EDGE_CONFIG_FILE)"; EDGE_CONFIG="${EDGE_CONFIG:-./edge.nginx.conf}"
  [[ "${EDGE_CONFIG}" == /* ]] || EDGE_CONFIG="$(dirname "${COMPOSE_FILE}")/${EDGE_CONFIG}"
  if ! compose exec -T edge cat /etc/nginx/conf.d/default.conf </dev/null 2>/dev/null \
      | cmp -s - "${EDGE_CONFIG}"; then
    log "restarting edge to load its new configuration"
    compose restart edge
  fi
  wait_for "edge web route" "http://$(probe_host AGENT_EDGE_BIND):${EDGE_PORT}/"
  wait_for "edge API route" "http://$(probe_host AGENT_EDGE_BIND):${EDGE_PORT}/api/healthz"
fi

# Last and only on success: operators read these to see what is running.
printf '%s\n' "${SHA}" > .deployed-sha
printf '%s\n' "${AGENT_WEB_DEPLOYED_AT}" > .deployed-at
log "deployed ${SHA} (was ${PREVIOUS})"
