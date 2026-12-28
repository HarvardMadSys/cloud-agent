"""A ``docker`` whose ``exec`` runs here and treats the streams as Kata's shim does."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

# Once the input has ended, the shim passes on what a read already under way returns and reads
# neither output again. An input that ends empty leaves the exec without an answer.
_DOCKER = r"""
import os, subprocess, sys, threading, time

args = sys.argv[2:]
interactive = "--interactive" in args
while args[0].startswith("-"):
    if args.pop(0) in ("--user", "--workdir", "--env"):
        args.pop(0)
args.pop(0)
command = subprocess.Popen(
    args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
)
ended = threading.Event()


def pass_input():
    got = False
    while piece := os.read(0, 1 << 16):
        got = True
        try:
            os.write(command.stdin.fileno(), piece)
        except BrokenPipeError:
            pass
    if not got:
        time.sleep(600)
    ended.set()
    command.stdin.close()


def pass_output(pipe, target):
    while piece := os.read(pipe.fileno(), 1 << 15):
        while piece:
            piece = piece[os.write(target, piece):]
        if ended.is_set():
            break


if interactive:
    threading.Thread(target=pass_input, daemon=True).start()
outputs = [
    threading.Thread(target=pass_output, args=pair, daemon=True)
    for pair in ((command.stdout, 1), (command.stderr, 2))
]
for output in outputs:
    output.start()
code = command.wait()
for output in outputs:
    output.join()
os._exit(code if code >= 0 else 128 - code)
"""


def kata_docker(directory: Path) -> str:
    """Write the program into ``directory``; its path, for ``ContainerBackend.docker_binary``."""
    docker = directory / "kata-docker"
    docker.write_text(f"#!{sys.executable}\n{_DOCKER}")
    docker.chmod(0o755)
    return str(docker)
