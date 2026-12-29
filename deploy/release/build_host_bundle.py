"""Embed the reviewed Host build inputs with their control-plane release.

A source archive for SSH bootstrap, not the artifact recipe. Holds only the
backend packages, the Host build assets listed here and the files that the
sandbox image's Dockerfile copies, and needs only the standard library, so it
runs in a clean Docker build stage.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import itertools
import json
import os
import re
import shlex
import sys
import tarfile
from pathlib import Path

# `.parent` chains, because Docker copies this script to /builder, where
# `parents[2]` would fail.
REPO_ROOT = Path(__file__).resolve().parent.parent.parent
FORMAT_VERSION = 1
MAX_SOURCE_BYTES = 64 * 1024 * 1024
PACKAGE_ROOTS = (
    "apps/backend/cloud_agent",
    "apps/backend/cloud_agent_host",
    "apps/backend/cloud_agent_shared",
)
#: Names the sandbox image's own inputs in its COPY instructions; see :func:`host_files`.
SANDBOX_DOCKERFILE = "deploy/sandbox/Dockerfile.agent-sandbox"
HOST_FILES = (
    ".dockerignore",
    "pyproject.toml",
    "uv.lock",
    "README.md",
    "LICENSE",
    "deploy/DEPLOY_PROTOCOL",
    "deploy/host/sandbox_host.sh",
    "deploy/host/storage_attestation.py",
    "deploy/host/setup_kata_runtime.sh",
    "deploy/host/kata_runtime_epoch.py",
    "deploy/host/docker-compose.sandbox.yml",
    "deploy/host/agent-ssh-tunnel.sh",
    "deploy/host/Dockerfile.agent-runner",
    "deploy/host/Dockerfile.agent-ssh-tunnel",
    SANDBOX_DOCKERFILE,
)
_EXCLUDED_PART = re.compile(
    r"^(?:\.git|\.compute-secrets|\.env(?:\..*)?|__pycache__|"
    r"\.venv|venv|node_modules|\.pytest_cache|\.ruff_cache|\.mypy_cache|"
    r"id_[a-z0-9]+|credentials(?:\..*)?|api_key(?:\..*)?)$",
    re.IGNORECASE,
)
_SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".crt"}


class HostBundleError(Exception):
    """The available source cannot be published as a reviewed Host bundle."""


def _excluded(name: str) -> bool:
    return bool(_EXCLUDED_PART.fullmatch(name)) or Path(name).suffix.lower() in _SECRET_SUFFIXES


def _checked_file(root: Path, name: str) -> Path:
    relative = Path(name)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise HostBundleError("Host bundle contains an unsafe source path")
    if any(_excluded(part) for part in relative.parts):
        raise HostBundleError("Host bundle contains a credential or deployment-state path")
    path = root
    for part in relative.parts:
        path = path / part
        if path.is_symlink():
            raise HostBundleError(f"Host bundle source must not be a symlink: {name}")
    if not path.is_file():
        raise HostBundleError(f"Host bundle source is missing or not a regular file: {name}")
    return path


def _instructions(dockerfile: str) -> list[tuple[str, str]]:
    """Each instruction's name in capitals and the rest of it, on one line."""
    if re.search(r"(?im)^\s*#\s*escape\s*=", dockerfile):
        raise HostBundleError(f"{SANDBOX_DOCKERFILE} sets another escape character")
    # Docker drops comments and blank lines inside a continued instruction too.
    lines = [line for line in dockerfile.splitlines() if re.match(r"\s*[^\s#]", line)]
    joined = re.sub(r"\\[ \t]*\n", " ", "\n".join(lines))
    split = [line.split(maxsplit=1) for line in joined.splitlines()]
    return [(words[0].upper(), words[-1]) for words in split]


def _mounts_the_tree(run: str) -> bool:
    """Whether a RUN instruction binds the source tree: a mount of no other kind or stage."""
    flags = itertools.takewhile(lambda word: word.startswith("--"), run.split())
    mounts = [f",{flag.removeprefix('--mount=')}" for flag in flags if flag.startswith("--mount=")]
    return any(
        ",from=" not in mount and (",type=" not in mount or ",type=bind" in mount)
        for mount in mounts
    )


