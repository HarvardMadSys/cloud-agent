#!/usr/bin/env bash
#
# Provision a machine of the shared self-hosted CI fleet (`chameleon` runners).
#
# Why this exists: the organization's runners carry one label, `chameleon`,
# and take jobs from this repository and two others of the organization.
# GitHub gives a job to any idle runner that carries the labels it asks
# for, so every machine must carry everything any of those jobs needs
# from its host. A job cannot install what is missing: the runner accounts have
# no sudo, and a machine outlives its jobs and is shared with the other
# repositories' CI. A machine that lacks something fails whichever job lands on
# it. In December 2026, "Candidate on real Kata" failed on the six runners
# without the Kata shim, and the sandbox builds on three runners filled their
# disks.
#
# Usage, on each runner machine, from a checkout of this repository:
#
#   sudo deploy/ci-runner/provision.sh [--runner-user USER]...  # install (idempotent)
#   deploy/ci-runner/provision.sh --check [--min-free-gib N]    # report only, never changes the host
#
# The install never restarts Docker or a runner, so it is safe while jobs run.
# It ends with the same report as --check, and exits non-zero while anything is
# still missing. It installs:
#
#   * the tools jobs run on the host: git, make, curl, jq, zstd, unzip, gh,
#     python3, a C toolchain, the ssh client and GnuPG;
#   * Chromium's runtime libraries and fonts, which Playwright installs with
#     sudo on a hosted VM and so cannot install here;
#   * Docker with the buildx and compose plugins, from Ubuntu's archive, or
#     Docker's own packages where Docker CE is already installed;
#   * the vhost modules a Kata VM needs, and Kata itself through
#     deploy/host/setup_kata_runtime.sh, at the version that script pins;
#   * membership of the `docker` group, which makes an account root here, for
#     the runner accounts the operator vouched for and no other: every
#     --runner-user, and the User= of every runner service `svc.sh install`
#     created (a runner picks the group up when it next restarts). A runner
#     directory found under /home is no such evidence, since any account can
#     make one: the report names its owner if that account lacks the group, to
#     be passed with --runner-user if it really runs a runner;
#   * the job-started hook deploy/ci-runner/job-started.sh, root's alone at
#     /usr/local/libexec/ci-runner/job-started.sh, named as
#     ACTIONS_RUNNER_HOOK_JOB_STARTED in the .env of every runner it finds
#     (a runner reads its .env when it next restarts). Root never writes
#     through a path another account can change: in a runner directory that
#     account controls, the .env is rewritten as that account (setpriv). The
#     hook refuses every job for a pull request from another repository: the
#     docker group makes a job root here, and until the organization's runner
#     groups keep fork pull requests off this fleet (issue #464), nothing else
#     does.
#
# Deliberately left alone: Node, Python versions and uv come from the setup
# actions into each runner's own tool cache, and one of the other repositories
# refuses a tool cache shared between runners, so nothing here sets
# RUNNER_TOOL_CACHE. Disk is not something a script can add: the report shows
# each filesystem's free space and what Docker holds, and fails below the
# minimum.
#
# Override, optional:
#   CI_RUNNER_ROOT  root the host's files are read from and written to
#                   (default /); the tests point it at a temporary tree

set -Eeuo pipefail

