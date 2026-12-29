"""pi, as the host runs it."""

from ..registry import AgentCli
from .adapter import PiRuntime
from .member import LAUNCH
from .session import PiRpcSession

CLIS = (AgentCli(PiRuntime, PiRpcSession, LAUNCH),)
