"""Whether a turn ran in the native session its chat goes on from."""

from __future__ import annotations

from cloud_agent_host.container.sandbox import SandboxError


class AnotherSession(SandboxError):
    """The agent answered from another session than the chat's, or named none."""


def verified_native_session_id(
    *,
    previous_session_id: str | None,
    observed_session_id: str | None,
    has_context: bool,
) -> str:
    """Return the CLI's session locator only when native continuity was proved.

    Some CLIs recover from an invalid ``resume`` by creating a fresh session,
    which would silently lose the chat's context.
    """
    observed = str(observed_session_id or "").strip()
    if not observed:
        raise AnotherSession("Agent CLI completed without a native session locator")
    previous = str(previous_session_id or "").strip()
    if has_context and observed != previous:
        raise AnotherSession(
            "Agent CLI resumed a different native session "
            f"(expected {previous!r}, observed {observed!r})"
        )
    return observed
