#!/usr/bin/env bash
#
# Install one agent CLI at every version this image offers, and put the first,
# the default, on PATH.
#
#   install-runtimes.sh <runtime-id> <npm-package> <binary> <versions-csv>
#
# Grok Build is not on npm: its second argument is the base URL of xAI's
# release binaries instead.
#
# Each version has its own prefix, so the runner selects one by prepending
# /opt/runtimes/<runtime-id>/<version>/bin to PATH, and is checked against its
# own binary, because everything downstream takes the image's version labels as
# fact. What a version depends on is resolved as of DEPENDENCIES_AS_OF, a build
# argument of the image.
set -euo pipefail

runtime_id="${1:?runtime id}"
package="${2:?npm package, or the Grok Build release URL}"
binary="${3:?binary name}"
versions="${4:?comma-separated versions}"

root="/opt/runtimes/${runtime_id}"
default=""

# Whether `--version` output names exactly this version, as a whole token. Kept
# identical to the check in Dockerfile.agent-sandbox, which runs under `sh`.
reports_version() {
    case " $1 " in
        *[!0-9.]"$2"[!0-9A-Za-z.+-]*) return 0 ;;
    esac
    return 1
}

# An empty entry must fail below rather than become `npm install pkg@`.
IFS=',' read -r -a wanted <<<"${versions}"

for version in "${wanted[@]}"; do
    if [ -z "${version}" ]; then
        echo "ERROR: ${runtime_id} has an empty version in '${versions}'." >&2
        echo "A stray comma would otherwise install whatever 'pkg@' resolves to." >&2
        exit 1
    fi
    # npm reads `2.1` as a range, and a range or dist-tag installs whatever it
    # resolves to today.
    if ! [[ "${version}" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]]; then
        echo "ERROR: ${runtime_id} version '${version}' is not an exact version." >&2
        echo "Name MAJOR.MINOR.PATCH (optionally -PRERELEASE): a partial version, a" >&2
        echo "range or a dist-tag makes the version label, and every record derived" >&2
        echo "from it, a lie." >&2
        exit 1
    fi

    prefix="${root}/${version}"
    if [ "${runtime_id}" = kilo ]; then
        # Only the reviewed build carries the isolation fix.
        test "${version}" = 7.4.17
        mkdir -p "${prefix}"
        cp -a /opt/kilo/. "${prefix}/"
        ln -sf kilo "${prefix}/bin/kilocode"
    elif [ "${runtime_id}" = grok ]; then
        # xAI's own installer checks no digest, so each release is pinned by the
        # SHA-256 of what x.ai served on 2026-12-06, and one without digests is
        # refused.
        case "${version}/$(dpkg --print-architecture)" in
            1.0.92/amd64)
                arch=x86_64
                sum=add4d201dbf2c0bd6077a36feb55a76939de30bae48dbb06f16b2307d38ceacb
                ;;
            1.0.92/arm64)
                arch=aarch64
                sum=8c74f1dc6cdc1befff6b9faada06bec4cf6759d04f2a60cdc28ece5ff696b44f
                ;;
            *)
                echo "ERROR: no Grok Build ${version} release digest for $(dpkg --print-architecture)." >&2
                echo "Record the SHA-256 of each architecture's release here before pinning it." >&2
                exit 1
                ;;
        esac
        mkdir -p "${prefix}/bin"
        artifact="grok-${version}-linux-${arch}"
        curl -fsSLo "${prefix}/bin/grok" "${package}/${artifact}" \
            || curl -fsSLo "${prefix}/bin/grok" \
                "https://storage.googleapis.com/grok-build-public-artifacts/cli/${artifact}"
        echo "${sum}  ${prefix}/bin/grok" | sha256sum -c -
        chmod 0755 "${prefix}/bin/grok"
    else
        npm install -g --prefix "${prefix}" \
            --before "${DEPENDENCIES_AS_OF:?the instant dependencies are resolved as of}" \
            "${package}@${version}"
    fi

    got="$("${prefix}/bin/${binary}" --version 2>&1 | tail -1)"
    if reports_version "${got}" "${version}"; then
        echo "${runtime_id} ${version}: ${got}"
    else
        echo "ERROR: ${runtime_id} ${version} installed a binary reporting '${got}'." >&2
        echo "A runtime version must be exact — a dist-tag or a range makes the" >&2
        echo "version label, and every record derived from it, a lie." >&2
        exit 1
    fi

    if [ -z "${default}" ]; then
        default="${version}"
    fi
done

# Symlinked, because these binaries are large (claude-code alone is about
# 260MB); npm's bin entries resolve through their real path.
for path in "${root}/${default}/bin/"*; do
    ln -sf "${path}" "/usr/local/bin/$(basename "${path}")"
done
