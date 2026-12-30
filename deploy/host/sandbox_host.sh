#!/usr/bin/env bash
#
# Stand up agent-job runners on a runner host: the runner, its sandbox manager
# and the tunnels to the control plane. Sandboxes run on one bridge per group,
# created through the Docker API behind this deployment's host nftables table.
#
# Usage, from the repository root on the runner host:
#
#   deploy/host/sandbox_host.sh up        # build, start the tunnels, sandbox manager and runner
#   deploy/host/sandbox_host.sh prepare   # the half of `up` that replaces nothing
#   deploy/host/sandbox_host.sh activate  # the other half: drain, replace, prove
#   deploy/host/sandbox_host.sh preflight # can this host isolate a sandbox?
#   deploy/host/sandbox_host.sh check     # prove the tunnels and the stack are ready
#   deploy/host/sandbox_host.sh status    # what is running, and the log tails
#   deploy/host/sandbox_host.sh down      # stop everything this file started
#
# Configuration comes from the environment or from .env on this host; see
# ENVIRONMENT.md and require_env below. Each tunnel key gets its own account on
# the far host, with the Match block in deploy/host/sshd-tunnels.conf.example and
# one authorized_keys line; Admin → Servers → Server setup generates all of it.
# The MCP key needs one forwarded port and no shell:
#
#   command="",restrict,port-forwarding,permitopen="127.0.0.1:8001" ssh-ed25519 AAAA... agent-mcp
#
# The control-plane key also names the one reverse listener it may open:
#
#   command="",restrict,port-forwarding,permitopen="127.0.0.1:8000",permitlisten="172.24.0.1:18092" ssh-ed25519 AAAA... agent-control

set -Eeuo pipefail

AGENT_DEPLOY_MODE="${AGENT_DEPLOY_MODE:-source}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="deploy/host/docker-compose.sandbox.yml"
APP_DIR="${APP_DIR:-$(pwd)}"
cd "$APP_DIR"

# CI runners on this machine share this user's ~/.docker/buildx/current, and a
# finished CI cell deletes the builder it selected there. Under the deploy root
# the builds below stay on the daemon's own builder.
export BUILDX_CONFIG="${APP_DIR}/.buildx"

log() { printf '[sandbox-host] %s\n' "$*"; }
warn() { printf '[sandbox-host] WARNING: %s\n' "$*" >&2; }
die() { printf '[sandbox-host] ERROR: %s\n' "$*" >&2; exit 1; }

case "$AGENT_DEPLOY_MODE" in
  source|artifacts) ;;
  *) die "AGENT_DEPLOY_MODE must be source or artifacts" ;;
esac

# Compose parses the environment and .env, because reimplementing its dotenv
# rules (references, quotes, inline comments, exported empty values) would
# disagree with it. A tiny stdin model avoids evaluating the stack's required
# substitutions before require_env can report them clearly.
_COMPOSE_ENVIRONMENT=""
load_compose_environment() {
  local command=(docker compose)
  [[ -f .env ]] && command+=(--env-file .env)
  _COMPOSE_ENVIRONMENT="$(
    printf 'services: {}\n' | "${command[@]}" -f - config --environment
  )" || die "docker compose could not resolve the environment used by this stack"
}

# env_or_dotenv NAME [DEFAULT]: the default also stands in for an empty value.
env_or_dotenv() {
  local line value=""
  while IFS= read -r line; do
    if [[ "${line%%=*}" == "$1" ]]; then
      value="${line#*=}"
      break
    fi
  done <<< "$_COMPOSE_ENVIRONMENT"
  printf '%s' "${value:-${2:-}}"
}

case "${1:-}" in
  up|prepare|activate|preflight|check|status|down|mark-ready) load_compose_environment ;;
esac

if [[ "$AGENT_DEPLOY_MODE" == "artifacts" ]]; then
  source "$SCRIPT_DIR/../release/artifact_env.sh"
  prepare_artifact_deployment host "$_COMPOSE_ENVIRONMENT"
  load_compose_environment
fi

# COMPOSE_PROJECT is required and has no default: it prefixes every container,
# image and network, and a second deployment on this machine that shared it
# would silently adopt the first one's containers.
COMPOSE_PROJECT="$(env_or_dotenv COMPOSE_PROJECT)"
TUNNEL_PREFIXES=(AGENT_MCP_TUNNEL AGENT_CONTROL_PLANE_TUNNEL)
# This host has the model relay's tunnel only when it names the relay.
if [[ -n "$(env_or_dotenv AGENT_SANDBOX_MODEL_RELAY_URL)" ]]; then
  [[ -n "$(env_or_dotenv AGENT_MODEL_TUNNEL_SSH_DESTINATION)" ]] \
    || die "AGENT_SANDBOX_MODEL_RELAY_URL is set, so AGENT_MODEL_TUNNEL_SSH_DESTINATION must name the model relay's tunnel account (user@control-plane-host); run server setup again or unset the URL"
  TUNNEL_PREFIXES+=(AGENT_MODEL_TUNNEL)
fi

# A function, so that only a command that runs compose needs the project name.
compose() {
  if [[ "$AGENT_DEPLOY_MODE" == "artifacts" ]]; then
    case "$1" in
      build) die "artifact deployments cannot build images" ;;
      up) shift; set -- up --pull never "$@" ;;
      run) shift; set -- run --pull never "$@" ;;
    esac
  fi
  [[ -n "$COMPOSE_PROJECT" ]] || die \
    "COMPOSE_PROJECT is not set — export it or put it in .env (e.g. freeinference-cloud-agent-sandbox-staging). It is what keeps this stack apart from the other environment on this machine."
  local env_file=()
  [[ -f .env ]] && env_file=(--env-file .env)
  docker compose -p "$COMPOSE_PROJECT" -f "$COMPOSE_FILE" ${env_file[@]+"${env_file[@]}"} "$@"
}

