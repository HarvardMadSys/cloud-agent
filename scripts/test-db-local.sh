#!/usr/bin/env bash
# Run the database tests against one long-lived local PostgreSQL.
#
#   scripts/test-db-local.sh run [pytest args...]  fresh databases, then the dbtest tier
#   scripts/test-db-local.sh env                   fresh databases, then print the TEST_DB_* exports
#   scripts/test-db-local.sh reset                 drop this checkout's databases
#   scripts/test-db-local.sh clean                 drop databases of checkouts that no longer exist
#   scripts/test-db-local.sh up | down
#
# One container per machine, shared by every checkout, with its data in memory
# and fsync off. Each checkout gets its own databases, named from its path, so
# worktrees on different migration heads never share tables. Every run starts
# from empty databases, and two runs on the same ones take turns.
#
# Settings (environment):
#   TEST_DB_LOCAL_CONTAINER  container name   (cloud-agent-test-postgres)
#   TEST_DB_LOCAL_PORT       host port        (54339, bound to 127.0.0.1)
#   TEST_DB_LOCAL_IMAGE      image            (postgres:15, as CI)
#   TEST_DB_WORKERS          xdist workers    (min(nproc, 12))
#   TEST_DB_LOCAL_NAME       database name    (derived from the checkout path)
# TEST_DB_NAME is not one: after `eval "$(... env)"` it is still set in a shell
# that moves on to another worktree.

set -euo pipefail

CONTAINER="${TEST_DB_LOCAL_CONTAINER:-cloud-agent-test-postgres}"
PORT="${TEST_DB_LOCAL_PORT:-54339}"
IMAGE="${TEST_DB_LOCAL_IMAGE:-postgres:15}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
UV_RUN="${UV_RUN:-uv run}"
# Marks a database this script created, and names the checkout that owns it.
OWNER_PREFIX="test-db-local owner: "

die() {
  echo "test-db-local: $*" >&2
  exit 1
}

usage() {
  sed -n '2,8p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

workers() {
  local count
  if [ -n "${TEST_DB_WORKERS:-}" ]; then
    count="${TEST_DB_WORKERS}"
  else
    count="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN)"
    # Measured on 20 CPUs: 142s with 4 workers, 94s with 8, 71s with 12 and
    # 76s with 16. Past twelve the run is bound by the shared server.
    count=$((count < 12 ? count : 12))
  fi
  [[ "${count}" =~ ^[1-9][0-9]*$ ]] || die "TEST_DB_WORKERS must be a positive whole number"
  echo "${count}"
}

database_name() {
  local name
  if [ -n "${TEST_DB_LOCAL_NAME:-}" ]; then
    name="${TEST_DB_LOCAL_NAME}"
  else
    name="ca_$(printf '%s' "${ROOT}" | sha1sum | cut -c1-10)_test_db"
  fi
  # The fixtures' own rule: this script drops databases by this name.
  if ! [[ "${name}" =~ ^[a-z0-9_]+$ && "${name}" == *_test_* ]]; then
    die "database name '${name}' must be lower-case letters, digits and underscores and contain _test_"
  fi
  # "<name>_gw<digits>" is a worker's database, possibly another checkout's.
  if [[ "${name}" =~ _gw[0-9]+$ ]]; then
    die "database name '${name}' must not end in _gw<digits>, which names a worker's database"
  fi
  echo "${name}"
}

export_env() {
  export TEST_DB_HOST=127.0.0.1
  export TEST_DB_PORT="${PORT}"
  export TEST_DB_USER=postgres
  export TEST_DB_PASSWORD=postgres
  TEST_DB_NAME="$(database_name)" || exit 1
  export TEST_DB_NAME
}

up() {
  command -v docker >/dev/null || die "docker is not installed"
  # Several agents may start at once: the loser of the `docker run` race retries
  # until the winner's container shows up.
  local state attempt
  for attempt in $(seq 1 20); do
    state="$(docker container inspect --format '{{.State.Status}}' "${CONTAINER}" 2>/dev/null || true)"
    case "${state}" in
      running) break ;;
      "")
        docker run --detach --name "${CONTAINER}" \
          --restart unless-stopped \
          --publish "127.0.0.1:${PORT}:5432" \
          --env POSTGRES_PASSWORD=postgres \
          --tmpfs /var/lib/postgresql/data:rw,size=4g \
          --label org.hybridinference.cloud-agent.role=test-database \
          "${IMAGE}" \
          -c fsync=off -c synchronous_commit=off -c full_page_writes=off \
          -c max_connections=500 -c shared_buffers=512MB >/dev/null 2>&1 && break
        ;;
      restarting) ;;
      # `created` too: a container whose port was taken stays in that state.
      *) docker start "${CONTAINER}" >/dev/null 2>&1 && break ;;
    esac
    sleep 0.5
  done
  state="$(docker container inspect --format '{{.State.Status}}' "${CONTAINER}" 2>/dev/null || true)"
  [ "${state}" = running ] ||
    die "could not start ${CONTAINER} (is port ${PORT} free? set TEST_DB_LOCAL_PORT)"
  # Over TCP: the image first runs a temporary server on the socket only.
  local _
  for _ in $(seq 1 60); do
    if docker exec "${CONTAINER}" pg_isready -q -h 127.0.0.1 -U postgres 2>/dev/null; then
      return
    fi
    sleep 0.5
  done
  die "${CONTAINER} did not become ready; see: docker logs ${CONTAINER}"
}