ROOT="${CI_RUNNER_ROOT:-/}"
ROOT="${ROOT%/}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KATA_SETUP="${SCRIPT_DIR%/*}/host/setup_kata_runtime.sh"

# The free space the report holds each filesystem to (--min-free-gib changes
# it). A sandbox image build keeps up to 20 GB of builder cache beside the image
# it loads, and the Kata check then builds the sandbox and runner images again
# on the daemon's own builder.
MIN_FREE_GIB=40

# Docker resolves the `--runtime io.containerd.kata.v2` the Kata check passes
# to the shim on its PATH from 22.06 on; 23.0 is the first stable release.
MIN_DOCKER_MAJOR=23

# What jobs run on the host, by the evidence in each repository's workflows:
#   git, openssh-client    actions/checkout; cloud-agent's two-node Host move test
#   make                   `make docs-verify`, `make test-db`, `make rag-ingest`
#   python3, python3-venv  stdlib scripts run before any setup action, the Kata
#                          installer's lock helper, and the job-started hook
#   build-essential, pkg-config  a dependency that resolves to an sdist is
#                          compiled on the runner
#   curl, ca-certificates, gnupg  downloads, and Codecov's uploader signature
#   jq, unzip, xz-utils, zstd, tar, gzip  archives the setup actions and the
#                          Kata release unpack
#   gh                     another repository's publication prechecks (`gh api`)
BASE_PACKAGES=(
  ca-certificates curl gnupg git openssh-client make python3 python3-venv
  build-essential pkg-config jq unzip xz-utils zstd tar gzip gh
)
# The commands the report looks for, one per need above.
BASE_COMMANDS=(git ssh make python3 gcc pkg-config curl gpg jq unzip xz zstd tar gh)

# What `playwright install --with-deps chromium` installs on a hosted VM:
# cloud-agent's browser regressions need it, and "only disposable hosted
# runners may install OS packages". Ubuntu 24.04 renamed several of these with
# a t64 suffix; `package_name` picks whichever this release has.
CHROMIUM_PACKAGES=(
  libasound2 libatk-bridge2.0-0 libatk1.0-0 libatspi2.0-0 libcairo2 libcups2
  libdbus-1-3 libdrm2 libgbm1 libglib2.0-0 libnspr4 libnss3 libpango-1.0-0
  libwayland-client0 libx11-6 libxcb1 libxcomposite1 libxdamage1 libxext6
  libxfixes3 libxkbcommon0 libxrandr2
  xvfb fonts-noto-color-emoji fonts-unifont libfontconfig1 libfreetype6
  xfonts-cyrillic xfonts-scalable fonts-liberation fonts-ipafont-gothic
  fonts-wqy-zenhei fonts-tlwg-loma-otf fonts-freefont-ttf
)

# vhost_vsock carries the Kata runtime's channel to the agent in its VM, and
# vhost_net the VM's network. Loading them now, and at every boot, turns a
# missing module into an install error rather than a failed CI job.
KATA_MODULES=(vhost_vsock vhost_net)
MODULES_FILE="${ROOT}/etc/modules-load.d/ci-runner-kata.conf"
KVM_DEVICE="${ROOT}/dev/kvm"
VSOCK_DEVICE="${ROOT}/dev/vhost-vsock"

# The job-started hook: its source here, where the install puts it, and the
# .env setting that names it to a runner. Outside every runner's directory, as
# GitHub asks, and root's alone, so no job can change it.
HOOK_SOURCE="${SCRIPT_DIR}/job-started.sh"
HOOK_PATH=/usr/local/libexec/ci-runner/job-started.sh
HOOK_FILE="${ROOT}${HOOK_PATH}"
HOOK_SETTING=ACTIONS_RUNNER_HOOK_JOB_STARTED

RUNNER_USERS=()
PROBLEMS=()

log() { printf '[ci-runner] %s\n' "$*"; }
warn() { printf '[ci-runner] WARNING: %s\n' "$*" >&2; }
die() {
  printf '[ci-runner] ERROR: %s\n' "$*" >&2
  exit 1
}
problem() {
  PROBLEMS+=("$*")
  printf '[ci-runner] PROBLEM: %s\n' "$*"
}

# ── Host ─────────────────────────────────────────────────────────────────

# One field of os-release, read rather than sourced: nothing of the host runs.
os_field() {
  local file="${ROOT}/etc/os-release"
  [[ -r "$file" ]] || return 1
  awk -v key="$1" '
    index($0, key "=") == 1 {
      value = substr($0, length(key) + 2)
      gsub(/^["\047]|["\047]$/, "", value)
      print value
      found = 1
    }
    END { exit(found ? 0 : 1) }
  ' "$file"
}

# Ubuntu 22.04 or later on x86_64: the fleet's label is X64, the Kata pin is
# the amd64 build, and the package names below are Ubuntu's.
host_problem() {
  local id version
  [[ "$(uname -s)" == "Linux" ]] || {
    printf 'this is %s, not Linux' "$(uname -s)"
    return
  }
  [[ "$(uname -m)" == "x86_64" ]] || {
    printf 'this machine is %s; the fleet and its Kata pin are x86_64' "$(uname -m)"
    return
  }
  id="$(os_field ID || true)"
  version="$(os_field VERSION_ID || true)"
  [[ "$id" == "ubuntu" ]] || {
    printf 'this is %s, not Ubuntu' "${id:-an unknown system}"
    return
  }
  [[ "${version%%.*}" =~ ^[0-9]+$ ]] && ((${version%%.*} >= 22)) || {
    printf 'this is Ubuntu %s; the fleet needs 22.04 or later' "${version:-unknown}"
    return
  }
}

# The package's name on this release: the t64 rename where it exists.
package_name() {
  if apt-cache show "${1}t64" >/dev/null 2>&1; then
    printf '%st64' "$1"
  else
    printf '%s' "$1"
  fi
}

package_installed() {
  [[ "$(dpkg-query -s "$1" 2>/dev/null || true)" == *"Status: install ok installed"* ]]
}

# Where this machine's Docker came from, which decides where its plugins come
# from: Ubuntu's docker.io and Docker's docker-ce ship conflicting plugin files.
docker_source() {
  if package_installed docker-ce; then
    printf 'docker-ce'
  elif package_installed docker.io; then
    printf 'docker.io'
  elif command -v docker >/dev/null; then
    printf 'other'
  else
    printf 'none'
  fi
}

# Runner accounts the operator vouched for, the only ones granted the docker
# group: every --runner-user, and the account of every service `svc.sh install`
# created, which took root to create. Root reaches Docker without the group.
runner_users() {
  local unit user
  {
    printf '%s\n' "${RUNNER_USERS[@]}"
    if command -v systemctl >/dev/null; then
      while read -r unit _; do
        user="$(systemctl show -p User --value "$unit" 2>/dev/null || true)"
        printf '%s\n' "${user:-root}"
      done < <(systemctl list-units --type=service --all --plain --no-legend 'actions.runner.*' 2>/dev/null || true)
    fi
  } | awk 'NF && $0 != "root" && !seen[$0]++'
}

# The owners of the runner directories under /home that no account above
# accounts for. Any account can make such a directory, so the report names
# these and the install never grants them anything.
found_runner_owners() {
  local marker
  for marker in "${ROOT}"/home/*/actions-runner*/.runner "${ROOT}"/home/*/*/actions-runner*/.runner; do
    if [[ -e "$marker" ]]; then
      stat -c %U "$(dirname "$marker")" || true
    fi
  done | NAMED="$(runner_users)" awk '
    BEGIN { n = split(ENVIRON["NAMED"], list, "\n"); for (i = 1; i <= n; i++) seen[list[i]] = 1 }
    NF && $0 != "root" && !seen[$0]++
  '
}