SANDBOX_IMAGE="$(env_or_dotenv AGENT_SANDBOX_IMAGE freeinference-cloud-agent-job:latest)"
# With this set, a source deployment pulls the sandbox image published for this
# same commit, whose digest every host can fetch, so a group created here can be
# restored elsewhere.
SANDBOX_IMAGE_PULL="$(env_or_dotenv AGENT_SANDBOX_IMAGE_PULL)"
case "${SANDBOX_IMAGE_PULL:-false}" in
  true|false) ;;
  *) die "AGENT_SANDBOX_IMAGE_PULL must be true or false" ;;
esac
MCP_HOSTNAME="$(env_or_dotenv AGENT_MCP_HOSTNAME agent-mcp)"
MCP_TUNNEL_PORT="$(env_or_dotenv AGENT_MCP_TUNNEL_LISTEN_PORT 8000)"
CONTROL_PLANE_HOSTNAME="$(env_or_dotenv AGENT_CONTROL_PLANE_HOSTNAME agent-control-plane)"
# The route-less network the MCP relay is discovered on. The runner creates
# group bridges through the Docker API, so it needs the daemon-side name.
RELAY_NETWORK="$(env_or_dotenv AGENT_RELAY_NETWORK)"
RELAY_NETWORK="${RELAY_NETWORK:-${COMPOSE_PROJECT:+${COMPOSE_PROJECT}-}agent-relays}"
AGENT_RELAY_NETWORK="$RELAY_NETWORK"
export AGENT_RELAY_NETWORK

