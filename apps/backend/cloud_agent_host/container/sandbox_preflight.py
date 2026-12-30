"""What must hold before this host accepts work: its backend, a real sandbox group and the network.

The checks of a backend are its own (``SandboxBackend.check_ready``). Under Kata the evidence for the
guest's kernel is a group that starts, which only the manager of the groups can make.
"""

from __future__ import annotations

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.sandbox import KATA_RUNTIME, ContainerBackend, SandboxBackend
from cloud_agent_host.logging_utils import get_logger

logger = get_logger(__name__)


def preflight(backend: SandboxBackend, *, check_network: bool = True) -> None:
    """Raise ``SandboxError`` if ``backend`` cannot run here, before a job is claimed.

    ``check_network=False`` validates only the runtime: candidate checks have no deployment
    network, and host qualification leaves the network, which can change between turns, to each
    child.
    """
    versions = backend.check_ready()
    if not isinstance(backend, ContainerBackend):
        return
    if backend.runtime == KATA_RUNTIME:
        # The observer probe boots a container with the production runtime and image, so its
        # kernel is the evidence.
        backend.record_guest_kernel(ChatSandboxManager(backend).probe_guest_observer())
    if check_network:
        backend.check_network(versions)
    if backend.runtime is None:
        logger.warning(
            "agent_sandbox_shared_kernel",
            extra={
                "event": "agent_sandbox_shared_kernel",
                "detail": (
                    "container backend without a VM-isolated runtime: fine for "
                    "trusted repositories, not for untrusted multi-tenant code"
                ),
            },
        )