psql_in() {
  docker exec -i "${CONTAINER}" psql -U postgres -d postgres -qAtX -v ON_ERROR_STOP=1 "$@"
}

# Hold an advisory lock on this database until the script exits or the next
# call. A psql session reading from this shell (fd 7) owns it, so it ends with
# the shell and no lock file goes stale. FIFOs, because macOS's bash 3.2 lacks
# `coproc`.
# With "try", return 1 when another run holds it instead of waiting.
lock_database() {
  local dir key got
  dir="$(mktemp -d)"
  mkfifo "${dir}/in" "${dir}/out"
  docker exec -i "${CONTAINER}" psql -U postgres -d postgres -qAtX <"${dir}/in" >"${dir}/out" &
  exec 7>"${dir}/in" 8<"${dir}/out"
  rm -rf "${dir}"
  key="hashtext('test-db-local:${TEST_DB_NAME}')"
  echo "SELECT pg_try_advisory_lock(${key});" >&7
  read -r got <&8 || die "could not reach ${CONTAINER} to lock ${TEST_DB_NAME}"
  if [ "${got}" != "t" ]; then
    [ "${1:-}" = try ] && return 1
    echo "test-db-local: another run is using ${TEST_DB_NAME}; waiting for it to finish" >&2
    echo "SELECT 'locked' FROM pg_advisory_lock(${key}) AS taken;" >&7
    read -r got <&8 || die "lost ${CONTAINER} while waiting for ${TEST_DB_NAME}"
  fi
}

# The name and "<name>_gw<digits>", matched literally.
OWNED="datname = :'name' OR (starts_with(datname, :'name' || '_gw') \
  AND substr(datname, length(:'name') + 4) ~ '^[0-9]+$')"

# What marks a database as this checkout's.
mark() {
  printf '%s%s' "${OWNER_PREFIX}" "$1"
}

# With a mark, drop only those still carrying it: `clean` read it before taking
# the lock, and a new checkout may have taken one over since.
drop_databases() {
  psql_in -v name="${TEST_DB_NAME}" -v mark="${1:-}" <<SQL
SELECT format('DROP DATABASE %I WITH (FORCE)', datname) FROM pg_database
WHERE (${OWNED})
  AND (:'mark' = '' OR shobj_description(oid, 'pg_database') = :'mark')
\gexec
SQL
}

# Refuse unless every database the drop would remove is this checkout's or was
# left by one that no longer exists, each worker's included.
check_owner() {
  local rows name comment owner
  # Read in full first: inside `done < <(...)` a failed query would look like no
  # database, and the drop would go ahead.
  rows="$(
    psql_in -F $'\t' -v name="${TEST_DB_NAME}" <<SQL
SELECT datname, coalesce(shobj_description(oid, 'pg_database'), '')
FROM pg_database WHERE ${OWNED} ORDER BY datname
SQL
  )" || die "could not read who owns ${TEST_DB_NAME}'s databases; dropping nothing"
  while IFS=$'\t' read -r name comment; do
    [ -n "${name}" ] || continue
    case "${comment}" in
      "${OWNER_PREFIX}"*)
        owner="${comment#"${OWNER_PREFIX}"}"
        if [ "${owner}" != "${ROOT}" ] && [ -d "${owner}" ]; then
          echo "test-db-local: ${name} belongs to ${owner}, which still exists" >&2
          exit 2
        fi
        ;;
      *)
        echo "test-db-local: ${name} exists and was not made by this script; refusing to drop it" >&2
        exit 2
        ;;
    esac
  done <<<"${rows}"
}

