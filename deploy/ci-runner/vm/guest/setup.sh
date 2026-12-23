#!/usr/bin/env bash
#
# Turns a stock Ubuntu cloud image into the image CI virtual machines start from.
# build-image.sh runs it once, as root inside the VM being built, with the other
# files it needs beside it. The last line it prints tells build-image.sh whether
# to keep the result.

set -Eeuo pipefail
trap 'echo "ci-vm-image: FAILED at line ${LINENO}"' ERR

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RUNNER_HOME=/home/runner/actions-runner

# Service containers of the jobs that run here. In the image, or every job would
# pull them from Docker Hub, which limits anonymous pulls per address.
IMAGES=(postgres:15)

# The resolvers a VM asks. It cannot reach the host's, which are on addresses the
# host closes to it.
RESOLVERS="1.1.1.1 8.8.8.8"

export DEBIAN_FRONTEND=noninteractive
# The first boot of a cloud image may be updating itself.
echo 'DPkg::Lock::Timeout "600";' >/etc/apt/apt.conf.d/90ci-vm

# The build machine's cloud-init wrote a network file for its own card.
cat >/etc/netplan/60-ci-vm.yaml <<'YAML'
network:
  version: 2
  ethernets:
    any:
      match: {name: "en*"}
      dhcp4: true
      dhcp4-overrides: {use-dns: false}
YAML
chmod 0600 /etc/netplan/60-ci-vm.yaml
rm -f /etc/netplan/50-cloud-init.yaml
mkdir -p /etc/systemd/resolved.conf.d
printf '[Resolve]\nDNS=%s\nDomains=~.\n' "$RESOLVERS" >/etc/systemd/resolved.conf.d/ci-vm.conf

apt-get update -q
apt-get -y -q dist-upgrade
id runner >/dev/null 2>&1 || useradd --create-home --shell /bin/bash runner
bash "${HERE}/provision.sh" --no-kata --runner-user runner
for image in "${IMAGES[@]}"; do
  docker pull -q "$image"
done

# GitHub's newest runner: an older one would replace itself with it at the start
# of every job. The digest is GitHub's own, for the file it names.
release="$(curl -fsSL --retry 5 https://api.github.com/repos/actions/runner/releases/latest)"
read -r url digest < <(jq -er '.assets[]
  | select(.name | test("^actions-runner-linux-x64-[0-9.]+\\.tar\\.gz$"))
  | "\(.browser_download_url) \(.digest | ltrimstr("sha256:"))"' <<<"$release")
curl -fsSL --retry 5 -o /tmp/runner.tar.gz "$url"
echo "${digest}  /tmp/runner.tar.gz" | sha256sum --check --quiet
install -d -o runner -g runner "$RUNNER_HOME"
tar -xzf /tmp/runner.tar.gz -C "$RUNNER_HOME" --no-same-owner
rm /tmp/runner.tar.gz
printf 'LANG=C.UTF-8\nACTIONS_RUNNER_HOOK_JOB_STARTED=/usr/local/libexec/ci-runner/job-started.sh\n' >"${RUNNER_HOME}/.env"
chown -R runner:runner "$RUNNER_HOME"

install -m 0644 "${HERE}/ci-runner.service" /etc/systemd/system/ci-runner.service
systemctl enable ci-runner.service

# Nothing logs in to these machines, and none lives long enough to update.
systemctl disable ssh.service ssh.socket
systemctl mask serial-getty@ttyS0.service snapd.service snapd.socket snapd.seeded.service unattended-upgrades.service \
  apt-daily.timer apt-daily-upgrade.timer
touch /etc/cloud/cloud-init.disabled

# What two machines must not share.
rm -f /etc/ssh/ssh_host_* /var/lib/systemd/random-seed
truncate -s 0 /etc/machine-id
apt-get clean
fstrim -a || true
sync
echo "ci-vm-image: READY"
