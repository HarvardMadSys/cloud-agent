"""The disposable group that one environment run, a test or a prebuild, gets."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import (
    ENVIRONMENT_TEST_LABEL,
    ChatSandboxSpec,
)
from cloud_agent_shared.shared_protocol import environment_run_ids

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxInspection


def environment_run_spec(run_id: str, generation: int, image_digest: str | None) -> ChatSandboxSpec:
    """The disposable group of one environment run (test or prebuild), with the default limits."""
    thread_id, sandbox_id = environment_run_ids(run_id)
    return ChatSandboxSpec(
        thread_id=thread_id,
        sandbox_id=sandbox_id,
        generation=generation,
        runtime_id="claude-code",
        sandbox_image_digest=image_digest,
        labels={ENVIRONMENT_TEST_LABEL: run_id},
    )


def as_created(spec: ChatSandboxSpec, inspection: ChatSandboxInspection) -> ChatSandboxSpec:
    """``spec`` with the limits its container was created with, whatever the settings are now."""
    made = ChatSandboxSpec.from_labels(inspection.labels)
    return replace(
        spec,
        memory_limit=made.memory_limit,
        cpu_limit=made.cpu_limit,
        disk_limit_mib=made.disk_limit_mib,
    )
