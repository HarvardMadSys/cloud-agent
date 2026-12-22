#!/usr/bin/env bash
#
# Install and register Kata Containers on an agent-runner host, so each sandbox
# runs in a lightweight VM with its own kernel.
#
# Usage, on the runner host:
#
#   sudo deploy/host/setup_kata_runtime.sh          # install (idempotent)
#   deploy/host/setup_kata_runtime.sh --check       # verify only, never installs
#
# Deployment calls `--check`: it must never provision a kernel-level runtime.
#
# Overrides, all optional:
#   KATA_VERSION       release to pin (default below)
#   KATA_SHA256        digest for a version this script does not know
#   KATA_EXTRACT_ROOT  filesystem root to unpack into (default /) — tests use this
#   KATA_LINK_DIR      where the shim is linked (default /usr/local/bin)
#   KATA_CONFIG_PATH   default runtime config to point at the packaged eBPF kernel
#
# Faster VM boot, off until qualified on a Kata host (#1054). The install writes
# these to one Kata drop-in beside the runtime config, and removes it when run
# without them. `--check` reads them back from that drop-in; given one of them,
# it also requires the drop-in to agree:
#   KATA_STATIC_SANDBOX_RESOURCES  true sizes each VM at boot from its container's
#                                  CPU and memory limits, instead of hot-plugging
#   KATA_DEFAULT_MEMORY_MIB        the guest's base memory, at least 256 MiB

set -Eeuo pipefail

# The host's isolation boundary, so it changes only deliberately, together with
# its digest. 3.32.0 rather than 4.0.0, a major release published days before
# this pin.
# still on the old one.
KATA_VERSION="${KATA_VERSION:-3.32.0}"
KATA_EXTRACT_ROOT="${KATA_EXTRACT_ROOT:-/}"
KATA_LINK_DIR="${KATA_LINK_DIR:-/usr/local/bin}"
KATA_DOWNLOAD_BASE="${KATA_DOWNLOAD_BASE:-https://github.com/kata-containers/kata-containers/releases/download}"
KATA_EPOCH_HELPER="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/kata_runtime_epoch.py"

# From the GitHub release API's asset digests; upstream publishes no checksum
# file. A version not listed must supply KATA_SHA256, because this binary
# becomes the kernel boundary.
known_sha256() {
  case "$1" in
    3.32.0) printf '1449ecea50bd91fa73a94648db195d18950fe869ba4b1f12d05f55f1fa7c1b01' ;;
    4.0.0) printf '2c3b9dfeba355582b40aee462b12916c9740654d0230f696adf719d67b063a8c' ;;
    *) printf '' ;;
  esac
}

# Must match KATA_RUNTIME in cloud_agent_host/container/sandbox.py. The daemon
# resolves it to `containerd-shim-kata-v2` on its PATH.
KATA_RUNTIME="io.containerd.kata.v2"

# Kata's packages hardcode /opt/kata, so the extract root goes in front of it.
PREFIX="${KATA_EXTRACT_ROOT%/}/opt/kata"
SHIM_BINARY="${PREFIX}/bin/containerd-shim-kata-v2"
RUNTIME_BINARY="${PREFIX}/bin/kata-runtime"
# Process events are observed inside the guest, so the runtime's default config
# must boot Kata's debug kernel, the one built with eBPF/BTF. Overrideable for
# tests and distro packages, never to disable the check.
KATA_CONFIG_PATH="${KATA_CONFIG_PATH:-${PREFIX}/share/defaults/kata-containers/configuration.toml}"
KATA_DEBUG_KERNEL_PATH="${KATA_DEBUG_KERNEL_PATH:-${PREFIX}/share/kata-containers/vmlinuz-debug.container}"
# In a drop-in of their own, so an install without them restores Kata's
# defaults, and a later `--check` can read what was chosen.
KATA_STATIC_SANDBOX_RESOURCES="${KATA_STATIC_SANDBOX_RESOURCES:-}"
KATA_DEFAULT_MEMORY_MIB="${KATA_DEFAULT_MEMORY_MIB:-}"
BOOT_OPTIONS_NAME="cloud-agent-vm-boot.toml"
# Kata's own floor (MinHypervisorMemory in 3.32.0): below it the runtime
# silently boots its 2048 MiB default.
KATA_MIN_DEFAULT_MEMORY_MIB=256
# Linked into a directory on systemd's default PATH, so containerd's unit file
# needs no edit.
LINKED_COMMANDS=(containerd-shim-kata-v2 kata-runtime kata-collect-data.sh)

