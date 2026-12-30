#!/bin/sh
# Make the GitHub relay's CA and its certificate for github.com and api.github.com.
#
#   deploy/control-plane/github-relay-certs.sh <output-dir>
#
# Writes, into <output-dir>:
#   ca.pem     the CA certificate. Public: every runner host gets it as
#              AGENT_SANDBOX_GITHUB_RELAY_CA_FILE, and sandbox members trust it.
#   ca.key     the CA's private key. Keep it offline; nothing at runtime needs it.
#   relay.pem  the relay's certificate, for the github-relay service.
#   relay.key  its key, for the github-relay service only.
#
# The CA is name-constrained to github.com and api.github.com, which admits
# every name under github.com and nothing else. IP addresses are excluded by
# name, because a constraint on one kind of name does not limit another. Its key
# signs relay.pem here and nothing more, so keep it offline or delete it.
# relay.pem lasts 397 days and the CA 1,825. Nothing renews either: before
# relay.pem ends, run this again into a new directory and follow "Replacing the
# GitHub relay's certificate" in docs/developer/operations.md.
set -eu

out="${1:?usage: github-relay-certs.sh <output-dir>}"
command -v openssl >/dev/null || { echo "openssl is required" >&2; exit 1; }
mkdir -p "$out"
umask 077
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cat > "$work/ca.cnf" <<'CNF'
[req]
distinguished_name = dn
prompt = no
[dn]
CN = FreeInference GitHub relay CA
[ca]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
nameConstraints = critical, permitted;DNS:github.com, permitted;DNS:api.github.com, excluded;IP:0.0.0.0/0.0.0.0, excluded;IP:0:0:0:0:0:0:0:0/0:0:0:0:0:0:0:0
subjectKeyIdentifier = hash
CNF

cat > "$work/relay.cnf" <<'CNF'
[req]
distinguished_name = dn
prompt = no
[dn]
CN = github.com
[leaf]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth
subjectAltName = DNS:github.com, DNS:api.github.com
authorityKeyIdentifier = keyid
CNF

openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
    -keyout "$out/ca.key" -out "$out/ca.pem" -days 1825 \
    -config "$work/ca.cnf" -extensions ca
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes \
    -keyout "$out/relay.key" -out "$work/relay.csr" -config "$work/relay.cnf"
openssl x509 -req -in "$work/relay.csr" -CA "$out/ca.pem" -CAkey "$out/ca.key" \
    -CAcreateserial -out "$out/relay.pem" -days 397 \
    -extfile "$work/relay.cnf" -extensions leaf
rm -f "$out/ca.srl"
openssl verify -CAfile "$out/ca.pem" "$out/relay.pem"

# The github-relay container runs as uid 10001 (deploy/control-plane/Dockerfile)
# and reads these through a bind mount, which keeps their owner and mode.
relay_uid=10001
chmod 0755 "$out"
chmod 0644 "$out/ca.pem" "$out/relay.pem"
chmod 0400 "$out/relay.key"
if [ "$(id -u)" = 0 ]; then
    chown "$relay_uid:$relay_uid" "$out/relay.key"
else
    echo "relay.key is owned by uid $(id -u); the relay runs as uid $relay_uid and cannot read it." >&2
    echo "Give it to the relay before starting it:" >&2
    echo "  sudo chown $relay_uid:$relay_uid $out/relay.key" >&2
fi
end="$(openssl x509 -in "$out/relay.pem" -noout -enddate)"
echo "relay.pem ends on ${end#notAfter=}. From then on git and gh fail in every sandbox: make a new one before." >&2
echo "Move $out/ca.key off this machine before mounting $out: nothing at runtime needs it." >&2
