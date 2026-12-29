"""Claude Code, as the host runs it."""

from cloud_agent_host.container.chat_sandbox_models import CLAUDE_MEMORY_DIR

from ..registry import AgentCli
from .adapter import ClaudeCodeRuntime
from .member import LAUNCH
from .session import ClaudeCodeLiveSession

CLIS = (
    AgentCli(
        ClaudeCodeRuntime,
        ClaudeCodeLiveSession,
        LAUNCH,
        mid_turn=True,
        notes_dir=CLAUDE_MEMORY_DIR,
    ),
)
