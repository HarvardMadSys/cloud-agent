#!/usr/bin/env bash
#
# Make this machine run CI jobs in throwaway virtual machines: each job gets a
# fresh one, which can reach the internet but not this machine or its network,
# and is deleted when the job ends. README.md beside this file is the guide.
#
# Usage, from a checkout of this repository, as root on Ubuntu 22.04 or later:
#
#   install.sh --org ORG --app-id ID --app-key FILE --slots N [options]
#   install.sh --check
#   install.sh --stop
#
#   --org ORG        the GitHub organization whose jobs to take
#   --app-id ID      a GitHub App installed on it, whose only permission is the
#                    organization's "Self-hosted runners: read and write"
#   --app-key FILE   the App's private key; copied to /etc/ci-vm, root's alone
#   --slots N        how many jobs at once; each VM has 4 CPUs and 16 GiB
#   --label NAME     the label jobs ask for (default ci-vm)
#   --deny CIDR      another IPv4 range the VMs may not reach, repeatable: name
#                    every public range of the network this machine is on. The
#                    private ranges and the networks this machine has an address
#                    on are always denied. Kept in /etc/ci-vm/deny, so a later
#                    install need not repeat it; edit that file to drop one.
#   --check          report whether the VMs are isolated and running; change
#                    nothing
#   --stop           take the machine out of service, for good or until the next
#                    install: ends its VMs and the jobs in them
#
# Safe to run again: it replaces the settings. A VM that is waiting or at work keeps
# the old ones, its label included, until it has done a job; --stop first to have
# them at once. Lowering --slots ends the jobs of the slots it removes.

set -Eeuo pipefail
# The VMs' accounts read what this writes; the App's key gets a mode of its own.
umask 022
trap 'printf "[ci-vm] ERROR: line %s failed: %s\n" "$LINENO" "$BASH_COMMAND" >&2' ERR

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LIBEXEC=/usr/local/libexec/ci-vm
SETTINGS=/etc/ci-vm
UNITS=/etc/systemd/system
TMPFILES=/etc/tmpfiles.d
IMAGES=/var/lib/ci-vm
CPUS=4
MEMORY_GIB=16
DISK_GIB=60
# Kept for the host itself and the VM that builds the image, 8 each, and QEMU's
# own needs beside each VM's memory.
HOST_MEMORY_GIB=16
OVERHEAD_GIB=1
# The image in use, its successor, and the one being built.
HOST_DISK_GIB=40

# "This network", loopback, private, carrier, link-local (cloud metadata is
# there), multicast and reserved addresses, and all of IPv6, which the VMs do not
# have.
DENIED=(0.0.0.0/8 127.0.0.0/8 10.0.0.0/8 100.64.0.0/10 169.254.0.0/16 172.16.0.0/12 192.168.0.0/16 224.0.0.0/3 ::/0)

log() { printf '[ci-vm] %s\n' "$*"; }
die() {
  printf '[ci-vm] ERROR: %s\n' "$*" >&2
  exit 1
}
is_ipv4_range() {
  python3 -I -c 'import ipaddress, sys; ipaddress.IPv4Network(sys.argv[1])' "$1" 2>/dev/null
}
usage() { awk 'NR > 1 { if (!/^#/) exit; print }' "$0"; }

# A persistent runner here gives its jobs root on this machine, which would hand
# them the App's key and every VM.
persistent_runners() {
  systemctl list-units --type=service --all --plain --no-legend 'actions.runner.*' | awk '{ print $1 }'
  find /home /root /opt /srv -maxdepth 5 -name .runner -type f 2>/dev/null || true
}

# Every slot that runs or would at the next boot.
slots() {
  {
    systemctl list-units --type=service --all --plain --no-legend 'ci-vm@*' | awk '{ print $1 }'
    find "${UNITS}/multi-user.target.wants" -name 'ci-vm@*' -printf '%f\n'
  } | sort -uV
}

close_slot() {
  local slot="${1#ci-vm@}"
  slot="${slot%.service}"
  systemctl disable --now "$1"
  systemctl stop "ci-vm-ticket@${slot}.service"
  # One stopped before its VM ran counts as failed, and would stay listed.
  systemctl reset-failed "$1" "ci-vm-ticket@${slot}.service" 2>/dev/null || true
  # GitHub forgets the runner by itself, a day after it was last seen.
  rm -f "/run/ci-vm-tickets/${slot}"/{runner.json,busy.json,jitconfig}
}