log() { printf '[kata-setup] %s\n' "$*"; }
warn() { printf '[kata-setup] WARNING: %s\n' "$*" >&2; }
die() {
  printf '[kata-setup] ERROR: %s\n' "$*" >&2
  exit 1
}

# ── Host capability checks ───────────────────────────────────────────────

require_linux_x86_64() {
  local kernel machine
  kernel="$(uname -s)"
  machine="$(uname -m)"
  [[ "$kernel" == "Linux" ]] || die \
    "Kata needs a Linux host; this is ${kernel}. Run this on the runner host, not a laptop."
  # Each architecture has its own digest.
  [[ "$machine" == "x86_64" ]] || die \
    "this script pins the amd64 build; this host is ${machine}. Pin the matching asset and its digest first."
}

require_virtualization() {
  # The cpuinfo flag comes first only for the more useful message. Both paths
  # can be pointed elsewhere, for tests, but not turned off.
  local cpuinfo="${KATA_CPUINFO:-/proc/cpuinfo}"
  local kvm_device="${KATA_KVM_DEVICE:-/dev/kvm}"

  if [[ -r "$cpuinfo" ]] && ! grep -qE '^flags[^:]*:.*[[:space:]](vmx|svm)([[:space:]]|$)' "$cpuinfo"; then
    die "this CPU exposes no vmx/svm flag: Kata needs bare metal or nested virtualization enabled."
  fi
  [[ -e "$kvm_device" ]] || die \
    "${kvm_device} is missing. On a VM guest, enable nested virtualization; on bare metal, enable VT-x/AMD-V in firmware and load the kvm module."
}

