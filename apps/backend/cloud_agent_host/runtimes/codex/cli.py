"""Codex, as the host runs it."""

from ..registry import AgentCli
from .adapter import CodexRuntime
from .member import LAUNCH
from .session import CodexAppServerSession

CLIS = (AgentCli(CodexRuntime, CodexAppServerSession, LAUNCH, mid_turn=True),)