in_docker_group() {
  [[ " $(id -nG "$1") " == *" docker "* ]]
}

# Runner directories, each with the .env its runner reads when it starts: the
# working directory of every runner service, and every configured runner (a
# directory with a .runner file) under /home or in a --runner-user's home.
# Root's runners count here: the hook matters most there.
runner_dirs() {
  local unit dir user home marker
  {
    if command -v systemctl >/dev/null; then
      while read -r unit _; do
        dir="$(systemctl show -p WorkingDirectory --value "$unit" 2>/dev/null || true)"
        if [[ -n "$dir" && -d "${ROOT}${dir}" ]]; then
          printf '%s\n' "${ROOT}${dir%/}"
        fi
      done < <(systemctl list-units --type=service --all --plain --no-legend 'actions.runner.*' 2>/dev/null || true)
    fi
    for user in "${RUNNER_USERS[@]}"; do
      home="$(getent passwd "$user" 2>/dev/null | cut -d: -f6 || true)"
      [[ -n "$home" ]] || continue
      for marker in "${ROOT}${home}"/actions-runner*/.runner "${ROOT}${home}"/*/actions-runner*/.runner; do
        if [[ -e "$marker" ]]; then
          dirname "$marker"
        fi
      done
    done
    for marker in "${ROOT}"/home/*/actions-runner*/.runner "${ROOT}"/home/*/*/actions-runner*/.runner; do
      if [[ -e "$marker" ]]; then
        dirname "$marker"
      fi
    done
  } | awk 'NF && !seen[$0]++'
}

