"""A stand-in host that can give a chat a sandbox of its own: it holds many containers."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from tests.support.supervisor_stand_ins import StandInManager

from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection


class CopyingManager(StandInManager):
    """A host's containers, each with its own id, and what was done to them in order."""

    def __init__(self) -> None:
        super().__init__()
        self.did: list[str] = []
        self.setup: dict[str, bytes] = {}
        self.size = "1000"
        self.branch_fails = False

    def _inspection(self, spec: ChatSandboxSpec, *, running: bool = False) -> ChatSandboxInspection:
        made = super()._inspection(spec, running=running)
        return replace(made, container_id=f"container-{spec.sandbox_id}")

    def require_existing(
        self, spec: ChatSandboxSpec, *, container_id: str
    ) -> ChatSandboxInspection:
        """Hold whichever container the control plane recorded for the chat."""
        recorded = replace(self._inspection(spec, running=True), container_id=container_id)
        self.items.setdefault(spec.container_name, recorded)
        return super().require_existing(spec, container_id=container_id)

    def create(self, spec: ChatSandboxSpec, **options: Any) -> Any:
        self.did.append(f"create {spec.sandbox_id}")
        return super().create(spec, **options)

    def start(self, spec: ChatSandboxSpec, **options: Any) -> Any:
        if not self.items[spec.container_name].running:
            self.did.append(f"start {spec.sandbox_id}")
        return super().start(spec, **options)

    def freeze_shared_writers(self, spec: ChatSandboxSpec, **options: Any) -> str:
        self.did.append("hold")
        return super().freeze_shared_writers(spec, **options)

    def thaw_shared_writers(self, spec: ChatSandboxSpec, **options: Any) -> None:
        self.did.append("let go")
        super().thaw_shared_writers(spec, **options)

    def run(self, argv: Any = (), *_args: Any, **_kwargs: Any) -> Any:
        if "--size" in argv:
            # As Docker counts them: with the image each was made from.
            sizes = [int(self.size) if name != argv[-1] else 0 for name in argv[-2:]]
            return SimpleNamespace(
                returncode=0, stdout="".join(f"{5000 + size}\n" for size in sizes)
            )
        return super().run()

    def forget(self, _spec: ChatSandboxSpec) -> None:
        """This stand-in keeps no proofs."""

    def remove_unfinished(self, thread_id: str, sandbox_id: str) -> None:
        name = ChatSandboxSpec.container_name_for(thread_id, sandbox_id)
        if self.items.pop(name, None) is not None:
            self.did.append(f"remove {sandbox_id}")

    def read_environment_setup_marker(
        self, spec: ChatSandboxSpec, *, expected_container_id: str
    ) -> bytes | None:
        assert self.items[spec.container_name].container_id == expected_container_id
        return self.setup.get(spec.sandbox_id)

    def write_environment_setup_marker(
        self, spec: ChatSandboxSpec, marker: bytes, *, expected_container_id: str
    ) -> None:
        assert self.items[spec.container_name].container_id == expected_container_id
        self.setup[spec.sandbox_id] = marker

    def exec_capture(self, _spec: Any, argv: list[str], **options: Any) -> Any:
        self.did.append(f"branch {argv[-2]} {argv[-1]} as {options['user_uid']}")
        return subprocess.CompletedProcess(argv, int(self.branch_fails), b"", b"broken")