check_host() {
  local found memory need free used release
  release="$(sed -n 's/^VERSION_ID="\{0,1\}\([0-9]*\).*/\1/p' /etc/os-release)"
  if ! grep -qx 'ID=ubuntu' /etc/os-release || ((${release:-0} < 22)); then
    die "this needs Ubuntu 22.04 or later"
  fi
  [[ "$(uname -m)" == x86_64 ]] || die "this needs an x86_64 machine"
  [[ -e /dev/kvm || "$ACCEL" == tcg ]] ||
    die "no /dev/kvm: enable VT-x or AMD-V in the firmware, or nested virtualization if this is a VM"
  [[ -e /sys/fs/cgroup/cgroup.controllers ]] || die "no unified cgroup hierarchy, which systemd's address filter needs"
  found="$(persistent_runners)"
  [[ -z "$found" ]] || die "this machine has persistent runners, whose jobs are root here and could read the App's key:
${found}
Remove them first, and reinstall the machine if they ran code nobody had reviewed"
  memory="$(awk '/^MemTotal:/ { print int($2 / 1048576) }' /proc/meminfo)"
  need=$((SLOTS * (MEMORY_GIB + OVERHEAD_GIB) + HOST_MEMORY_GIB))
  ((need <= memory)) || die "${SLOTS} slots need ${need} GiB of memory; this machine has ${memory}"
  # Full disks of every slot must fit, or one job could starve the others.
  free="$(df --output=avail -BG /var/lib | tail -n 1 | tr -dc 0-9)"
  # The directories are not there before the first install.
  used="$({ du -sc -BG "$IMAGES" /var/lib/private/ci-vm-slots /var/lib/private/ci-vm-image 2>/dev/null || true; } |
    tail -n 1 | tr -dc 0-9)"
  need=$((SLOTS * DISK_GIB + HOST_DISK_GIB))
  ((need <= free + used)) ||
    die "${SLOTS} slots need ${need} GiB of disk under /var/lib; this machine has $((free + used))"
}

