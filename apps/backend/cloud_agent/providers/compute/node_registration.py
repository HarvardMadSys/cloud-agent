"""The script a new node runs at boot to register its SSH host keys.

It regenerates the node's SSH host keys once, then posts their public halves
with the node's one-time token to the control plane's registration endpoint
(``POST /v1/compute/node-registrations``), retrying while the control plane
cannot be reached. Arguments: the registration URL and the token.

CloudLab nodes run it from ``deploy/cloudlab/cloud-agent-node.py``, which must
stay self-contained for the Portal's geni-lib interpreter and so carries its
own copy; ``tests/unit/test_node_registration_script.py`` keeps the two equal.
Chameleon nodes receive it through cloud-init user data.
"""

from __future__ import annotations

import re
from typing import Final

#: The values the control plane hands a node end up on a command line, so only
#: plain characters are accepted, as the CloudLab profile also checks.
REGISTRATION_URL_PATTERN: Final = re.compile(r"^https://[A-Za-z0-9.:/_-]+$")
REGISTRATION_TOKEN_PATTERN: Final = re.compile(r"^[A-Za-z0-9_-]{32,128}$")

REGISTER_SCRIPT: Final = r"""#!/bin/bash
set -u
url="$1"
token="$2"
# Overridable only so the script can be exercised outside a node.
ssh_dir="${CLOUD_AGENT_SSH_DIR:-/etc/ssh}"
state="${CLOUD_AGENT_STATE_DIR:-/var/lib/cloud-agent-node}"
mkdir -p "$state" || exit 1
chmod 700 "$state" || exit 1
fail() {
    echo "cloud-agent: $1" > "$state/registration"
    exit 1
}
usable_host_keys() {
    for key_type in ed25519 ecdsa rsa; do
        if [ -s "$ssh_dir/ssh_host_${key_type}_key" ] && [ -s "$ssh_dir/ssh_host_${key_type}_key.pub" ]; then
            return 0
        fi
    done
    return 1
}
if [ ! -e "$state/host-keys-regenerated" ] || ! usable_host_keys; then
    # A failed first boot must remain retryable. Commit the marker only after
    # generation and sshd restart succeed; missing keys invalidate old markers.
    rm -f "$state/host-keys-regenerated" || fail "host key marker could not be cleared"
    rm -f "$ssh_dir"/ssh_host_*_key "$ssh_dir"/ssh_host_*_key.pub || fail "host keys could not be removed"
    ssh-keygen -A -f "${CLOUD_AGENT_KEYGEN_ROOT:-/}" >/dev/null || fail "host key generation failed"
    usable_host_keys || fail "host key generation produced no usable key pair"
    systemctl restart ssh 2>/dev/null || systemctl restart sshd 2>/dev/null || fail "SSH restart failed"
    touch "$state/host-keys-regenerated" || fail "host key marker could not be written"
fi
keys=""
for file in "$ssh_dir/ssh_host_ed25519_key.pub" "$ssh_dir/ssh_host_ecdsa_key.pub" "$ssh_dir/ssh_host_rsa_key.pub"; do
    if [ -r "$file" ]; then
        keys="$keys$(awk '{print $1" "$2}' "$file")
"
    fi
done
body=$(python3 -c 'import json, sys; print(json.dumps({"token": sys.argv[1], "host_keys": [k for k in sys.argv[2].splitlines() if k]}))' "$token" "$keys")
attempt=0
while [ "$attempt" -lt 120 ]; do
    attempt=$((attempt + 1))
    status=$(printf '%s' "$body" | curl --silent --output /dev/null --write-out '%{http_code}' \
        --proto '=https' --tlsv1.2 --max-time 20 \
        -H 'Content-Type: application/json' --data-binary @- "$url")
    case "$status" in
        200) echo "cloud-agent: host keys registered" > "$state/registration"; exit 0 ;;
        404|409|422) echo "cloud-agent: registration refused ($status)" > "$state/registration"; exit 1 ;;
    esac
    sleep 30
done
echo "cloud-agent: control plane unreachable" > "$state/registration"
exit 1
"""
