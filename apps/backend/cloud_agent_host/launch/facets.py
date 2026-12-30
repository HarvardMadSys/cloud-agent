"""A launch with its facets, and the two orders they are used in: comparison and preparation."""

from __future__ import annotations

from functools import cached_property
from typing import TypeVar

from cloud_agent_host.launch.browser import BrowserFacet
from cloud_agent_host.launch.environment import EnvironmentFacet
from cloud_agent_host.launch.facet import LaunchFacet
from cloud_agent_host.launch.github_relay import GitHubRelayFacet
from cloud_agent_host.launch.inference import InferenceFacet
from cloud_agent_host.launch.mcp_relay import McpRelayFacet
from cloud_agent_host.launch.plugins import PluginsFacet
from cloud_agent_host.launch.runtime import RuntimeFacet
from cloud_agent_host.launch.sandbox_mcp import SandboxMcpFacet
from cloud_agent_host.launch_record import LaunchRecord
from cloud_agent_host.runtimes import meters_direct_plan
from cloud_agent_shared.secret_redaction import MIN_SECRET_CHARS, merged_secrets

_FacetT = TypeVar("_FacetT", bound=LaunchFacet)

#: The trusted steps begun before a member's CLI is configured. Admitting sandbox MCP
#: servers decides what the CLI is told, so its configuration waits for that; the
#: rest run beside the member's own steps, and end before any of its code runs.
PREPARE_BEFORE_LAUNCH: tuple[type[LaunchFacet], ...] = (BrowserFacet, SandboxMcpFacet)
#: The trusted steps at a member's first spawn, after its reap, in the order they run.
PREPARE_AT_SPAWN: tuple[type[LaunchFacet], ...] = (RuntimeFacet, InferenceFacet)


def launch_facets(launch: LaunchRecord) -> tuple[LaunchFacet, ...]:
    """Every capability ``launch`` carries, one facet each, in comparison order."""
    return (
        PluginsFacet(plugins=launch.plugins),
        InferenceFacet(
            credential=launch.credential,
            base_url=launch.inference_base_url,
            protocol=launch.inference_protocol,
            source=launch.inference_source,
            client_protocol=launch.inference_client_protocol,
            local_token=launch.inference_local_token,
            relayed=launch.inference_relayed,
            # A translated plan's helper measures every request already.
            metered=not launch.inference_client_protocol
            and not launch.inference_subscription
            and meters_direct_plan(launch.runtime_id, launch.inference_base_url),
            subscription=launch.inference_subscription,
            context_length=launch.inference_context_length,
        ),
        McpRelayFacet(
            server_ids=launch.mcp_server_ids,
            base_url=launch.mcp_base_url,
            credential=launch.mcp_credential,
        ),
        SandboxMcpFacet(
            servers=launch.sandbox_mcp_servers,
            relay_credential=launch.mcp_credential,
            relay_url=launch.mcp_base_url,
            environment=launch.environment,
            thread_id=launch.thread_id,
        ),
        GitHubRelayFacet(
            credential=launch.github_credential,
            repo=launch.github_repo,
            repositories=launch.github_repositories,
            author_name=launch.git_author_name,
            author_email=launch.git_author_email,
            coauthor=launch.git_coauthor,
        ),
        EnvironmentFacet(environment=launch.environment, slot_id=launch.slot_id),
        BrowserFacet(),
        RuntimeFacet(
            runtime_id=launch.runtime_id,
            runtime_version=launch.runtime_version,
            mcp_server_ids=launch.mcp_server_ids,
            mcp_base_url=launch.mcp_base_url,
        ),
    )


class ResidentLaunch(LaunchRecord):
    """One launch: its values, and what each platform capability makes of them (its facet)."""

    @cached_property
    def facets(self) -> tuple[LaunchFacet, ...]:
        """Every capability this launch carries, one facet each, in comparison order."""
        return launch_facets(self)

    def facet(self, kind: type[_FacetT]) -> _FacetT:
        """This launch's facet of ``kind``."""
        return next(facet for facet in self.facets if isinstance(facet, kind))


def launch_secrets(launch: ResidentLaunch) -> dict[str, str]:
    """Every value ``launch``'s facets bring into the sandbox, by name, in comparison order.

    A value shorter than ``MIN_SECRET_CHARS`` is left out: masking it would blank
    ordinary output.
    """
    return merged_secrets(
        *(
            {
                name: value
                for name, value in facet.secrets().items()
                if len(value.strip()) >= MIN_SECRET_CHARS
            }
            for facet in launch.facets
        )
    )


def facet_differences(
    held: tuple[LaunchFacet, ...], offered: tuple[LaunchFacet, ...]
) -> tuple[str, ...]:
    """The names keeping ``offered`` from borrowing ``held``'s process, each once, in order."""
    names: dict[str, None] = {}
    for mine, theirs in zip(offered, held, strict=True):
        names.update(dict.fromkeys(mine.differs_from(theirs)))
    return tuple(names)