write_files() {
  local cidr networks denied=("${DENIED[@]}")
  mkdir -p "$SETTINGS"
  touch "${SETTINGS}/deny"
  if ((${#EXTRA_DENIED[@]})); then
    # The blank line keeps a file edited by hand, without a last newline, whole.
    printf '\n%s' "${EXTRA_DENIED[@]}" >>"${SETTINGS}/deny"
  fi
  while read -r cidr; do
    is_ipv4_range "$cidr" || die "${SETTINGS}/deny: ${cidr} is not an IPv4 range"
    denied+=("$cidr")
  done < <(awk '{ sub(/#.*/, "") } NF { print $1 }' "${SETTINGS}/deny" | sort -u)
  openssl pkey -in "$APP_KEY" -noout 2>/dev/null || die "${APP_KEY} is not a private key"
  install -d -m 0755 "$SETTINGS" "$IMAGES" "$LIBEXEC" "${LIBEXEC}/guest" "${UNITS}/ci-vm@.service.d"
  [[ "$APP_KEY" -ef "${SETTINGS}/app-key.pem" ]] || install -m 0600 "$APP_KEY" "${SETTINGS}/app-key.pem"
  install -m 0755 "${HERE}/ci-vm" "${HERE}/build-image.sh" "$LIBEXEC"
  networks="$("${LIBEXEC}/ci-vm" networks)"
  while read -r cidr; do
    [[ -z "$cidr" ]] || denied+=("$cidr")
  done <<<"$networks"

  # Each VM's own account reads this file, so nothing secret goes in it.
  cat >"${SETTINGS}/config" <<CONFIG
# Written by deploy/ci-runner/vm/install.sh.
GITHUB_ORG=${ORG}
GITHUB_APP_ID=${APP_ID}
RUNNER_LABEL=${LABEL}
VM_IMAGE=${IMAGES}/image.qcow2
VM_ACCEL=${ACCEL}
VM_CPU=${CPU}
VM_CPUS=${CPUS}
VM_MEMORY_GIB=${MEMORY_GIB}
VM_DISK_GIB=${DISK_GIB}
DENIED=${denied[*]}
CONFIG
  {
    printf '# Written by deploy/ci-runner/vm/install.sh: the addresses a VM may not reach.\n[Service]\n'
    printf 'IPAddressDeny=%s\n' "${denied[@]}"
  } >"${UNITS}/ci-vm@.service.d/network.conf"

  install -m 0644 "${HERE}"/guest/* "${HERE}/../provision.sh" "${HERE}/../job-started.sh" "${LIBEXEC}/guest"
  install -m 0644 "${HERE}"/units/*.service "${HERE}"/units/*.timer "$UNITS"
  install -m 0644 "${HERE}/units/ci-vm.conf" "${TMPFILES}/ci-vm.conf"
  systemd-tmpfiles --create "${TMPFILES}/ci-vm.conf"
  systemctl daemon-reload
}

start() {
  local unit slot
  if [[ ! -e "${IMAGES}/image.qcow2" ]]; then
    log "building the VM image; follow it with: journalctl -fu ci-vm-image"
    systemctl start ci-vm-image.service || die "the image was not built: see journalctl -u ci-vm-image"
  fi
  for unit in $(slots); do
    slot="${unit#ci-vm@}"
    slot="${slot%.service}"
    ((slot <= SLOTS)) || close_slot "$unit"
  done
  for ((slot = 1; slot <= SLOTS; slot++)); do
    systemctl enable "ci-vm@${slot}.service"
    systemctl start --no-block "ci-vm@${slot}.service"
  done
  systemctl enable --now ci-vm-reap.timer ci-vm-image.timer
  log "started ${SLOTS} slots; see how they do with: install.sh --check"
}

stop() {
  local unit
  systemctl disable --now ci-vm-reap.timer ci-vm-image.timer
  for unit in $(slots); do
    close_slot "$unit"
  done
  log "stopped: no slot runs or will start again"
}

# Whether slot $1 has a VM, or gets one within two minutes: between two VMs a slot
# has none, for up to a minute.
has_vm() {
  local tries
  for ((tries = 0; tries < 24; tries++)); do
    [[ "$(systemctl show -p SubState --value "$1")" != running ]] || return 0
    sleep 5
  done
  return 1
}

check() {
  local denied unit count=0 failed=0
  [[ -e "${UNITS}/ci-vm@.service.d/network.conf" ]] || die "not installed on this machine"
  denied="$(sed -n 's/^IPAddressDeny=//p' "${UNITS}/ci-vm@.service.d/network.conf" | paste -sd' ')"
  # The filter every slot has, tried in a unit of its own.
  if systemd-run --quiet --wait --pipe --collect -p DynamicUser=yes -p IPAddressDeny="$denied" \
    "${LIBEXEC}/ci-vm" sealed; then
    log "closed to the VMs: ${denied}"
  else
    log "PROBLEM: the address filter is not in force"
    failed=1
  fi
  if [[ -n "$(persistent_runners)" ]]; then
    log "PROBLEM: this machine also has persistent runners, whose jobs are root here"
    failed=1
  fi
  for unit in $(slots); do
    count=$((count + 1))
    if ! has_vm "$unit"; then
      log "PROBLEM: ${unit} has no VM: see journalctl -u ${unit} -u ${unit/@/-ticket@}"
      failed=1
    fi
  done
  if ((count == 0)); then
    log "PROBLEM: no slot is enabled"
    failed=1
  fi
  ((failed == 0)) || exit 1
  log "${count} slots, each with a VM"
}

ORG="" APP_ID="" APP_KEY="" SLOTS="" LABEL=ci-vm EXTRA_DENIED=() MODE=install
# Nested virtualization is off: it widens what a guest can attack in the kernel.
# VM_ACCEL=tcg emulates the VMs, for a test host without /dev/kvm.
ACCEL="${VM_ACCEL:-kvm}" CPU=host,vmx=off,svm=off
[[ "$ACCEL" == kvm ]] || CPU=max
while (($#)); do
  case "$1" in
    --check) MODE=check ;;
    --stop) MODE=stop ;;
    --help | -h)
      usage
      exit 0
      ;;
    --org | --app-id | --app-key | --slots | --label | --deny)
      [[ -n "${2:-}" ]] || die "$1 needs a value"
      case "$1" in
        --org) ORG="$2" ;;
        --app-id) APP_ID="$2" ;;
        --app-key) APP_KEY="$2" ;;
        --slots) SLOTS="$2" ;;
        --label) LABEL="$2" ;;
        --deny)
          is_ipv4_range "$2" || die "--deny $2 is not an IPv4 range"
          EXTRA_DENIED+=("$2")
          ;;
      esac
      shift
      ;;
    *) die "unknown argument '$1' (see --help)" ;;
  esac
  shift
done

[[ "$(id -u)" == 0 ]] || die "run this as root"
if [[ "$MODE" != install ]]; then
  "$MODE"
  exit
fi
[[ -n "$ORG" && -n "$APP_ID" && -r "$APP_KEY" && "$SLOTS" =~ ^[1-9][0-9]*$ ]] ||
  die "--org, --app-id, --app-key and --slots are all needed (see --help)"
check_host
apt-get update -q
DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
  qemu-system-x86 qemu-utils cloud-image-utils openssl curl ca-certificates iproute2 python3
write_files
start
