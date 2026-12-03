"""An agent-version fetch runs no git dependency's script, with the npm Node 22 ships.

``npm install --ignore-scripts`` still runs a git dependency's ``prepare``:
npm clones the dependency, and packing the clone runs it, in an install npm
starts there. The fetch (``runtime_downloads._FETCH``) also names ``/bin/false``
as npm's script shell, so such a script fails the download instead of running
with the fetch's network, and on a network a host names, on Docker's default
runtime. The unit tests check that the flag is passed; this runs the fetch's
own command against a package whose git dependency has a ``prepare``, so an
npm that stops passing its script shell to that install fails here.

Nothing leaves the machine: the dependency is a local git repository, the
package a local tarball, and the registry a closed port. CI runs it after
setting up the Node major the sandbox image ships. Run by hand with
``pytest -m external tests/external/test_runtime_fetch_scripts.py``; needs
``npm`` and ``git``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from cloud_agent_host.runtime_downloads import _FETCH

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = [
    pytest.mark.external,
    pytest.mark.skipif(
        shutil.which("npm") is None or shutil.which("git") is None, reason="needs npm and git"
    ),
]

#: Where the fetch container keeps npm's cache, which its script removes.
_CONTAINER_CACHE = "/tmp/npm-cache"
_BEFORE = "2026-10-15T00:00:00Z"
_GIT = ("git", "-c", "user.name=test", "-c", "user.email=test@example.invalid")


def _package_with_a_git_dependency(root: Path, marker: Path) -> Path:
    """A packed package whose git dependency's ``prepare`` writes ``marker``."""
    dependency, package = root / "dependency", root / "package"
    dependency.mkdir()
    package.mkdir()
    (dependency / "package.json").write_text(
        json.dumps(
            {
                "name": "dependency",
                "version": "1.0.0",
                "scripts": {"prepare": f"echo ran > {marker}"},
            }
        )
    )
    subprocess.run([*_GIT, "init", "-q"], cwd=dependency, check=True)
    subprocess.run([*_GIT, "add", "-A"], cwd=dependency, check=True)
    subprocess.run([*_GIT, "commit", "-q", "-m", "prepare"], cwd=dependency, check=True)
    (package / "package.json").write_text(
        json.dumps(
            {
                "name": "package",
                "version": "1.0.0",
                "dependencies": {"dependency": f"git+file://{dependency}"},
            }
        )
    )
    subprocess.run(["npm", "pack", "--silent"], cwd=package, check=True, capture_output=True)
    return package / "package-1.0.0.tgz"


def test_a_git_dependency_s_prepare_fails_the_fetch_instead_of_running(tmp_path: Path) -> None:
    marker = tmp_path / "prepare-ran"
    tarball = _package_with_a_git_dependency(tmp_path, marker)
    home, cache = tmp_path / "home", tmp_path / "npm-cache"
    home.mkdir()
    # The container's cache path, here inside this test's directory: the
    # script removes it once npm has finished. npm's command is the fetch's own.
    assert _FETCH.count(_CONTAINER_CACHE) == 1
    script = _FETCH.replace(_CONTAINER_CACHE, str(cache))

    fetched = subprocess.run(
        ["/bin/sh", "-c", script, "sh", str(tmp_path / "prefix"), _BEFORE, str(tarball)],
        env={
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "npm_config_cache": str(cache),
            "npm_config_update_notifier": "false",
            "npm_config_registry": "http://127.0.0.1:9/",
        },
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )

    output = fetched.stdout + fetched.stderr
    assert not marker.exists(), output
    assert fetched.returncode != 0, output
    # The script reached npm's script shell, which refused it: the fetch did
    # not fail for some other reason.
    assert f"/bin/false -c echo ran > {marker}" in output, output
