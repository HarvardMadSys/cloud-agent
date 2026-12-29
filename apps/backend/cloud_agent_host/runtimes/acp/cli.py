"""Grok Build, Muse Code and Antigravity, as the host runs them."""

from ..registry import AgentCli
from .adapter import AntigravityRuntime, GrokRuntime, MuseRuntime
from .member import ANTIGRAVITY_LAUNCH, GROK_LAUNCH, MUSE_LAUNCH
from .session import AcpSession

CLIS = (
    AgentCli(GrokRuntime, AcpSession, GROK_LAUNCH),
    AgentCli(MuseRuntime, AcpSession, MUSE_LAUNCH),
    AgentCli(AntigravityRuntime, AcpSession, ANTIGRAVITY_LAUNCH),
)
