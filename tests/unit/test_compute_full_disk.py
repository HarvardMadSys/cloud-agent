"""A deployment that a node's full disk refuses, as a process of its own."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tarfile

import pytest

from cloud_agent.providers.compute.host_bootstrap import _DEPLOY, _REMOTE_REASONS

#: Sends one write of the script to ``/dev/full``, which refuses it as a full disk does.
FULL = """
import pathlib, tarfile
def refused(*args, **kwargs):
    with open('/dev/full', 'w') as full:
        full.write('x')
write_text = pathlib.Path.write_text
if WHAT == 'archive':
    tarfile.TarFile.extractall = refused
else:
    pathlib.Path.write_text = lambda path, text: refused() if path.name == WHAT else write_text(path, text)
"""


def deploy(tmp_path, before: str) -> subprocess.CompletedProcess[str]:
    programs = tmp_path / "bin"
    programs.mkdir(exist_ok=True)
    for name in ("docker", "systemctl"):
        (programs / name).write_text("#!/bin/sh\nexit 0\n")
        (programs / name).chmod(0o755)
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode="w:gz") as archive:
        for name, text in (("deploy/host/sandbox_host.sh", b"exit 0\n"), (".env", b"A=1\n")):
            member = tarfile.TarInfo(name)
            member.size = len(text)
            archive.addfile(member, io.BytesIO(text))
    params = {
        "root": str(tmp_path / "deploy"),
        "sha": "a" * 40,
        "install": False,
        "identity": {"host": "h", "node_id": "n", "deployment_sha": "a" * 40},
    }
    ran = subprocess.run(
        [sys.executable, "-c", before + _DEPLOY, json.dumps(params)],
        input=packed.getvalue(),
        capture_output=True,
        env={"PATH": f"{programs}:{os.environ['PATH']}"},
        timeout=60,
        check=False,
    )
    return subprocess.CompletedProcess(
        ran.args, ran.returncode, ran.stdout.decode(), ran.stderr.decode()
    )


@pytest.mark.parametrize(
    "what", [".deploy.compute-latest", ".compute-identity.json.new", "archive", ".deployed-sha"]
)
def test_a_full_disk_is_named_and_the_same_deployment_works_once_there_is_room(tmp_path, what):
    refused = deploy(tmp_path, f"WHAT = {what!r}\n{FULL}")
    assert (refused.returncode, refused.stderr) == (0, "")
    assert json.loads(refused.stdout) == {
        "ready": False,
        "blocked_reasons": ["host_disk_full"],
        "advertising": False,
    }
    assert "host_disk_full" in _REMOTE_REASONS

    assert json.loads(deploy(tmp_path, "").stdout) == {"ready": True, "blocked_reasons": []}


def test_a_full_disk_leaves_the_identity_file_readable(tmp_path):
    assert json.loads(deploy(tmp_path, "").stdout)["ready"]
    marker = tmp_path / "deploy/.compute-identity.json"
    before = marker.read_text()
    partly = (
        "import pathlib\nwrite_text = pathlib.Path.write_text\n"
        "def partly(path, text):\n"
        "    if 'compute-identity' not in path.name: return write_text(path, text)\n"
        "    write_text(path, text[:5]); raise OSError(28, 'full')\n"
        "pathlib.Path.write_text = partly\n"
    )
    assert json.loads(deploy(tmp_path, partly).stdout)["blocked_reasons"] == ["host_disk_full"]
    assert not (tmp_path / "deploy/.compute-identity.json.new").exists()
    assert marker.read_text() == before
    assert json.loads(deploy(tmp_path, "").stdout)["ready"]


def test_a_first_deployment_that_was_killed_is_repeated(tmp_path):
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy/.compute-identity.json.new").write_text('{"ho')
    assert json.loads(deploy(tmp_path, "").stdout)["ready"]
    assert not (tmp_path / "deploy/.compute-identity.json.new").exists()

    # Beside anything else it is no proof that the root is ours.
    (tmp_path / "deploy/.compute-identity.json").unlink()
    (tmp_path / "deploy/.compute-identity.json.new").write_text("{}")
    refused = json.loads(deploy(tmp_path, "").stdout)
    assert refused["blocked_reasons"] == ["deployment_identity_conflict"]


def test_a_root_that_is_a_disk_of_its_own_is_deployed_to(tmp_path):
    """The kernel refuses to move a file between two disks."""
    disks = (
        "import os\nreplace = os.replace\n"
        "def within(source, target):\n"
        "    if os.path.dirname(source) != os.path.dirname(target): raise OSError(18, 'EXDEV')\n"
        "    replace(source, target)\n"
        "os.replace = within\n"
    )
    assert json.loads(deploy(tmp_path, disks).stdout)["ready"]


def test_another_error_is_not_taken_for_a_full_disk(tmp_path):
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy/.compute-identity.json").mkdir()
    (tmp_path / ".deploy.compute-lock").mkdir()
    ran = deploy(tmp_path, "")
    assert ran.returncode != 0
    assert "IsADirectoryError" in ran.stderr