def _copied_files(dockerfile: str) -> set[str]:
    """The files of the source tree that the image takes.

    Any other form of taking files raises, because the bundle would lack them.
    """
    names: set[str] = set()
    for name, rest in _instructions(dockerfile):
        words = shlex.split(rest) if name == "COPY" else []
        if any(word.startswith("--from=") for word in words):
            continue
        sources = [word for word in words if not word.startswith("--")][:-1]
        if (
            name in {"ADD", "ONBUILD"}
            or (name == "RUN" and _mounts_the_tree(rest))
            or (name == "COPY" and not sources)
            or any(re.search(r"[*?$<\[\\]", source) for source in sources)
        ):
            raise HostBundleError(
                f"{SANDBOX_DOCKERFILE} may take files that the bundle would lack: {name} {rest}. "
                "Name each file in a COPY instruction."
            )
        names.update(sources)
    return names


def host_files(root: Path) -> set[str]:
    """The build assets: the listed ones, and those the sandbox image copies from the tree."""
    dockerfile = _checked_file(root, SANDBOX_DOCKERFILE).read_text(encoding="utf-8")
    return {*HOST_FILES, *_copied_files(dockerfile)}


def source_files(root: Path) -> list[Path]:
    """Select only build assets and Python source within the approved packages."""
    names = host_files(root)
    for package in PACKAGE_ROOTS:
        _checked_file(root, f"{package}/__init__.py")
        for directory, children, files in os.walk(root / package, followlinks=False):
            children[:] = sorted(child for child in children if not _excluded(child))
            for child in children:
                if (Path(directory) / child).is_symlink():
                    raise HostBundleError(
                        "Host bundle packages must not contain symlink directories"
                    )
            for name in files:
                if name.endswith(".py") and not _excluded(name):
                    names.add((Path(directory) / name).relative_to(root).as_posix())
    return [_checked_file(root, name) for name in sorted(names)]


def build(root: Path = REPO_ROOT) -> bytes:
    """Produce deterministic gzip/tar bytes with no containing directory."""
    output = io.BytesIO()
    total = 0
    with (
        gzip.GzipFile(fileobj=output, mode="wb", filename="", mtime=0) as compressed,
        tarfile.open(fileobj=compressed, mode="w", format=tarfile.PAX_FORMAT) as archive,
    ):
        for path in source_files(root):
            data = path.read_bytes()
            total += len(data)
            if total > MAX_SOURCE_BYTES:
                raise HostBundleError("Host bundle source exceeds the size limit")
            info = tarfile.TarInfo(path.relative_to(root).as_posix())
            info.size = len(data)
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            info.mode = 0o755 if path.suffix == ".sh" or data.startswith(b"#!") else 0o644
            archive.addfile(info, io.BytesIO(data))
    return output.getvalue()


def write_release(
    root: Path, output: Path, source_commit: str, *, allow_unknown: bool = False
) -> bool:
    """Publish the archive and its exact source revision, or an unavailable manual build."""
    if allow_unknown and source_commit == "unknown":
        output.mkdir(parents=True, exist_ok=True)
        for name in ("source.tar.gz", "release.json"):
            (output / name).unlink(missing_ok=True)
        return False
    if not re.fullmatch(r"[a-f0-9]{40}", source_commit):
        raise HostBundleError("Host bundle release requires an exact 40-character source commit")
    bundle = build(root)
    manifest = {
        "format_version": FORMAT_VERSION,
        "source_commit": source_commit,
        "source_sha256": hashlib.sha256(bundle).hexdigest(),
        "bundle": "source.tar.gz",
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "source.tar.gz").write_bytes(bundle)
    (output / "release.json").write_text(json.dumps(manifest, sort_keys=True) + "\n")
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--allow-unknown", action="store_true")
    args = parser.parse_args(argv)
    try:
        available = write_release(
            args.root, args.output, args.source_commit, allow_unknown=args.allow_unknown
        )
    except (HostBundleError, OSError) as error:
        print(f"refusing to publish Host bundle: {error}", file=sys.stderr)
        return 1
    print(
        "embedded reviewed Host release"
        if available
        else "Host release unavailable: unknown commit"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