require_env() {
  # Named up front, because each of these fails much later and much less
  # legibly.
  local missing=() name prefix
  for name in AGENT_SANDBOX_IMAGE \
              AGENT_SANDBOX_MANAGER_TOKEN \
              AGENT_MCP_TUNNEL_SSH_DESTINATION AGENT_MCP_TUNNEL_SSH_KEY \
              AGENT_MCP_TUNNEL_SSH_KNOWN_HOSTS \
              AGENT_CONTROL_PLANE_TUNNEL_SSH_DESTINATION \
              AGENT_CONTROL_PLANE_TUNNEL_SSH_KEY \
              AGENT_CONTROL_PLANE_TUNNEL_SSH_KNOWN_HOSTS \
              AGENT_SANDBOX_MANAGER_REVERSE_BIND AGENT_SANDBOX_MANAGER_REVERSE_PORT \
              AGENT_SANDBOX_MANAGER_ADVERTISE_URL \
              AGENT_EGRESS_CHAT_NETWORK_POOL AGENT_EGRESS_DNS_SERVER; do
    [[ -n "$(env_or_dotenv "$name")" ]] || missing+=("$name")
  done
  if [[ ${#missing[@]} -gt 0 ]]; then
    die "missing from the environment or .env: ${missing[*]} (see ENVIRONMENT.md)"
  fi

  # The control plane reads the host from the enrolment credential, so two stacks
  # sharing one state root would register as one host.
  if [[ -n "$(env_or_dotenv SIBLING_COMPOSE_PROJECTS)" ]]; then
    local state_root
    state_root="$(env_or_dotenv AGENT_HOST_STATE_ROOT)"
    if [[ -z "$state_root" || "$(realpath -m "$state_root")" == "$(realpath -m /var/lib/hybridinference/agent-host)" ]]; then
      die "this host runs another environment (SIBLING_COMPOSE_PROJECTS is set), so AGENT_HOST_STATE_ROOT must be unique to this stack; an unset value or the shared default mixes enrollment credentials across environments."
    fi
  fi

  local key known
  for prefix in "${TUNNEL_PREFIXES[@]}"; do
    key="$(env_or_dotenv "${prefix}_SSH_KEY")"
    known="$(env_or_dotenv "${prefix}_SSH_KNOWN_HOSTS")"
    [[ -r "$key" ]] || die "${prefix}_SSH_KEY=$key is not readable on this host"
    [[ -s "$known" ]] || die \
      "${prefix}_SSH_KNOWN_HOSTS=$known is missing or empty. Generate it with
       ssh-keyscan, verify the far host's fingerprint, and mount it read-only;
       host verification is mandatory for every scoped relay."
  done

  # The sandbox manager publishes no host port, so without the reverse forward
  # the control deploy would wait its full readiness timeout on an unreachable
  # address.
  local reverse_bind reverse_port advertise_url
  reverse_bind="$(env_or_dotenv AGENT_SANDBOX_MANAGER_REVERSE_BIND)"
  reverse_port="$(env_or_dotenv AGENT_SANDBOX_MANAGER_REVERSE_PORT)"
  advertise_url="$(env_or_dotenv AGENT_SANDBOX_MANAGER_ADVERTISE_URL)"
  case "$reverse_bind" in
    0.0.0.0|127.0.0.1|localhost|::|::1)
      die "AGENT_SANDBOX_MANAGER_REVERSE_BIND=$reverse_bind is not the control-plane Docker bridge gateway: loopback is invisible to its containers and a wildcard exposes the sandbox manager to the host network"
      ;;
  esac
  [[ "$reverse_port" =~ ^[0-9]+$ \
     && "$reverse_port" -ge 1 \
     && "$reverse_port" -le 65535 ]] \
    || die "AGENT_SANDBOX_MANAGER_REVERSE_PORT must be an integer from 1 through 65535 (got '$reverse_port')"
  [[ "$advertise_url" =~ ^https?://[^/]+(:[0-9]+)?(/.*)?$ ]] \
    || die "AGENT_SANDBOX_MANAGER_ADVERTISE_URL must be an http(s) URL reachable by the control plane (got '$advertise_url')"
}

normalise_host_path() {
  local value="$1"
  while [[ "$value" != "/" && "$value" == */ ]]; do
    value="${value%/}"
  done
  printf '%s' "$value"
}

validate_retained_config() {
  # The runner performs the authoritative token exchange later.
  local state_root enroll_token
  state_root="$(env_or_dotenv AGENT_HOST_STATE_ROOT /var/lib/hybridinference/agent-host)"
  enroll_token="$(env_or_dotenv AGENT_ENROLL_TOKEN)"
  if [[ -z "$enroll_token" && ! -s "${state_root%/}/credential" ]]; then
    die "retained sandbox mode requires AGENT_ENROLL_TOKEN or the persisted host credential at ${state_root%/}/credential"
  fi

  # The image defaults and SHARED_SANDBOX_RUNTIME_PINS are one reviewed protocol
  # unit; the control plane rejects a host that overrides one.
  local default_pin configured_pin
  for default_pin in CLAUDE_CODE_VERSION CODEX_VERSION PI_VERSION OPENCODE_VERSION KILO_VERSION GROK_VERSION; do
    configured_pin="$(env_or_dotenv "$default_pin")"
    [[ -z "$configured_pin" ]] || die \
      "$default_pin is a source-level shared protocol pin, not a host override. Remove it from this host's configuration. To change the default, update the Dockerfile and SHARED_SANDBOX_RUNTIME_PINS together in a reviewed change; to run another version of an agent, update it from Admin -> Agents."
  done

  # The runner's own vocabulary is wider, so a value only one side knows is
  # refused here.
  local storage_probe
  storage_probe="$(env_or_dotenv AGENT_HOST_STORAGE_PROBE overlay_root)"
  [[ "$storage_probe" == "overlay_root" || "$storage_probe" == "off" ]] \
    || die "AGENT_HOST_STORAGE_PROBE must be 'overlay_root' or 'off' (got '$storage_probe')"

  local slots resident_capacity chat_idle_timeout source_import_max
  # Until an admin sets a limit on the Servers page. Two is the shared-live
  # floor and 128 the pool's ceiling.
  slots="$(env_or_dotenv AGENT_HOST_SLOTS 3)"
  [[ "$slots" =~ ^[0-9]+$ && "$slots" -ge 2 && "$slots" -le 128 ]] \
    || die "AGENT_HOST_SLOTS must be an integer from 2 through 128 (got '${slots:-unset}')"
  resident_capacity="$(env_or_dotenv AGENT_SHARED_RESIDENT_CAPACITY 8)"
  [[ "$resident_capacity" =~ ^[0-9]+$ \
     && "$resident_capacity" -ge 2 \
     && "$resident_capacity" -le 128 ]] \
    || die "AGENT_SHARED_RESIDENT_CAPACITY must be an integer from 2 through 128 (got '$resident_capacity')"
  chat_idle_timeout="$(env_or_dotenv AGENT_CHAT_IDLE_TIMEOUT_S 1800)"
  [[ "$chat_idle_timeout" =~ ^[0-9]+([.][0-9]+)?$ \
     ]] && awk -v value="$chat_idle_timeout" 'BEGIN { exit !(value > 0) }' \
    || die "AGENT_CHAT_IDLE_TIMEOUT_S must be a positive number of seconds (got '$chat_idle_timeout')"
  # The runner would silently fall back to 1024. Base 10 and at most five
  # significant digits, so a leading zero or an overlong value reads as it does
  # to int().
  source_import_max="$(env_or_dotenv AGENT_SOURCE_IMPORT_MAX_MIB 1024)"
  [[ "$source_import_max" =~ ^0*[1-9][0-9]{0,4}$ ]] \
    && (( 10#$source_import_max <= 65536 )) \
    || die "AGENT_SOURCE_IMPORT_MAX_MIB must be a whole number of MiB from 1 through 65536 (got '$source_import_max')"

  # Docker DNS round-robins every container that claims an alias.
  if [[ "$MCP_HOSTNAME" == "$CONTROL_PLANE_HOSTNAME" ]]; then
    die "AGENT_MCP_HOSTNAME ('$MCP_HOSTNAME') and AGENT_CONTROL_PLANE_HOSTNAME ('$CONTROL_PLANE_HOSTNAME') must be distinct Docker aliases"
  fi
  # Chat files live in Docker's writable layer, so the daemon must be the one on
  # the configured storage root.
  local expected_root actual_root
  expected_root="$(env_or_dotenv AGENT_RETAINED_DOCKER_DATA_ROOT /var/lib/docker)"
  expected_root="$(normalise_host_path "$expected_root")"
  [[ "$expected_root" == /* ]] \
    || die "AGENT_RETAINED_DOCKER_DATA_ROOT must be an absolute host path (got '$expected_root')"
  actual_root="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null)" \
    || die "could not inspect DockerRootDir for retained sandbox storage"
  actual_root="$(normalise_host_path "$actual_root")"
  [[ "$actual_root" == "$expected_root" ]] \
    || die "DockerRootDir is '${actual_root:-unknown}', but AGENT_RETAINED_DOCKER_DATA_ROOT expects '$expected_root'"

  log "retained storage verified at ${actual_root}; enrolled host state is available"
}

# Which code generation is online, for the control plane to check before it
# replaces its API.
shared_live_ready_file() {
  # Beside .deployed-sha, since Docker may own the enrollment directory. Compose
  # binds this same file.
  printf '%s/.shared-live-ready' "${PWD%/}"
}

write_shared_live_marker() {
  local ready_file
  ready_file="$(shared_live_ready_file)"
  # Written in place: every runner binds this inode. An empty or partial value
  # makes runners omit the capability, so an interrupted write fails closed.
  printf '%s\n' "$1" > "$ready_file" \
    || die "could not write shared-live marker $ready_file"
  chmod 0644 "$ready_file" \
    || die "could not make shared-live marker readable by runner replicas"
}

prepare_shared_live_marker() {
  local deployment_sha
  deployment_sha="${AGENT_DEPLOYMENT_SHA:-}"
  if [[ -z "$deployment_sha" ]]; then
    deployment_sha="$(git rev-parse HEAD 2>/dev/null || true)"
  fi
  [[ -n "$deployment_sha" ]] \
    || die "shared-live deployment needs AGENT_DEPLOYMENT_SHA or a git checkout at the target commit"
  AGENT_DEPLOYMENT_SHA="$deployment_sha"
  export AGENT_DEPLOYMENT_SHA
  write_shared_live_marker "pending:${deployment_sha}"
  log "invalidated shared-live readiness until target ${deployment_sha} passes every host check"
}

complete_shared_live_marker() {
  local requested_sha="${1:-}" deployment_sha ready_file current
  deployment_sha="${requested_sha:-${AGENT_DEPLOYMENT_SHA:-}}"
  [[ -n "$deployment_sha" ]] || die "no deployment SHA was supplied for shared-live readiness"
  ready_file="$(shared_live_ready_file)"
  current=""
  if [[ -r "$ready_file" ]]; then
    current="$(<"$ready_file")"
  fi
  [[ "$current" == "pending:${deployment_sha}" ]] \
    || die "shared-live marker is '${current:-missing}', expected pending:${deployment_sha}; refusing to attest the wrong deployment"
  write_shared_live_marker "$deployment_sha"
  log "shared-live host deployment ${deployment_sha} is ready for control-plane activation"
}

# Python derives its own monotonic deadline from the remaining duration it is
# given.
STORAGE_ATTEST_BUDGET_S=30
STORAGE_ATTESTATION_SCRIPT="${SCRIPT_DIR}/storage_attestation.py"

storage_verdict_file() {
  # Runners bind the directory, then open its current verdict each sample.
  printf '%s/.storage-probe/verdict.json' "${PWD%/}"
}

prepare_storage_verdict() {
  # The one fatal storage path: the directory is a required bind source.
  python3 "$STORAGE_ATTESTATION_SCRIPT" prepare \
    --verdict-file "$(storage_verdict_file)" \
    --deployment-sha "${AGENT_DEPLOYMENT_SHA:-}" \
    || die "could not write the storage-probe verdict to $(storage_verdict_file)"
}

verify_storage_probe() {
  # Nonfatal, and last, so it spends only time no fatal proof needed.
  local runner_id="$1" deadline="$2" fenced="$3" probe remaining
  probe="$(env_or_dotenv AGENT_HOST_STORAGE_PROBE overlay_root)"
  remaining="$STORAGE_ATTEST_BUDGET_S"
  if (( fenced && deadline - SECONDS < remaining )); then
    remaining=$((deadline - SECONDS))
  fi
  python3 "$STORAGE_ATTESTATION_SCRIPT" verify \
    --verdict-file "$(storage_verdict_file)" \
    --deployment-sha "${AGENT_DEPLOYMENT_SHA:-}" \
    --daemon-json "${DOCKER_DAEMON_JSON:-/etc/docker/daemon.json}" \
    --probe "$probe" \
    --budget-seconds "$remaining" \
    --runner "$runner_id" \
    || warn "storage attestation failed unexpectedly; storage attestation not refreshed"
}

probe_sandbox_relay() {
  local network="$1" url="$2" label="$3" deadline="$4" diagnostic="$5"
  local relay_service="$6" relay_id relay_ip relay_host relay_error=""
  local backend code="" first_failure=1 relay_ready
  local runtime_args=()
  backend="$(env_or_dotenv AGENT_SANDBOX_BACKEND kata)"
  if [[ "$backend" == "kata" ]]; then
    runtime_args=(--runtime "$KATA_RUNTIME")
  fi

  while true; do
    relay_ready=1
    if [[ "$backend" == "kata" ]]; then
      # Docker's embedded resolver is not inside the Kata VM.
      relay_id="$(compose ps -q "$relay_service" 2>/dev/null || true)"
      relay_ip=""
      relay_error="compose service has no container ID"
      if [[ -n "$relay_id" ]]; then
        relay_ip="$(docker inspect "$relay_id" 2>/dev/null | python3 -c \
          'import json, sys; print(json.load(sys.stdin)[0]["NetworkSettings"]["Networks"][sys.argv[1]]["IPAddress"])' "$network" 2>/dev/null || true)"
        relay_error="container has no address on ${network}"
      fi
      if [[ -n "$relay_ip" ]]; then
        relay_error=""
        relay_host="${url#*://}"
        relay_host="${relay_host%%:*}"
        runtime_args=(--runtime "$KATA_RUNTIME" --add-host "${relay_host}=${relay_ip}")
      else
        relay_ready=0
        code=""
      fi
    fi
    # `-f` matters: a tunnel that reaches a 503 is not ready.
    if [[ "$relay_ready" == "1" ]] && code="$(docker run --rm --network "$network" \
         ${runtime_args[@]+"${runtime_args[@]}"} \
         --entrypoint /bin/sh "$SANDBOX_IMAGE" \
         -c 'curl -fsS -o /dev/null -w "%{http_code}" --max-time 15 "$1"' \
         sh "$url" 2>/dev/null)" && [[ "$code" == "200" ]]; then
      log "the sandbox network can reach the healthy ${label} through its tunnel"
      return 0
    fi
    if (( SECONDS >= deadline )); then
      if [[ -n "$relay_error" ]]; then
        die "${label} is not available on ${network} (${relay_error}). ${diagnostic}"
      fi
      die "a sandbox on ${network} cannot reach a healthy ${url} (last HTTP status: ${code:-none}). ${diagnostic}"
    fi
    if [[ "$first_failure" == "1" ]]; then
      log "${label} is not ready from ${network} yet; waiting for the parallel control deployment"
      first_failure=0
    fi
    sleep 3
  done
}

wait_for_sandbox_manager_health() {
  # The runners' preflight asks the sandbox manager for its sandboxes exactly
  # once, and `compose up -d` returns before it has finished reconciling them.
  local deadline="${1:-$SECONDS}" sandbox_manager_id
  sandbox_manager_id="$(compose ps -q sandbox-manager)" || sandbox_manager_id=""
  [[ -n "$sandbox_manager_id" ]] \
    || die "no sandbox-manager replica is running; shared-live cannot be attested"
  while :; do
    # Any HTTP answer settles it, the 401 of an unauthenticated probe included.
    if docker exec "$sandbox_manager_id" python3 -c 'import urllib.error, urllib.request
try:
    urllib.request.urlopen("http://127.0.0.1:8092/health", timeout=2)
except urllib.error.HTTPError:
    pass' >/dev/null 2>&1; then
      return 0
    fi
    if (( SECONDS >= deadline )); then
      die "the sandbox manager did not answer /health before the readiness deadline.
     'docker logs ${sandbox_manager_id}' shows why it is not serving; a reconcile that
     raises at startup exits the process and every runner then reports the chat
     session supervisor as unavailable."
    fi
    sleep 1
  done
}

check_shared_live_stack() {
  local deadline="${1:-$SECONDS}" fenced="${2:-0}"
  # The runner completes the preflight its turns' processes run, then attests.
  # Reading capabilities alone could publish the marker just before a runner
  # still in its own probe crash-looped.
  local runner_id capability turn_probe
  runner_id="$(compose ps -q runner)" \
    || die "could not list the runner container for shared-live verification"
  [[ -n "$runner_id" ]] || die "no running runner container is available to attest shared-sandbox-v1"
  [[ "$runner_id" != *$'\n'* ]] \
    || die "more than one runner container is listed (${runner_id//$'\n'/, }); a host runs one: run activate again, or remove the older one"

  wait_for_sandbox_manager_health "$deadline"

  # The runner is of an earlier release when an update failed before it replaced
  # the containers, and `check` runs then. Its backend has the check as a method.
  capability="$(docker exec "$runner_id" python -c '
from cloud_agent_host.container.sandbox import build_backend_from_env
from cloud_agent_host.service.host_capabilities import _shared_live_host_capabilities as capabilities
backend = build_backend_from_env()
try:
    from cloud_agent_host.container.sandbox_preflight import preflight
except ModuleNotFoundError as exc:
    if exc.name != "cloud_agent_host.container.sandbox_preflight":
        raise
    backend.preflight()
else:
    preflight(backend)
print(",".join(capabilities(backend, backend.version_stamp())))')" \
    || die "runner $runner_id could not complete sandbox preflight and shared-live capability attestation (docker exec status: $?)"
  [[ ",${capability}," == *,shared-sandbox-v1,* ]] \
    || die "runner $runner_id did not attest shared-sandbox-v1 (reported '${capability:-no capability}'); check slots, runtime/helper pins, sandbox image labels and sandbox manager configuration"
  # Prove the image can start a turn before the marker is published: with
  # nothing on standard input it runs the preflight a real turn does, then
  # declines. Nothing is claimed.
  while ! turn_probe="$(docker exec "$runner_id" python -m cloud_agent_host.runner \
    --turn --handover-fd 1 2>&1)"; do
    (( SECONDS < deadline )) \
      || die "runner $runner_id cannot start a turn process: ${turn_probe:-no output}"
    log "waiting for the runner to be able to start a turn: ${turn_probe:-no output}"
    sleep 3
  done
  # The one line the child writes to the handover descriptor; stderr is captured
  # with it to explain a failure.
  turn_answer="$(printf '%s\n' "$turn_probe" | grep -E '^declined' | head -n 1 || true)"
  if [[ -n "$turn_answer" ]]; then
    log "turn processes start: ${turn_answer}"
  else
    die "runner $runner_id started a turn process that answered '${turn_probe:-nothing}' instead of declining an empty turn; the image cannot run turns"
  fi

  # Dial the sandbox manager too, which catches a crash-loop or a DockerRootDir
  # mismatch.
  local sandbox_manager_root expected_root control_status recent_runner_logs
  while ! sandbox_manager_root="$(docker exec "$runner_id" python -c \
    'import json, os, urllib.request; url = os.environ["AGENT_SANDBOX_MANAGER_URL"].rstrip("/") + "/health"; request = urllib.request.Request(url, headers={"X-Agent-Workspace-Token": os.environ["AGENT_SANDBOX_MANAGER_TOKEN"]}); print(json.load(urllib.request.urlopen(request, timeout=10)).get("retained_docker_data_root") or "")')"; do
    (( SECONDS < deadline )) \
      || die "runner $runner_id cannot authenticate to the sandbox manager health endpoint"
    log "sandbox manager is not ready yet; retrying"
    sleep 3
  done
  expected_root="$(env_or_dotenv AGENT_RETAINED_DOCKER_DATA_ROOT /var/lib/docker)"
  expected_root="$(normalise_host_path "$expected_root")"
  sandbox_manager_root="$(normalise_host_path "$sandbox_manager_root")"
  [[ "$sandbox_manager_root" == "$expected_root" ]] \
    || die "sandbox manager reports retained DockerRootDir '${sandbox_manager_root:-unset}', expected '$expected_root'"

  # A different tunnel from the MCP relay's. The control-plane deployment proves
  # the way back.
  while ! control_status="$(docker exec "$runner_id" python -c \
    'import os, urllib.request; url = os.environ["AGENT_CONTROL_PLANE_URL"].rstrip("/") + "/healthz"; print(urllib.request.urlopen(url, timeout=10).status)')"; do
    (( SECONDS < deadline )) \
      || die "runner $runner_id cannot reach the control-plane health endpoint"
    log "control plane is not ready through its tunnel yet; waiting for the parallel deployment"
    sleep 3
  done
  [[ "$control_status" == "200" ]] \
    || die "control-plane health endpoint returned '${control_status:-no status}'"

  # A runner whose credential was rejected stays alive and stops claiming, so
  # container health does not show it.
  recent_runner_logs="$(compose logs --since 2m runner 2>&1 || true)"
  if grep -q "agent_host_credential_rejected" <<<"$recent_runner_logs"; then
    die "the control plane rejected this host's persisted credential; re-enrol the host before enabling retained chats"
  fi

  # Nonfatal, so after every check that can refuse this host: they retry against
  # this same deadline.
  verify_storage_probe "$runner_id" "$deadline" "$fenced"

  log "host-local shared-live ready: the runner attests shared-sandbox-v1, can start a turn process, reaches the control plane, and sandbox manager storage is ${sandbox_manager_root}"
}

KATA_RUNTIME="io.containerd.kata.v2"
KATA_SETUP_SCRIPT="${KATA_SETUP_SCRIPT:-deploy/host/setup_kata_runtime.sh}"
if [[ "$AGENT_DEPLOY_MODE" == "artifacts" && "$KATA_SETUP_SCRIPT" == "deploy/host/setup_kata_runtime.sh" ]]; then
  KATA_SETUP_SCRIPT="$SCRIPT_DIR/setup_kata_runtime.sh"
fi

require_kata_host() {
  # Gate before anything starts, or an unprovisioned host reads as a broken
  # queue.
  local backend
  backend="$(env_or_dotenv AGENT_SANDBOX_BACKEND kata)"

  if [[ "$backend" != "kata" ]]; then
    # Said out loud: this deployment has no kernel boundary.
    warn "AGENT_SANDBOX_BACKEND=${backend}: sandboxes on this host share the host kernel."
    warn "Repository code runs against the host's own syscall surface. Acceptable for"
    warn "trusted repositories only. For untrusted or multi-tenant work, install Kata"
    warn "(sudo ${KATA_SETUP_SCRIPT}) and drop the override."
    return 0
  fi

  [[ -x "$KATA_SETUP_SCRIPT" ]] || die "missing ${KATA_SETUP_SCRIPT}; cannot verify this host's Kata runtime"
  if ! "$KATA_SETUP_SCRIPT" --check; then
    die "this host is not provisioned for Kata. Install it with:
    sudo ${KATA_SETUP_SCRIPT}
  Or accept a shared host kernel *explicitly* by setting AGENT_SANDBOX_BACKEND=container
  in .env. There is deliberately no automatic fallback: silently downgrading the
  isolation boundary is the one failure mode nobody would notice."
  fi
}

kata_smoke_test() {
  # The authoritative check: ask a real container which kernel it runs. Hosts
  # have passed every cheaper one while jobs shared the host kernel.
  local backend host_kernel guest_kernel
  backend="$(env_or_dotenv AGENT_SANDBOX_BACKEND kata)"
  [[ "$backend" == "kata" ]] || return 0

  host_kernel="$(uname -r)"
  log "starting one container under ${KATA_RUNTIME} to confirm it gets its own kernel"
  if ! guest_kernel="$(docker run --rm --runtime "$KATA_RUNTIME" --entrypoint /bin/sh \
    "$SANDBOX_IMAGE" -c 'uname -r' 2>&1)"; then
    die "could not start a container under ${KATA_RUNTIME}: ${guest_kernel}
  The shim is installed but the runtime does not work. '${KATA_SETUP_SCRIPT} --check'
  and 'kata-runtime check' will say more."
  fi
  guest_kernel="$(printf '%s' "$guest_kernel" | tail -1 | tr -d '[:space:]')"

  if [[ "$guest_kernel" == "$host_kernel" ]]; then
    die "the sandbox reported the host's own kernel (${host_kernel}), so it is NOT
  VM-isolated even though the runtime was accepted. Refusing to start runners:
  a deployment that believes it has a kernel boundary and does not is worse than
  one that knows it does not."
  fi
  log "VM isolation confirmed: guest kernel ${guest_kernel}, host kernel ${host_kernel}"
}

cmd_preflight() {
  command -v docker >/dev/null || die "docker is not installed on this host"
  docker info >/dev/null 2>&1 || die "the Docker daemon is not running (or not accessible)"
  validate_retained_config
  require_kata_host
  kata_smoke_test
}

check_candidate() {
  # A separate container with no live mounts or credentials runs the full Kata
  # observer probe before the first disruptive operation, on a cold host too.
  local runner_image backend
  # A source build without an explicit image uses Compose's project-service tag.
  runner_image="$(compose config --format json | python3 -c \
    'import json, sys; model = json.load(sys.stdin); print(model["services"]["runner"].get("image") or model["name"] + "-runner")')"
  [[ -n "$runner_image" && "$runner_image" != *$'\n'* ]] \
    || die "could not resolve exactly one candidate runner image"
  backend="$(env_or_dotenv AGENT_SANDBOX_BACKEND)"
  log "checking candidate kernel, guest observer and image attestation before draining"
  docker run --rm --network none \
    -v /var/run/docker.sock:/var/run/docker.sock:ro \
    -e "AGENT_SANDBOX_BACKEND=${backend:-kata}" \
    -e "AGENT_SANDBOX_IMAGE=$SANDBOX_IMAGE" \
    "$runner_image" python -m cloud_agent_host.candidate_check
  # The network settings, read by the parser the new runners will use, before
  # the old ones are drained.
  log "checking this deployment's sandbox network settings with the candidate's parser"
  docker run --rm --network none \
    -e "AGENT_SANDBOX_NAMESPACE=$COMPOSE_PROJECT" \
    -e "AGENT_RELAY_NETWORK=$RELAY_NETWORK" \
    -e "AGENT_EGRESS_CHAT_NETWORK_POOL=$(env_or_dotenv AGENT_EGRESS_CHAT_NETWORK_POOL)" \
    -e "AGENT_EGRESS_DNS_SERVER=$(env_or_dotenv AGENT_EGRESS_DNS_SERVER)" \
    -e "AGENT_EGRESS_PROTECTED_CIDRS=$(env_or_dotenv AGENT_EGRESS_PROTECTED_CIDRS)" \
    -e "AGENT_SANDBOX_MCP_URL=http://${MCP_HOSTNAME}:${MCP_TUNNEL_PORT}" \
    "$runner_image" python -c 'from cloud_agent_shared.egress import network_from_env; network_from_env()' \
    || die "the sandbox network settings were refused (see the error above); fix AGENT_EGRESS_CHAT_NETWORK_POOL, AGENT_EGRESS_DNS_SERVER or AGENT_EGRESS_PROTECTED_CIDRS before any runner is drained"
}

# This machine's name in the admin host switch, which a container cannot find
# out. The physical server is reported apart, since one may run several enrolled
# environments. Exported for the `compose up` in `activate`, which may be a
# process of its own.
resolve_host_identity() {
  AGENT_PHYSICAL_HOST="$(env_or_dotenv AGENT_PHYSICAL_HOST)"
  if [[ -z "$AGENT_PHYSICAL_HOST" ]]; then
    AGENT_PHYSICAL_HOST="$(hostname -s 2>/dev/null || hostname)"
  fi
  export AGENT_PHYSICAL_HOST

  if [[ -z "$(env_or_dotenv AGENT_RUNNER_HOST)" ]]; then
    AGENT_RUNNER_HOST="$(hostname -s 2>/dev/null || hostname)"
    export AGENT_RUNNER_HOST
    log "this machine joins the host pool as '${AGENT_RUNNER_HOST}'" \
        "(set AGENT_RUNNER_HOST in .env to rename it)"
  fi
}

# By digest only: the control plane writes one into .env after the image's
# attestation proved this repository's publish workflow built it from the commit
# being deployed. A tag was never through that check, and this host cannot make
# it.
pull_published_sandbox_image() {
  if [[ ! "$SANDBOX_IMAGE" =~ ^[^@[:space:]]+@sha256:[0-9a-f]{64}$ ]]; then
    die "AGENT_SANDBOX_IMAGE_PULL=true pulls a sandbox image by digest (<repository>@sha256:<digest>), not '${SANDBOX_IMAGE}': a tag can be moved after the image it named was verified"
  fi
  log "pulling the published sandbox image (${SANDBOX_IMAGE})"
  docker pull "$SANDBOX_IMAGE"
}

# The serving containers start helpers from their own image by its id, the sandbox
# manager's network check among them, and that check failing stops every running
# sandbox. Docker's containerd image store can forget an image whose name a build
# takes over (moby/moby#48907), so a second name holds it until `activate` has
# replaced the containers.
keep_serving_images() {
  local ids_text id image problem
  ids_text="$(compose ps -q runner sandbox-manager)" \
    || die "could not list the serving containers; refusing to build over their images"
  while read -r id; do
    [[ -n "$id" ]] || continue
    image="$(docker container inspect --format '{{.Image}}' "$id")" \
      || die "could not read the image of serving container ${id}; refusing to build over it"
    if ! problem="$(docker image inspect --format '{{.Id}}' "$image" 2>&1)"; then
      [[ "$problem" == *"No such image"* ]] \
        || die "could not look up ${image}, which container ${id} runs; refusing to build over it: ${problem}"
      # An update must still go through: it is what ends this.
      warn "Docker no longer has ${image}, which container ${id} runs: its sandbox network check will fail and stop the running sandboxes"
      continue
    fi
    docker tag "$image" "${COMPOSE_PROJECT}-serving:${image#sha256:}" \
      || die "could not keep ${image}, which container ${id} runs; refusing to build over it"
  done <<< "$ids_text"
}

# Holds the sandbox image that the build below takes the name of, for the same
# reason: until `activate` this host starts each new chat from the image it read
# when it started. A chat is pinned to `<repository>@sha256:...`, which Docker finds
# only while a name in that same repository is left. The image goes by its current
# name, so an update that is run again also holds what the failed one built.
keep_serving_sandbox_image() {
  local image id repository="$SANDBOX_IMAGE"
  if ! image="$(docker image inspect --format '{{.Id}}' "$SANDBOX_IMAGE" 2>&1)"; then
    # A new host has none yet.
    [[ "$image" == *"No such image"* ]] && return 0
    die "could not look up the sandbox image ${SANDBOX_IMAGE}; refusing to build over it: ${image}"
  fi
  # A colon before the last slash is a registry's port.
  [[ "${repository##*/}" != *:* ]] || repository="${repository%:*}"
  id="${image#sha256:}"
  docker tag "$image" "${repository}:${COMPOSE_PROJECT}-serving-${id:0:12}" \
    || die "could not keep the sandbox image ${SANDBOX_IMAGE}; refusing to build over it"
}

# Gives back what the two functions above held, for an earlier update that failed
# too. Docker refuses to remove the last name of an image that a container uses, so
# the sandbox image of a chat that is still here stays until an update after the
# chat's container is gone.
release_serving_images() {
  local names_text name problem
  names_text="$(docker image ls --format '{{.Repository}}:{{.Tag}}')" || names_text=""
  while read -r name; do
    case "$name" in
      "${COMPOSE_PROJECT}-serving:"*) ;;
      *":${COMPOSE_PROJECT}-serving-"*) ;;
      *) continue ;;
    esac
    if ! problem="$(docker image rm "$name" 2>&1 >/dev/null)"; then
      if [[ "$problem" == *"is using its referenced image"* ]]; then
        log "keeping ${name}: a sandbox still uses it"
      else
        warn "could not remove ${name}; the next update tries again: ${problem}"
      fi
    fi
  done <<< "$names_text"
}

# Everything a rollout does while the generation it replaces is still serving,
# so a deployer can put something between the two halves.
cmd_prepare() {
  if [[ $# -gt 0 ]]; then
    die "'prepare' takes no arguments"
  fi
  command -v docker >/dev/null || die "docker is not installed on this host"
  docker info >/dev/null 2>&1 || die "the Docker daemon is not running (or not accessible)"
  require_env
  validate_retained_config
  # The authoritative guest-kernel probe needs the just-built image and follows
  # it.
  require_kata_host

  resolve_host_identity

  if [[ "$AGENT_DEPLOY_MODE" == "artifacts" ]]; then
    log "pulling sandbox image (${SANDBOX_IMAGE})"
    docker pull "$SANDBOX_IMAGE"
  elif [[ "${SANDBOX_IMAGE_PULL:-false}" == "true" ]]; then
    pull_published_sandbox_image
  else
    keep_serving_sandbox_image
    log "building the sandbox image (${SANDBOX_IMAGE})"
    # Buildx otherwise attaches an attestation that changes on every build. With
    # the containerd image store that moves the image's identity, so an
    # unchanged rebuild replaces every container and the `sandbox_image_digest`
    # a retained group recorded stops resolving. Only this flag prevents it:
    # `docker compose build` ignores the compose file's `build.provenance`.
    docker build --provenance=false \
      -f deploy/sandbox/Dockerfile.agent-sandbox -t "$SANDBOX_IMAGE" .
  fi

  kata_smoke_test

  # Before the marker is invalidated, so a failed build never pauses the queue.
  if [[ "$AGENT_DEPLOY_MODE" == "artifacts" ]]; then
    log "pulling host release images"
    compose pull
  else
    keep_serving_images
    log "building host services"
    AGENT_SANDBOX_IMAGE="$SANDBOX_IMAGE" \
      compose build --provenance=false
  fi
  check_candidate
}

# Resolve every process before stopping any, then let each finish its own
# shutdown: the sandbox manager stops every group and finishes a checkpoint it has
# begun, which no Compose grace period bounds.
drain_runners_then_sandbox_manager() {
  local runner_ids_text sandbox_manager_ids_text
  local -a runner_ids=()
  local -a sandbox_manager_ids=()
  if ! runner_ids_text="$(compose ps -q runner)"; then
    die "could not resolve the existing runner containers; refusing to stop the stack"
  fi
  if ! sandbox_manager_ids_text="$(compose ps -q sandbox-manager)"; then
    die "could not resolve the existing sandbox-manager containers; refusing to stop the stack"
  fi
  if [[ -n "$runner_ids_text" ]]; then
    mapfile -t runner_ids <<< "$runner_ids_text"
  fi
  if [[ -n "$sandbox_manager_ids_text" ]]; then
    mapfile -t sandbox_manager_ids <<< "$sandbox_manager_ids_text"
  fi
  if (( ${#runner_ids[@]} > 0 )); then
    # SIGTERM is a drain, which waits for every child turn, so it must never
    # become SIGKILL.
    log "draining existing runners without a forced-kill deadline"
    docker stop --time=-1 "${runner_ids[@]}"
  fi
  if (( ${#sandbox_manager_ids[@]} > 0 )); then
    # Runners go first, because active turns still use the sandbox manager.
    log "draining the existing sandbox manager without a forced-kill deadline"
    docker stop --time=-1 "${sandbox_manager_ids[@]}"
  fi
}

# Assumes `prepare` has run in this deployment root for the same release.
cmd_activate() {
  if [[ $# -gt 0 ]]; then
    die "'activate' takes no arguments"
  fi
  resolve_host_identity
  prepare_shared_live_marker
  # Before `up`: a container that starts before the checks finish then reports
  # `unverified`, not the previous deployment's reading.
  prepare_storage_verdict
  drain_runners_then_sandbox_manager

  log "starting the deployment's scoped tunnels, sandbox manager, and runner"
  # A renamed service otherwise leaves its old container running, and two sets
  # of runners would claim from one host.
  AGENT_SANDBOX_IMAGE="$SANDBOX_IMAGE" \
    compose up -d --no-build --remove-orphans

  # In a subshell, because `die` exits and the logs below explain a failed
  # probe.
  local readiness_wait probe_ok=0
  readiness_wait="$(env_or_dotenv SHARED_READY_TIMEOUT 900)"
  [[ "$readiness_wait" =~ ^[1-9][0-9]*$ ]] \
    || die "SHARED_READY_TIMEOUT must be a positive integer (got '$readiness_wait')"
  ( cmd_check "$readiness_wait" ) || probe_ok=$?
  compose logs --tail 20 runner
  if [[ "$probe_ok" -ne 0 ]]; then
    die "the containers started but the deployment readiness check failed (see
     the probe output above). Fix the reported tunnel, sandbox manager, retained-storage
     or shared-live attestation error, then re-run 'check'."
  fi
  # Not before the check: until it passes, someone may put the old images back.
  release_serving_images
  if [[ "${DEFER_SHARED_READY_MARKER:-0}" != "1" ]]; then
    printf '%s\n' "${AGENT_DEPLOYMENT_SHA}" > .deployed-sha \
      || die "could not record shared-live target ${AGENT_DEPLOYMENT_SHA} in .deployed-sha"
    complete_shared_live_marker
  fi
  log "done. 'deploy/host/sandbox_host.sh status' shows the live tail."
}

cmd_up() {
  if [[ $# -gt 0 ]]; then
    die "'up' takes no arguments: this host takes its concurrency limit from the admin Servers page, and AGENT_HOST_SLOTS in .env is only the default it starts with"
  fi
  cmd_prepare
  cmd_activate
}

cmd_check() {
  local wait_seconds="${1:-0}"
  [[ "$wait_seconds" =~ ^[0-9]+$ ]] \
    || die "host readiness wait must be a non-negative integer (got '$wait_seconds')"
  local deadline=$((SECONDS + wait_seconds))
  # A positive wait is a rollout's fence; `check` on its own has none.
  local fenced=0
  if (( wait_seconds > 0 )); then fenced=1; fi
  validate_retained_config
  # From the relay network, where a group's MCP relay is found: reaching it from
  # this host's shell proves nothing about a sandbox.
  local network="$RELAY_NETWORK"
  local url
  url="http://${MCP_HOSTNAME}:${MCP_TUNNEL_PORT}/healthz"
  log "probing ${url} from the ${network} network"
  probe_sandbox_relay "$network" "$url" "MCP-only relay" "$deadline" \
    "Check the mcp-tunnel SSH key, forward, and the control plane's MCP-only listener on port 8001." "mcp-tunnel"

  check_shared_live_stack "$deadline" "$fenced"
}

cmd_status() {
  compose ps
  printf '\n'
  local services=(mcp-tunnel model-tunnel control-plane-tunnel archive-relay sandbox-manager runner)
  compose logs --tail 20 "${services[@]}"
}

cmd_down() {
  if [[ $# -gt 0 ]]; then
    die "'down' takes no arguments"
  fi
  drain_runners_then_sandbox_manager
  compose down
  log "stopped after runners settled and the sandbox manager finished cleanup."
}

cmd_mark_ready() {
  complete_shared_live_marker "${1:-}"
}

case "${1:-}" in
  up) shift; cmd_up "$@" ;;
  prepare) shift; cmd_prepare "$@" ;;
  activate) shift; cmd_activate "$@" ;;
  preflight) cmd_preflight ;;
  check) cmd_check 0 ;;
  status) cmd_status ;;
  down) shift; cmd_down "$@" ;;
  mark-ready) shift; cmd_mark_ready "$@" ;;
  *) die "usage: $0 {up|prepare|activate|preflight|check|status|down|mark-ready SHA}" ;;
esac
