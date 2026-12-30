"""The member's loopback service, as a member's sandbox runs it.

A translated or metered plan starts the member's CLI behind
``cloud_agent_host.loopback.protocol_translator``. The host builds a deterministic zipapp of
exactly the modules it imports itself and installs it root-owned, so a container
retained from an older image runs exactly this host's code, and an unchanged helper
is recognized by its digest.
"""

from __future__ import annotations

import functools
import hashlib
import io
import zipfile
from pathlib import Path
from typing import TYPE_CHECKING

import cloud_agent_host
import cloud_agent_host.loopback as loopback
import cloud_agent_host.loopback.loopback_service as loopback_service
import cloud_agent_host.loopback.model_passthrough as model_passthrough
import cloud_agent_host.loopback.model_request_log as model_request_log
import cloud_agent_host.loopback.protocol_translator as protocol_translator
import cloud_agent_shared
import cloud_agent_shared.model_request as model_request
import cloud_agent_shared.protocol_compat as protocol_compat
import cloud_agent_shared.request_prefix as request_prefix
import cloud_agent_shared.text_tokens as text_tokens
from cloud_agent_host.cli_connection import COMPAT_LAUNCHER
from cloud_agent_host.container.chat_sandbox_exec import install_once
from cloud_agent_host.member_setup.trusted_files import install_trusted_file

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands

HELPER_PATH = COMPAT_LAUNCHER[-1]
HELPER_DIRECTORY, HELPER_NAME = HELPER_PATH.rsplit("/", 1)

_MAIN = (
    b"import sys\n"
    b"from cloud_agent_host.loopback.protocol_translator import main\n"
    b"sys.exit(main(sys.argv[1:]))\n"
)
_EPOCH = (1980, 1, 1, 0, 0, 0)


def _entry(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=_EPOCH)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o444 << 16
    return info


def _sources() -> list[tuple[str, Path]]:
    """Each archived file and its name in the archive, in archive order."""
    shared = Path(protocol_compat.__file__).resolve().parent
    package = sorted(
        path
        for path in shared.iterdir()
        if path.is_file() and (path.suffix in (".py", ".md") or path.name.startswith("LICENSE"))
    )
    return [
        ("cloud_agent_host/__init__.py", Path(cloud_agent_host.__file__)),
        ("cloud_agent_host/loopback/__init__.py", Path(loopback.__file__)),
        ("cloud_agent_host/loopback/loopback_service.py", Path(loopback_service.__file__)),
        ("cloud_agent_host/loopback/model_passthrough.py", Path(model_passthrough.__file__)),
        ("cloud_agent_host/loopback/model_request_log.py", Path(model_request_log.__file__)),
        ("cloud_agent_host/loopback/protocol_translator.py", Path(protocol_translator.__file__)),
        ("cloud_agent_shared/__init__.py", Path(cloud_agent_shared.__file__)),
        *((f"cloud_agent_shared/protocol_compat/{path.name}", path) for path in package),
        ("cloud_agent_shared/model_request.py", Path(model_request.__file__)),
        ("cloud_agent_shared/request_prefix.py", Path(request_prefix.__file__)),
        ("cloud_agent_shared/text_tokens.py", Path(text_tokens.__file__)),
    ]


@functools.cache
def helper_archive() -> bytes:
    """The zipapp: the translator, the pure package, its license and notice."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(_entry("__main__.py"), _MAIN)
        for name, path in _sources():
            archive.writestr(_entry(name), path.read_bytes())
    return buffer.getvalue()


@functools.cache
def helper_key() -> str:
    """What a container is remembered to hold once this host's helper is found in it."""
    return f"{HELPER_PATH}@{hashlib.sha256(helper_archive()).hexdigest()}"


def install_compat_helper(commands: SandboxCommands, spec: ChatSandboxSpec) -> None:
    """Make the container's helper this host's, once per container; no member can change it."""
    install_once(
        commands,
        spec,
        helper_key(),
        lambda: install_trusted_file(
            commands,
            spec,
            directory=HELPER_DIRECTORY,
            name=HELPER_NAME,
            content=helper_archive(),
            mode=0o444,
            what="member loopback service",
        ),
    )
