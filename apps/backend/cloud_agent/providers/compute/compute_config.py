"""The compute runtime's endpoints and cadences, read from the saved settings each time."""

from __future__ import annotations

from urllib.parse import urlsplit

from cloud_agent.settings import integer_setting, public_api_url, setting_env, text_setting

ENV_REGISTRATION_URL = "AGENT_COMPUTE_REGISTRATION_URL"
REGISTRATION_PATH = "/v1/compute/node-registrations"


def registration_url() -> str:
    """Where a new node posts its host keys: explicit, or the public API origin.

    Never request headers. Only HTTPS qualifies: the node authenticates the
    control plane by its certificate before sending the token.
    """
    explicit = (setting_env(ENV_REGISTRATION_URL) or "").strip()
    if explicit:
        return explicit if urlsplit(explicit).scheme == "https" else ""
    base = public_api_url()
    if urlsplit(base).scheme != "https":
        return ""
    return base + REGISTRATION_PATH


def cloudlab_api_url() -> str:
    """The CloudLab endpoint; empty while CloudLab is not set up."""
    return text_setting("compute.cloudlab_api_url").strip()


def poll_seconds() -> int:
    """The scheduler's cadence."""
    return integer_setting("compute.poll_seconds")


def observation_seconds() -> int:
    """How often each server is read from its provider."""
    return integer_setting("compute.observation_seconds")