require_tools() {
  local missing=()
  local tool
  for tool in curl tar; do
    command -v "$tool" >/dev/null || missing+=("$tool")
  done
  sha256_command >/dev/null || missing+=("sha256sum")
  # GNU tar's --zstd runs the zstd program, and tar lists the flag without it,
  # so check for the program before downloading 1.5 GB.
  command -v zstd >/dev/null || missing+=("zstd")
  if [[ ${#missing[@]} -gt 0 ]]; then
    die "missing on this host: ${missing[*]} (apt-get install -y ${missing[*]})"
  fi
}

sha256_command() {
  if command -v sha256sum >/dev/null; then
    printf 'sha256sum'
  elif command -v shasum >/dev/null; then
    printf 'shasum -a 256'
  else
    return 1
  fi
}

# ── Install state ────────────────────────────────────────────────────────

installed_version() {
  # What makes a repeat run a no-op instead of a 1.5 GB download.
  [[ -r "${PREFIX}/VERSION" ]] || return 1
  tr -d '[:space:]' <"${PREFIX}/VERSION"
}

links_are_current() {
  local name target
  for name in "${LINKED_COMMANDS[@]}"; do
    # Only what this release ships, or `runtime_is_installed` would never be
    # true.
    [[ -e "${PREFIX}/bin/${name}" ]] || continue
    target="${KATA_LINK_DIR%/}/${name}"
    [[ -L "$target" ]] || return 1
    [[ "$(readlink "$target")" == "${PREFIX}/bin/${name}" ]] || return 1
  done
  return 0
}

runtime_is_installed() {
  local current
  current="$(installed_version 2>/dev/null)" || return 1
  [[ "$current" == "$KATA_VERSION" ]] || return 1
  [[ -x "$SHIM_BINARY" ]] || return 1
  links_are_current
}

debug_kernel_is_configured() {
  [[ -e "$KATA_DEBUG_KERNEL_PATH" ]] || return 1
  [[ -r "$KATA_CONFIG_PATH" ]] || return 1
  awk -v expected="kernel = \"${KATA_DEBUG_KERNEL_PATH}\"" \
    '$0 == expected { found = 1 } END { exit(found ? 0 : 1) }' \
    "$KATA_CONFIG_PATH"
}

guest_seccomp_is_configured() {
  [[ -r "$KATA_CONFIG_PATH" ]] || return 1
  awk '
    /^\[runtime\]$/ { runtime = 1; next }
    /^\[/ { runtime = 0 }
    runtime && /^disable_guest_seccomp = false$/ { found = 1 }
    END { exit(found ? 0 : 1) }
  ' "$KATA_CONFIG_PATH"
}

# Kata 3.32 applies every file in config.d beside the config, in name order.
boot_options_dir() {
  printf '%s/config.d' "$(dirname "$(readlink -f "$KATA_CONFIG_PATH")")"
}

valid_default_memory() {
  # No leading zero, which bash reads as octal, and no overflow.
  [[ "$1" =~ ^[1-9][0-9]{0,6}$ ]] && (("$1" >= KATA_MIN_DEFAULT_MEMORY_MIB))
}

require_valid_boot_options() {
  # A typo must not quietly mean "off".
  case "$KATA_STATIC_SANDBOX_RESOURCES" in
    '' | true | false) ;;
    *) die "KATA_STATIC_SANDBOX_RESOURCES must be true or false, not '${KATA_STATIC_SANDBOX_RESOURCES}'." ;;
  esac
  if [[ -n "$KATA_DEFAULT_MEMORY_MIB" ]] && ! valid_default_memory "$KATA_DEFAULT_MEMORY_MIB"; then
    die "KATA_DEFAULT_MEMORY_MIB must be a whole number of MiB from ${KATA_MIN_DEFAULT_MEMORY_MIB}, not '${KATA_DEFAULT_MEMORY_MIB}': Kata boots 2048 MiB for anything less."
  fi
  if [[ -n "$KATA_DEFAULT_MEMORY_MIB" && -e "$KATA_CONFIG_PATH" ]]; then
    require_qemu_config
  fi
}

# default_memory goes in a [hypervisor.qemu] table, which would give another
# hypervisor's config a second one.
require_qemu_config() {
  grep -qx '\[hypervisor\.qemu\]' "$(readlink -f "$KATA_CONFIG_PATH")" || die \
    "${KATA_CONFIG_PATH} does not configure QEMU, whose default_memory KATA_DEFAULT_MEMORY_MIB sets."
}

# The drop-in for one set of opt-ins, nothing for none. `--check` holds the
# host's file to this.
render_boot_options() {
  local static="$1" memory="$2"
  [[ "$static" == true || -n "$memory" ]] || return 0
  printf '# Written by setup_kata_runtime.sh; re-run it to change this file.\n'
  if [[ -n "$memory" ]]; then
    printf '[hypervisor.qemu]\ndefault_memory = %s\n' "$memory"
  fi
  if [[ "$static" == true ]]; then
    printf '[runtime]\nstatic_sandbox_resource_mgmt = true\n'
  fi
}

verify_boot_options() {
  local directory dropin foreign static="" memory="" in_effect=""
  directory="$(boot_options_dir)"
  dropin="${directory}/${BOOT_OPTIONS_NAME}"
  if [[ -e "$directory" || -L "$directory" ]]; then
    [[ -d "$directory" && ! -L "$directory" ]] || die \
      "${directory} is not a plain directory, and Kata reads drop-ins from it. Remove it, then re-run: sudo ${0}"
    # Kata would apply anything else here over what this check verifies.
    foreign="$(find "$directory" -mindepth 1 -maxdepth 1 ! -name "$BOOT_OPTIONS_NAME" -print -quit)"
    [[ -z "$foreign" ]] || die \
      "${foreign} was not written by this script, and Kata applies it over ${KATA_CONFIG_PATH}. Remove it, then re-run: sudo ${0}"
  fi
  if [[ -e "$dropin" || -L "$dropin" ]]; then
    [[ -f "$dropin" && ! -L "$dropin" ]] || die "${dropin} is not a regular file. Remove it, then re-run: sudo ${0}"
    if grep -qx 'static_sandbox_resource_mgmt = true' "$dropin"; then
      static=true
    fi
    memory="$(sed -n 's/^default_memory = //p' "$dropin")"
    if [[ ! -s "$dropin" ]] \
      || { [[ -n "$memory" ]] && ! valid_default_memory "$memory"; } \
      || ! render_boot_options "$static" "$memory" | cmp -s - "$dropin"; then
      die "${dropin} is not what this script writes for any opt-in. Re-run the install with every opt-in this host should have: sudo ${0}"
    fi
  fi
  # Given an opt-in, confirm this host has it.
  if [[ -n "$KATA_STATIC_SANDBOX_RESOURCES" && "$KATA_STATIC_SANDBOX_RESOURCES" != "${static:-false}" ]]; then
    die "static sandbox sizing is ${static:-false} on this host, not ${KATA_STATIC_SANDBOX_RESOURCES}. Re-run the install with every opt-in this host should have: sudo ${0}"
  fi
  if [[ -n "$KATA_DEFAULT_MEMORY_MIB" && "$KATA_DEFAULT_MEMORY_MIB" != "$memory" ]]; then
    die "default_memory is ${memory:-the release default} on this host, not ${KATA_DEFAULT_MEMORY_MIB}. Re-run the install with every opt-in this host should have: sudo ${0}"
  fi
  if [[ "$static" == true ]]; then
    in_effect="static sandbox sizing"
  fi
  if [[ -n "$memory" ]]; then
    in_effect="${in_effect:+${in_effect}, }default_memory ${memory} MiB"
  fi
  if [[ -n "$in_effect" ]]; then
    log "VM boot opt-ins in effect: ${in_effect}"
  fi
}

# ── Install ──────────────────────────────────────────────────────────────

resolve_sha256() {
  local digest
  digest="${KATA_SHA256:-$(known_sha256 "$KATA_VERSION")}"
  [[ -n "$digest" ]] || die \
    "no known digest for Kata ${KATA_VERSION}. Read it from the release asset (gh api repos/kata-containers/kata-containers/releases/tags/${KATA_VERSION} --jq '.assets[]|select(.name|test(\"amd64\"))|.digest') and pass it as KATA_SHA256."
  printf '%s' "$digest"
}

download_and_verify() {
  local destination="$1" expected="$2" url actual
  url="${KATA_DOWNLOAD_BASE}/${KATA_VERSION}/kata-static-${KATA_VERSION}-amd64.tar.zst"

  log "downloading Kata ${KATA_VERSION} (about 1.5 GB)"
  curl -fSL --retry 3 --retry-delay 5 -o "$destination" "$url" \
    || die "download failed: ${url}"

  # shellcheck disable=SC2046 # `shasum -a 256` has to word-split into argv.
  actual="$($(sha256_command) "$destination" | awk '{print $1}')"
  if [[ "$actual" != "$expected" ]]; then
    # Or an operator unpacks the mismatched archive by hand tomorrow.
    rm -f "$destination"
    die "checksum mismatch for Kata ${KATA_VERSION}: expected ${expected}, got ${actual}. Refusing to install."
  fi
  log "checksum verified"
}

extract() {
  local archive="$1"
  log "unpacking into ${PREFIX}"
  # The default root trims to the empty string, and `mkdir -p ""` is an error.
  mkdir -p "${KATA_EXTRACT_ROOT%/}/"
  # Members are `./opt/kata/...`, so the root is the extraction target.
  zstd -dc "$archive" | tar -C "${KATA_EXTRACT_ROOT%/}/" -xf -
  [[ -x "$SHIM_BINARY" ]] || die \
    "unpacked, but ${SHIM_BINARY} is missing or not executable — the archive layout is not what this script expects."
}

link_binaries() {
  local name target
  mkdir -p "${KATA_LINK_DIR%/}"
  for name in "${LINKED_COMMANDS[@]}"; do
    target="${KATA_LINK_DIR%/}/${name}"
    [[ -e "${PREFIX}/bin/${name}" ]] || continue
    ln -sfn "${PREFIX}/bin/${name}" "$target"
  done
  log "linked the shim into ${KATA_LINK_DIR%/} (the daemon finds it there without a unit-file edit)"
}

configure_ebpf_kernel() {
  local config_target temporary
  [[ -e "$KATA_DEBUG_KERNEL_PATH" ]] || die \
    "${KATA_DEBUG_KERNEL_PATH} is missing. Kata ${KATA_VERSION} must include the eBPF/BTF guest kernel asset."
  [[ -r "$KATA_CONFIG_PATH" ]] || die \
    "${KATA_CONFIG_PATH} is missing. Cannot select the Kata guest kernel used by ${KATA_RUNTIME}."
  config_target="$(readlink -f "$KATA_CONFIG_PATH")"
  [[ -n "$config_target" && -f "$config_target" ]] || die \
    "${KATA_CONFIG_PATH} does not resolve to a regular Kata runtime config."
  temporary="$(mktemp "${config_target}.ebpf.XXXXXX")"
  if ! awk -v kernel="$KATA_DEBUG_KERNEL_PATH" '
      !changed && $0 ~ /^[[:space:]]*kernel[[:space:]]*=/ {
        print "kernel = \"" kernel "\""
        changed = 1
        next
      }
      /^\[runtime\]$/ { runtime = 1 }
      /^\[/ && $0 != "[runtime]" { runtime = 0 }
      runtime && $0 ~ /^[[:space:]]*disable_guest_seccomp[[:space:]]*=/ {
        print "disable_guest_seccomp = false"
        seccomp = 1
        next
      }
      { print }
      END { if (!changed || !seccomp) exit 42 }
    ' "$config_target" >"$temporary"; then
    rm -f "$temporary"
    die "${KATA_CONFIG_PATH} needs active kernel and runtime.disable_guest_seccomp settings."
  fi
  chmod 0644 "$temporary"
  mv -f "$temporary" "$config_target"
  debug_kernel_is_configured || die \
    "failed to configure ${KATA_RUNTIME} to boot ${KATA_DEBUG_KERNEL_PATH}."
  guest_seccomp_is_configured || die "failed to enable guest seccomp in ${KATA_CONFIG_PATH}."
  log "configured the Kata eBPF/BTF guest kernel: ${KATA_DEBUG_KERNEL_PATH}"
}

configure_boot_options() {
  local config_target directory dropin temporary static=""
  config_target="$(readlink -f "$KATA_CONFIG_PATH")"
  directory="$(boot_options_dir)"
  dropin="${directory}/${BOOT_OPTIONS_NAME}"
  [[ ! -L "$directory" ]] || die "${directory} is a symlink; Kata's drop-ins belong in a plain directory."
  if [[ "$KATA_STATIC_SANDBOX_RESOURCES" == true ]]; then
    static=true
  fi
  if [[ -z "$static" && -z "$KATA_DEFAULT_MEMORY_MIB" ]]; then
    # Back to Kata's defaults, with no empty directory left behind.
    if [[ -e "$dropin" || -L "$dropin" ]]; then
      rm -f "$dropin"
      # Any install run without them reverts them, the control plane's automated
      # deploy included.
      warn "removed the VM boot opt-ins in ${dropin}; this host's VMs boot with the release defaults again."
    fi
    rmdir "$directory" 2>/dev/null || true
    return 0
  fi
  # A config that was already here was checked earlier; one from this archive
  # can only be checked now.
  if [[ -n "$KATA_DEFAULT_MEMORY_MIB" ]]; then
    require_qemu_config
  fi
  # Readable by the user deployment runs `--check` as, whatever umask sudo
  # passed on.
  mkdir -p "$directory"
  chmod 0755 "$directory"
  # Renamed into config.d, where the runtime would read a half-written file.
  temporary="$(mktemp "${config_target}.boot.XXXXXX")"
  if ! render_boot_options "$static" "$KATA_DEFAULT_MEMORY_MIB" >"$temporary"; then
    rm -f "$temporary"
    die "could not write ${dropin}."
  fi
  chmod 0644 "$temporary"
  mv -f "$temporary" "$dropin"
  log "configured the VM boot opt-ins in ${dropin}"
}

verify_install() {
  # Advisory: it warns about things that do not stop the configured hypervisor.
  # The authoritative test is the container the deploy script starts.
  if [[ -x "$RUNTIME_BINARY" ]]; then
    log "$("$RUNTIME_BINARY" --version 2>&1 | head -1)"
    if ! "$RUNTIME_BINARY" check >/dev/null 2>&1; then
      warn "'kata-runtime check' reported problems; run '${RUNTIME_BINARY} check' to see them."
    fi
  fi
}

cmd_install() {
  require_linux_x86_64
  require_virtualization
  require_tools
  require_valid_boot_options

  if runtime_is_installed; then
    # Invalidate before a config repair, even without a download. The parent
    # holds the host-wide lock until verification succeeds.
    python3 "$KATA_EPOCH_HELPER" begin --root "$KATA_EXTRACT_ROOT"
    if ! debug_kernel_is_configured || ! guest_seccomp_is_configured; then
      configure_ebpf_kernel
    fi
    configure_boot_options
    log "Kata ${KATA_VERSION} is already installed, linked, and observer-ready; nothing to download."
    verify_install
    return 0
  fi

  local current
  if current="$(installed_version 2>/dev/null)" && [[ -n "$current" ]]; then
    log "replacing Kata ${current} with ${KATA_VERSION}"
  fi

  # The empty default root is the real /opt/kata; a test root needs no
  # privilege.
  if [[ "${KATA_EXTRACT_ROOT%/}" == "" && "$(id -u)" != "0" ]]; then
    die "installing into /opt/kata needs root: re-run with sudo."
  fi

  local expected workdir archive
  expected="$(resolve_sha256)"
  workdir="$(mktemp -d)"
  # shellcheck disable=SC2064  # workdir is expanded now on purpose.
  trap "rm -rf '${workdir}'" EXIT
  archive="${workdir}/kata-static.tar.zst"

  download_and_verify "$archive" "$expected"
  # Only now: a download does not change the running runtime.
  python3 "$KATA_EPOCH_HELPER" begin --root "$KATA_EXTRACT_ROOT"
  extract "$archive"
  link_binaries
  configure_ebpf_kernel
  configure_boot_options
  verify_install

  log "done. Kata ${KATA_VERSION} is installed; '${0} --check' now passes."
  log "next: remove any AGENT_SANDBOX_BACKEND=container override from .env, then redeploy the runner."
}

cmd_check() {
  local current
  require_linux_x86_64
  require_valid_boot_options

  if ! current="$(installed_version 2>/dev/null)" || [[ -z "$current" ]]; then
    die "Kata is not installed on this host (${PREFIX} has no VERSION). Install it with: sudo ${0}"
  fi
  if [[ "$current" != "$KATA_VERSION" ]]; then
    die "this host has Kata ${current}, but the pin is ${KATA_VERSION}. Re-run: sudo ${0}"
  fi
  [[ -x "$SHIM_BINARY" ]] || die \
    "${SHIM_BINARY} is missing or not executable. Re-run: sudo ${0}"
  links_are_current || die \
    "the ${KATA_RUNTIME} shim is not linked into ${KATA_LINK_DIR%/}, so the Docker daemon cannot find it. Re-run: sudo ${0}"
  [[ -e "$KATA_DEBUG_KERNEL_PATH" ]] || die \
    "the packaged eBPF/BTF guest kernel is missing at ${KATA_DEBUG_KERNEL_PATH}. Re-run: sudo ${0}"
  debug_kernel_is_configured || die \
    "${KATA_RUNTIME} is not configured to boot the packaged eBPF/BTF kernel. Re-run: sudo ${0}"
  guest_seccomp_is_configured || die \
    "${KATA_RUNTIME} does not enforce guest seccomp. Re-run: sudo ${0}"
  verify_boot_options
  require_virtualization

  log "Kata ${current} is installed, observer-ready, and this host can start VMs."
}

case "${1:-install}" in
  --check | check) cmd_check ;;
  # The header, up to the first line that is no comment.
  --help | -h) awk 'NR > 1 { if (!/^#/) exit; print }' "$0" ;;
  install)
    # One lock from extraction to the final check. A failure leaves `updating`;
    # only this parent publishes `ready`.
    python3 "$KATA_EPOCH_HELPER" install --root "$KATA_EXTRACT_ROOT" -- \
      bash "$0" --install-under-lock
    ;;
  --install-under-lock)
    [[ -n "${_KATA_RUNTIME_EPOCH_LOCK_FD:-}" ]] || die "installer lock is missing"
    cmd_install
    cmd_check
    ;;
  *) die "usage: $0 [install|--check]" ;;
esac
