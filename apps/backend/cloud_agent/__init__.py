"""Cloud Agent control plane."""

import os as _os

from cloud_agent.deployment.key_files import fill_environment as _fill_environment

__version__ = "0.1.0"

# Before any module reads the environment: keys it leaves unset come from the agent-keys volume.
_fill_environment(_os.environ)
