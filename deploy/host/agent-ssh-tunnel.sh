#!/bin/sh
# One SSH hop from a fixed listen port to one destination fixed at startup. Not
# a proxy: the caller, which may be a sandbox running untrusted code, chooses
# nothing. SSH because the hop crosses a shared network with host credentials and
# job tokens in it, and so the control plane can keep listening on loopback.
set -eu

KEY_SRC="${TUNNEL_SSH_KEY:-/etc/agent-tunnel/id}"
KNOWN_HOSTS="${TUNNEL_SSH_KNOWN_HOSTS:-/etc/agent-tunnel/known_hosts}"
LISTEN_PORT="${TUNNEL_LISTEN_PORT:-8080}"
REMOTE_HOST="${TUNNEL_REMOTE_HOST:-127.0.0.1}"
REMOTE_PORT="${TUNNEL_REMOTE_PORT:-8080}"
SSH_PORT="${TUNNEL_SSH_PORT:-22}"

# Optional, for the control-plane tunnel only: `-R` publishes this host's
# sandbox manager on the far host over the same connection, since the control
# plane cannot open one to this host. Setting the far-side pair turns it on.
# A non-loopback bind needs `GatewayPorts clientspecified`, PermitListen and
# permitlisten for this key's account (deploy/host/sshd-tunnels.conf.example).
# Bind the far host's docker bridge gateway, never 0.0.0.0, which would publish
# the sandbox manager to the LAN.
REVERSE_BIND="${TUNNEL_REVERSE_BIND:-}"
REVERSE_PORT="${TUNNEL_REVERSE_PORT:-}"
REVERSE_TARGET_HOST="${TUNNEL_REVERSE_TARGET_HOST:-agent-sandbox-manager}"
REVERSE_TARGET_PORT="${TUNNEL_REVERSE_TARGET_PORT:-8092}"

die() { printf '[agent-ssh-tunnel] ERROR: %s\n' "$*" >&2; exit 1; }

# Every host declares the model relay's tunnel; one that names no relay waits
# idle, because exiting would restart it forever.
if [ -z "${TUNNEL_SSH_DESTINATION:-}" ] && [ "${TUNNEL_OPTIONAL:-}" = "1" ]; then
    # Before the wait, or an early stop kills the shell with SIGTERM.
    trap 'exit 0' TERM INT
    printf '[agent-ssh-tunnel] no destination configured; idle\n'
    while :; do
        sleep 3600 &
        wait $!
    done
fi

[ -n "${TUNNEL_SSH_DESTINATION:-}" ] || die \
    "TUNNEL_SSH_DESTINATION is required (user@far-host)"
[ -r "$KEY_SRC" ] || die "no readable ssh key at $KEY_SRC (mount one read-only)"

# Without host verification the credentials would go to whatever answers on that
# address.
[ -s "$KNOWN_HOSTS" ] || die \
    "no known_hosts at $KNOWN_HOSTS. Generate it on the runner host with
     'ssh-keyscan -p $SSH_PORT <far-host>', check the fingerprint, and mount
     it. This is not disabled by an option: an unverified hop would leak the
     enrolled-host credential to anything that answers."

# Both or neither: a port with no bind address binds the far host's loopback,
# where the containers that need it cannot reach it, and ssh reports nothing
# wrong.
REVERSE_SET=""
if [ -n "$REVERSE_BIND" ] || [ -n "$REVERSE_PORT" ]; then
    [ -n "$REVERSE_BIND" ] && [ -n "$REVERSE_PORT" ] || die \
        "a reverse forward needs both TUNNEL_REVERSE_BIND and TUNNEL_REVERSE_PORT;
     got bind='$REVERSE_BIND' port='$REVERSE_PORT'. Bind the far host's docker
     bridge gateway (e.g. 172.24.0.1), not 127.0.0.1 — a loopback bind is
     invisible to the containers that need it."
    REVERSE_SET="yes"
fi

# ssh refuses a key others can read, and a bind mount keeps the host's mode.
install -m 600 "$KEY_SRC" /tmp/tunnel-key

printf '[agent-ssh-tunnel] %s -> %s:%s via %s\n' \
    "0.0.0.0:${LISTEN_PORT}" "$REMOTE_HOST" "$REMOTE_PORT" "$TUNNEL_SSH_DESTINATION"

# ExitOnForwardFailure: otherwise ssh stays up having bound nothing. Exiting
# lets the restart policy supervise, the reverse forward included. It cannot see
# a wrong GatewayPorts, which sshd reports as success.
# ConnectTimeout covers the connection and the handshake, where ServerAlive*
# does not count yet: a far sshd that accepts and never answers must end ssh too.
set -- -N \
    -i /tmp/tunnel-key \
    -p "$SSH_PORT" \
    -o BatchMode=yes \
    -o IdentitiesOnly=yes \
    -o StrictHostKeyChecking=yes \
    -o UserKnownHostsFile="$KNOWN_HOSTS" \
    -o ExitOnForwardFailure=yes \
    -o ConnectTimeout=20 \
    -o ServerAliveInterval=15 \
    -o ServerAliveCountMax=3 \
    -o TCPKeepAlive=yes \
    -L "0.0.0.0:${LISTEN_PORT}:${REMOTE_HOST}:${REMOTE_PORT}"

if [ -n "$REVERSE_SET" ]; then
    printf '[agent-ssh-tunnel] reverse: %s:%s on the far host -> %s:%s here\n' \
        "$REVERSE_BIND" "$REVERSE_PORT" "$REVERSE_TARGET_HOST" "$REVERSE_TARGET_PORT"
    set -- "$@" -R "${REVERSE_BIND}:${REVERSE_PORT}:${REVERSE_TARGET_HOST}:${REVERSE_TARGET_PORT}"
fi

exec ssh "$@" "$TUNNEL_SSH_DESTINATION"
