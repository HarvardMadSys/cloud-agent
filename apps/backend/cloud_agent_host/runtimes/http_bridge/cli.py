"""OpenCode and Kilo, as the host runs them."""

from ..registry import AgentCli
from .adapter import KiloRuntime, OpencodeRuntime
from .member import KILO_LAUNCH, OPENCODE_LAUNCH
from .session import HttpAgentLiveSession

CLIS = (
    AgentCli(OpencodeRuntime, HttpAgentLiveSession, OPENCODE_LAUNCH),
    AgentCli(KiloRuntime, HttpAgentLiveSession, KILO_LAUNCH),
)