# The base database, which some tests use directly, and one per xdist worker.
fresh_databases() {
  local count index
  count="$(workers)"
  check_owner
  drop_databases
  local names=("${TEST_DB_NAME}") owner
  for ((index = 0; index < count; index++)); do
    names+=("${TEST_DB_NAME}_gw${index}")
  done
  owner="$(mark "${ROOT}")"
  for name in "${names[@]}"; do
    printf 'CREATE DATABASE %s;\n' "${name}"
    printf "COMMENT ON DATABASE %s IS '%s';\n" "${name}" "${owner//\'/\'\'}"
  done | psql_in >/dev/null
}

# The fixtures skip when they cannot reach their database, so a green pytest
# does not prove the tier ran.
check_tier_ran() {
  ${UV_RUN} python scripts/ci_tests_ran.py --running-skips-only "$1"
}

cmd="${1:-run}"
[ $# -gt 0 ] && shift
cd "${ROOT}"
# CI's umask and the repository's CLI pins, not an enclosing agent's.
umask 022
unset CODEX_VERSION

case "${cmd}" in
  run)
    export_env
    up
    lock_database
    fresh_databases
    report="$(mktemp)"
    # Or extra arguments would also collect the live external tests. A later -m
    # replaces it.
    set -- -m "dbtest and not external" "$@"
    # Not exec: this shell keeps the lock's session open until pytest is done.
    status=0
    ${UV_RUN} pytest -n "$(workers)" --dist loadfile -q \
      --junitxml="${report}" "$@" || status=$?
    if [ "${status}" -eq 0 ]; then
      check_tier_ran "${report}" || status=$?
    fi
    rm -f "${report}"
    exit "${status}"
    ;;
  env)
    # Locked while creating the databases only: the caller's pytest runs later.
    export_env
    up
    lock_database
    fresh_databases
    for name in TEST_DB_HOST TEST_DB_PORT TEST_DB_USER TEST_DB_PASSWORD TEST_DB_NAME; do
      printf 'export %s=%q\n' "${name}" "${!name}"
    done
    ;;
  up)
    up
    echo "${CONTAINER} ready on 127.0.0.1:${PORT}"
    ;;
  down)
    # Discards every checkout's databases and fails any run in progress.
    docker rm --force "${CONTAINER}" >/dev/null 2>&1 || true
    echo "${CONTAINER} removed"
    ;;
  reset)
    export_env
    up
    lock_database
    check_owner
    drop_databases
    echo "dropped ${TEST_DB_NAME} and its worker copies"
    ;;
  clean)
    up
    # Only databases this script marked, whose checkout is gone. Each set is
    # dropped under the lock a run of it holds, and only while it still carries
    # the mark read here.
    marked="$(
      psql_in -F $'\t' -v prefix="${OWNER_PREFIX}" <<'SQL'
SELECT DISTINCT regexp_replace(datname, '_gw[0-9]+$', ''),
       substr(shobj_description(oid, 'pg_database'), length(:'prefix') + 1)
FROM pg_database WHERE starts_with(shobj_description(oid, 'pg_database'), :'prefix')
ORDER BY 1
SQL
    )" || die "could not list the marked databases; dropping nothing"
    stale=()
    while IFS=$'\t' read -r name owner; do
      [ -n "${name}" ] || continue
      [ -d "${owner}" ] || stale+=("${name}"$'\t'"${owner}")
    done <<<"${marked}"
    for entry in ${stale[@]+"${stale[@]}"}; do
      TEST_DB_NAME="${entry%%$'\t'*}"
      owner="${entry#*$'\t'}"
      if ! lock_database try; then
        echo "kept ${TEST_DB_NAME} (a run is using it)"
        continue
      fi
      # Under the lock: a checkout restored at that path keeps its databases.
      if [ -d "${owner}" ]; then
        echo "kept ${TEST_DB_NAME} (its checkout ${owner} exists again)"
        continue
      fi
      drop_databases "$(mark "${owner}")"
      echo "dropped ${TEST_DB_NAME} (its checkout ${owner} is gone)"
    done
    ;;
  -h | --help | help)
    usage
    ;;
  *)
    usage >&2
    die "unknown command '${cmd}'"
    ;;
esac