# The hook a runner's .env names, as the runner reads it: it sets each line's
# variable in turn, named by the text before the line's first `=` and not
# trimmed, so the last line for the hook wins, and an empty value unsets it.
hook_setting() {
  [[ -f "$1" ]] || return 0
  awk -v name="$HOOK_SETTING" '
    { split_at = index($0, "=") }
    split_at > 1 && substr($0, 1, split_at - 1) == name { value = substr($0, split_at + 1) }
    END { print value }
  ' "$1"
}

# Owned by root, and writable by no one else.
root_only() {
  [[ "$(stat -c %U "$1" 2>/dev/null)" == root ]] &&
    [[ -z "$(find "$1" -maxdepth 0 -perm /022 2>/dev/null)" ]]
}

# The one account that controls what the path to directory $1 leads to, the
# account a write into it must run as: root when every directory on the path,
# from / down, is root's alone; otherwise the one other account that owns
# directories on it, the rest being root's alone. Fails, printing nothing, on
# a symlink, a `.` or `..`, a directory others may write to that root owns, or
# directories of two accounts: no single account could write there safely.
path_account() {
  local rest="${1#"$ROOT"}" dirs=("${ROOT:-/}") path="$ROOT" part parts owner account=root
  [[ "$rest" == /* ]] || return 1
  IFS=/ read -r -a parts <<<"$rest"
  for part in "${parts[@]}"; do
    [[ -n "$part" ]] || continue
    [[ "$part" != . && "$part" != .. ]] || return 1
    path+="/${part}"
    dirs+=("$path")
  done
  for path in "${dirs[@]}"; do
    [[ ! -L "$path" && -d "$path" ]] || return 1
    owner="$(stat -c %U "$path" 2>/dev/null)" || return 1
    if [[ "$owner" == root ]]; then
      [[ -z "$(find "$path" -maxdepth 0 -perm /022 2>/dev/null)" ]] || return 1
    elif [[ "$account" == root ]]; then
      account="$owner"
    elif [[ "$owner" != "$account" ]]; then
      return 1
    fi
  done
  printf '%s' "$account"
}

# ── Install ──────────────────────────────────────────────────────────────

install_packages() {
  local packages=("${BASE_PACKAGES[@]}") name
  for name in "${CHROMIUM_PACKAGES[@]}"; do
    packages+=("$(package_name "$name")")
  done
  log "installing ${#packages[@]} packages: the job tools and Chromium's runtime libraries"
  apt-get install -y -q --no-install-recommends "${packages[@]}"
}

install_docker() {
  local source
  source="$(docker_source)"
  case "$source" in
    none)
      log "installing Docker with the buildx and compose plugins from Ubuntu's archive"
      apt-get install -y -q --no-install-recommends docker.io docker-buildx docker-compose-v2
      ;;
    docker.io)
      apt-get install -y -q --no-install-recommends docker-buildx docker-compose-v2
      ;;
    docker-ce)
      # Docker CE's packages come from Docker's repository, which is
      # configured wherever docker-ce was installed from it.
      apt-get install -y -q --no-install-recommends docker-buildx-plugin docker-compose-plugin
      ;;
    other)
      warn "docker here is not from a Debian package (a snap?); its buildx and compose plugins are left to the report"
      return 0
      ;;
  esac
  # Starts a stopped daemon and enables it at boot. A running daemon is left
  # running: restarting it would kill the jobs on this machine.
  systemctl enable --now docker
}

grant_docker() {
  local user restart=()
  while read -r user; do
    [[ -n "$user" ]] || continue
    if ! id "$user" >/dev/null 2>&1; then
      warn "runner account ${user} does not exist; skipped"
      continue
    fi
    if in_docker_group "$user"; then
      continue
    fi
    usermod -aG docker "$user"
    restart+=("$user")
  done < <(runner_users)
  if ((${#restart[@]})); then
    warn "added ${restart[*]} to the docker group; restart their runners (./svc.sh stop && ./svc.sh start) once idle"
  fi
}

# A runner's .env with the hook named on its last line and every other line
# kept as it was. Fails if the .env cannot be read.
env_with_hook() {
  if [[ -f "$1" ]]; then
    awk -v name="$HOOK_SETTING" 'substr($0, 1, index($0, "=") - 1) != name' "$1" || return 1
  fi
  printf '%s=%s\n' "$HOOK_SETTING" "$HOOK_PATH"
}

# Names the hook in the .env of runner directory $1, as whichever account runs
# it, and says what it did: `irregular` (the .env is a symlink or not a regular
# file, so it was left alone), `unchanged`, or `named` and the hook the .env
# named before. Renamed into place, so the runner never reads half a file. With
# `chown` as $2, which only root in a directory root alone controls passes, the
# new .env keeps its account; otherwise the account writing it is its owner.
name_hook_in_env() {
  local runner="$1" env="$1/.env" new previous
  if [[ -L "$env" || (-e "$env" && ! -f "$env") ]]; then
    printf 'irregular\n'
    return 0
  fi
  if [[ -f "$env" ]] && env_with_hook "$env" | cmp -s - "$env"; then
    printf 'unchanged\n'
    return 0
  fi
  previous="$(hook_setting "$env")" || return 1
  new="$(mktemp "${runner}/.env.XXXXXX")" || return 1
  if ! {
    env_with_hook "$env" >"$new" &&
      if [[ -f "$env" ]]; then chmod --reference="$env" "$new"; else chmod 0644 "$new"; fi &&
      if [[ "${2:-}" == chown ]]; then
        if [[ -f "$env" ]]; then chown --reference="$env" "$new"; else chown --reference="$runner" "$new"; fi
      fi &&
      mv -fT "$new" "$env"
  }; then
    rm -f "$new"
    return 1
  fi
  printf 'named %s\n' "$previous"
}

# name_hook_in_env for runner directory $2 as account $1, the one
# path_account names. Root writes only where no other account can change what
# a path leads to: elsewhere a symlink swapped in between two of its steps
# would have root write into, and chown to that account, any file on the
# machine. So in a directory a runner account controls, that account rewrites
# its own .env, through setpriv, running nothing of root's but the code above.
name_hook_as() {
  local account="$1" runner="$2" gid
  if [[ "$account" == root ]]; then
    name_hook_in_env "$runner" chown
    return
  fi
  gid="$(getent passwd "$account" | cut -d: -f4)" || return 1
  [[ "$gid" =~ ^[0-9]+$ ]] || return 1
  # The child shell expands its own "$1": the runner directory.
  # shellcheck disable=SC2016
  (
    cd / &&
      setpriv --reuid="$account" --regid="$gid" --init-groups -- \
        env -u BASH_ENV -u ENV bash -c \
        "$(declare -p HOOK_SETTING HOOK_PATH; declare -f env_with_hook hook_setting name_hook_in_env)"'
        name_hook_in_env "$1"' name-hook-in-env "$runner" </dev/null
  )
}

install_hook() {
  local dir="${HOOK_FILE%/*}" new runner env account outcome named=()
  [[ -r "$HOOK_SOURCE" ]] || die "${HOOK_SOURCE} is missing: run this from a checkout of the repository"
  mkdir -p "$dir"
  chown root:root "$dir"
  chmod 0755 "$dir"
  if ! cmp -s "$HOOK_SOURCE" "$HOOK_FILE"; then
    # Renamed into place, so a job starting meanwhile runs one version whole.
    new="$(mktemp "${dir}/.job-started.XXXXXX")"
    cat "$HOOK_SOURCE" >"$new"
    chmod 0755 "$new"
    chown root:root "$new"
    mv -fT "$new" "$HOOK_FILE"
    log "installed the job-started hook at ${HOOK_PATH}"
  fi
  chown root:root "$HOOK_FILE"
  chmod 0755 "$HOOK_FILE"

  while read -r runner; do
    [[ -n "$runner" ]] || continue
    env="${runner}/.env"
    if ! account="$(path_account "$runner")"; then
      warn "no single account controls the path to ${runner} (a symlink, a root directory others may write to, or directories of two accounts are on it), so its .env was left alone: set ${HOOK_SETTING}=${HOOK_PATH} in it by hand"
      continue
    fi
    if [[ "$account" != root && -n "$(find "$runner" -maxdepth 0 -perm /022 2>/dev/null)" ]]; then
      warn "${runner} is writable by accounts other than ${account}, which can then replace its .env: make it ${account}'s alone (chmod go-w)"
    fi
    if ! outcome="$(name_hook_as "$account" "$runner")"; then
      warn "could not rewrite ${env} as ${account}, who controls ${runner}: set ${HOOK_SETTING}=${HOOK_PATH} in it by hand"
      continue
    fi
    case "$outcome" in
      irregular)
        warn "${env} is not a regular file, so it was left alone: set ${HOOK_SETTING}=${HOOK_PATH} in it by hand"
        ;;
      "named "*)
        named+=("$runner")
        outcome="${outcome#named }"
        if [[ -n "$outcome" && "$outcome" != "$HOOK_PATH" ]]; then
          warn "${env} named another job-started hook, ${outcome}; it now names ${HOOK_PATH}"
        fi
        ;;
    esac
  done < <(runner_dirs)
  if ((${#named[@]})); then
    warn "named the job-started hook in the .env of ${named[*]}; a runner reads its .env only when it starts, so restart them (./svc.sh stop && ./svc.sh start) once idle"
  fi
}

load_kata_modules() {
  if [[ ! -e "$KVM_DEVICE" ]]; then
    warn "no ${KVM_DEVICE}: skipping the Kata modules and runtime (the report says what to do)"
    return 0
  fi
  modprobe vhost_vsock || die "cannot load the vhost_vsock kernel module, which every Kata VM needs"
  # Without vhost_net a VM's network still works, through QEMU, only slower.
  modprobe vhost_net || warn "cannot load vhost_net; Kata VMs fall back to a slower network path"
  mkdir -p "$(dirname "$MODULES_FILE")"
  {
    printf '# Written by deploy/ci-runner/provision.sh: the modules a Kata VM needs.\n'
    printf '%s\n' "${KATA_MODULES[@]}"
  } >"$MODULES_FILE"
  log "loaded ${KATA_MODULES[*]}, and listed them in ${MODULES_FILE} for every boot"
}

install_kata() {
  [[ -e "$KVM_DEVICE" ]] || return 0
  [[ -r "$KATA_SETUP" ]] || die "${KATA_SETUP} is missing: run this from a checkout of the repository"
  bash "$KATA_SETUP"
}

cmd_install() {
  local host
  [[ "$(id -u)" == "0" ]] || die "installing needs root: re-run with sudo"
  host="$(host_problem)"
  [[ -z "$host" ]] || die "$host"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  install_packages
  install_docker
  grant_docker
  install_hook
  load_kata_modules
  install_kata
  cmd_check
}

# ── Report ───────────────────────────────────────────────────────────────

check_commands() {
  local command missing=()
  for command in "${BASE_COMMANDS[@]}"; do
    command -v "$command" >/dev/null || missing+=("$command")
  done
  if ((${#missing[@]})); then
    problem "commands jobs run: ${missing[*]}"
  else
    log "job tools: all ${#BASE_COMMANDS[@]} present"
  fi
}

check_chromium() {
  local name package missing=()
  for name in "${CHROMIUM_PACKAGES[@]}"; do
    package="$(package_name "$name")"
    package_installed "$package" || missing+=("$package")
  done
  if ((${#missing[@]})); then
    problem "Chromium runtime packages: ${missing[*]}"
  else
    log "Chromium runtime libraries: all ${#CHROMIUM_PACKAGES[@]} installed"
  fi
}

check_docker() {
  local version
  if ! command -v docker >/dev/null; then
    problem "docker is not installed"
    return
  fi
  if ! version="$(docker version -f '{{.Server.Version}}' 2>/dev/null)"; then
    problem "the Docker daemon is not reachable as $(id -un); run the report as root or as a runner account"
    return
  fi
  if [[ ! "${version%%.*}" =~ ^[0-9]+$ ]] || ((${version%%.*} < MIN_DOCKER_MAJOR)); then
    problem "Docker ${version} is too old: the Kata check needs Docker ${MIN_DOCKER_MAJOR} or later"
  else
    log "Docker ${version}"
  fi
  docker buildx version >/dev/null 2>&1 || problem "the docker buildx plugin"
  docker compose version >/dev/null 2>&1 || problem "the docker compose plugin"
}

check_kata() {
  if [[ ! -e "$KVM_DEVICE" ]]; then
    problem "${KVM_DEVICE}: this machine cannot start a Kata VM. Enable nested virtualization (VM) or VT-x/AMD-V (bare metal), or take the chameleon label off its runners"
    return
  fi
  [[ -e "$VSOCK_DEVICE" ]] || problem "${VSOCK_DEVICE}: load vhost_vsock (the install does)"
  if bash "$KATA_SETUP" --check; then
    return
  fi
  problem "Kata at the version deploy/host/setup_kata_runtime.sh pins (the install does it)"
}

check_runner_users() {
  local user found=0
  while read -r user; do
    [[ -n "$user" ]] || continue
    found=1
    if ! id "$user" >/dev/null 2>&1; then
      problem "runner account ${user} does not exist"
    elif in_docker_group "$user"; then
      log "runner account ${user} is in the docker group"
    else
      problem "runner account ${user} is not in the docker group"
    fi
  done < <(runner_users)
  # Never granted by the install: no one vouched for these accounts.
  while read -r user; do
    [[ -n "$user" ]] || continue
    found=1
    if in_docker_group "$user"; then
      problem "runner account ${user} is in the docker group but was not named: it owns a runner directory under /home, which any account can make, and an older install granted the group to any such owner. If it does run a runner, re-run the install with --runner-user ${user}; otherwise remove it with: gpasswd -d ${user} docker"
    else
      problem "runner account ${user} is not in the docker group, and was not named: it owns a runner directory under /home, which any account can make. If it does run a runner, re-run the install with --runner-user ${user}"
    fi
  done < <(found_runner_owners)
  ((found)) || warn "found no runner account; name it with --runner-user to check its docker group"
}

# Reads each runner's .env, not the running runner: one that has not restarted
# since its .env changed still runs without the hook.
check_hook() {
  local runner env value found=0
  if [[ ! -f "$HOOK_FILE" ]]; then
    problem "the job-started hook ${HOOK_PATH} is not installed (the install does it)"
  elif ! cmp -s "$HOOK_SOURCE" "$HOOK_FILE"; then
    problem "the job-started hook ${HOOK_PATH} differs from deploy/ci-runner/job-started.sh in this checkout (the install replaces it)"
  elif ! root_only "${HOOK_FILE%/*}" || ! root_only "$HOOK_FILE"; then
    problem "the job-started hook ${HOOK_PATH} or its directory is not root's alone (the install makes it so)"
  else
    log "job-started hook ${HOOK_PATH}: as in this checkout, root's alone"
  fi
  while read -r runner; do
    [[ -n "$runner" ]] || continue
    found=1
    env="${runner}/.env"
    if [[ -e "$env" && ! -r "$env" ]]; then
      problem "cannot read ${env}: run the report as root"
      continue
    fi
    value="$(hook_setting "$env")"
    if [[ "$value" == "$HOOK_PATH" ]]; then
      log "runner ${runner} names the job-started hook in its .env"
    elif [[ -z "$value" ]]; then
      problem "runner ${runner} has no job-started hook: its .env does not set ${HOOK_SETTING} (the install does)"
    else
      problem "runner ${runner} names the job-started hook ${value}, not ${HOOK_PATH} (the install replaces it)"
    fi
  done < <(runner_dirs)
  ((found)) || warn "found no runner directory; name its account with --runner-user to check its job-started hook"
}

check_disk() {
  local paths=() path mounts=" " line size free mount root
  if root="$(docker info -f '{{.DockerRootDir}}' 2>/dev/null)" && [[ -n "$root" ]]; then
    paths+=("${ROOT}${root}")
  fi
  for path in "${ROOT}/var/lib/docker" "${ROOT}/var/lib/containerd"; do
    [[ -d "$path" ]] && paths+=("$path")
  done
  while read -r path; do
    [[ -n "$path" && -d "${ROOT}${path}" ]] && paths+=("${ROOT}${path}")
  done < <({ runner_users && found_runner_owners; } | while read -r user; do getent passwd "$user" | cut -d: -f6; done)
  ((${#paths[@]})) || paths+=("${ROOT}/")
  for path in "${paths[@]}"; do
    line="$(df -P -B1G "$path" 2>/dev/null | awk 'NR == 2 { print $2, $4, $6 }')"
    read -r size free mount <<<"$line"
    [[ "$free" =~ ^[0-9]+$ ]] || continue
    [[ "$mounts" == *" ${mount} "* ]] && continue
    mounts+="${mount} "
    if ((free < MIN_FREE_GIB)); then
      problem "${mount} has ${free} GiB free of ${size}; jobs need ${MIN_FREE_GIB}. Prune Docker (below) or give the machine a larger disk"
    else
      log "${mount}: ${free} GiB free of ${size}"
    fi
  done
  if docker system df >/dev/null 2>&1; then
    log "what Docker holds:"
    docker system df
  fi
}

cmd_check() {
  local host
  host="$(host_problem)"
  if [[ -n "$host" ]]; then
    problem "$host"
  else
    log "$(os_field PRETTY_NAME || true), $(uname -m)"
  fi
  check_commands
  check_chromium
  check_docker
  check_kata
  check_runner_users
  check_hook
  check_disk
  if ((${#PROBLEMS[@]})); then
    printf '[ci-runner] NOT READY: %d problem(s) above.\n' "${#PROBLEMS[@]}" >&2
    exit 1
  fi
  log "ready: this machine can take every job of the chameleon fleet"
}

# ── Arguments ────────────────────────────────────────────────────────────

# Lines 2-60 are the header above `set -Eeuo pipefail`.
usage() { sed -n '2,60p' "$0"; }

MODE=install
while (($#)); do
  case "$1" in
    --check | check) MODE=check ;;
    --runner-user)
      [[ $# -ge 2 && -n "$2" ]] || die "--runner-user needs an account name"
      RUNNER_USERS+=("$2")
      shift
      ;;
    --min-free-gib)
      [[ $# -ge 2 && "$2" =~ ^[0-9]+$ ]] || die "--min-free-gib needs a whole number of GiB"
      MIN_FREE_GIB="$2"
      shift
      ;;
    --help | -h)
      usage
      exit 0
      ;;
    *) die "unknown argument '$1' (see --help)" ;;
  esac
  shift
done

case "$MODE" in
  install) cmd_install ;;
  check) cmd_check ;;
esac
