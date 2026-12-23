#!/usr/bin/env bash
#
# Build the image CI virtual machines start from: Ubuntu with what
# deploy/ci-runner/provision.sh installs, and GitHub's runner.
#
#   build-image.sh DIRECTORY    writes DIRECTORY/image.qcow2
#
# ci-vm-image.service runs it on a CI host. It needs qemu-system-x86, qemu-utils,
# cloud-image-utils and access to /dev/kvm, and no root: the work happens inside
# the VM, in guest/setup.sh.
#
# Override, optional:
#   VM_ACCEL   kvm (default), or tcg to build without /dev/kvm, slowly
#   CI_VM_FILES   where setup.sh and what it needs are, for a build from a
#                 checkout (default: beside this script, as install.sh puts them)

set -Eeuo pipefail

# A dated release, which never changes. setup.sh installs the updates since.
UBUNTU_URL=https://cloud-images.ubuntu.com/releases/noble/release-20261213/ubuntu-24.04-server-cloudimg-amd64.img
UBUNTU_SHA256=ce8aacfc51dca2628edf87901336f21d0443bb9961d8523e727f33d76c2c77e2

DISK_GIB=60
FILES="${CI_VM_FILES:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/guest}"

(($# == 1)) || {
  echo "usage: build-image.sh DIRECTORY" >&2
  exit 2
}
cd "$1"

if ! echo "${UBUNTU_SHA256}  ubuntu.img" | sha256sum --check --quiet 2>/dev/null; then
  curl -fsSL --retry 5 -o ubuntu.img "$UBUNTU_URL"
  echo "${UBUNTU_SHA256}  ubuntu.img" | sha256sum --check --quiet
fi

# cloud-init carries the files in, and runs setup.sh at the end of first boot.
{
  printf '#cloud-config\nwrite_files:\n'
  for name in setup.sh provision.sh job-started.sh ci-runner.service; do
    printf -- '- path: /root/ci-vm/%s\n  encoding: b64\n  content: %s\n' "$name" "$(base64 -w0 "${FILES}/${name}")"
  done
  printf 'runcmd:\n- [bash, /root/ci-vm/setup.sh]\npower_state: {mode: poweroff}\n'
} >user-data
printf 'instance-id: ci-vm-image\nlocal-hostname: ci-vm\n' >meta-data
cloud-localds seed.img user-data meta-data

rm -f building.qcow2 image.qcow2
qemu-img create -q -f qcow2 -F qcow2 -b ubuntu.img building.qcow2 "${DISK_GIB}G"
cpu=host
[[ "${VM_ACCEL:-kvm}" == kvm ]] || cpu=max
qemu-system-x86_64 -name ci-vm-image -nodefaults -no-user-config -display none -serial stdio \
  -machine q35 -accel "${VM_ACCEL:-kvm}" -cpu "$cpu" -smp 4 -m 8G -no-reboot \
  -drive file=building.qcow2,if=virtio,format=qcow2,cache=unsafe,discard=unmap \
  -drive file=seed.img,if=virtio,format=raw,readonly=on \
  -netdev user,id=net,ipv6=off -device virtio-net-pci,netdev=net,romfile= \
  -device virtio-rng-pci </dev/null | tee build.log

grep -q 'ci-vm-image: READY' build.log || {
  echo "build-image.sh: setup.sh did not finish; the image was not replaced" >&2
  exit 1
}
qemu-img convert -O qcow2 building.qcow2 image.partial
mv -f image.partial image.qcow2
rm -f building.qcow2 seed.img user-data meta-data
