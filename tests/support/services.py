"""The services of an application under test (`cloud_agent.workers.process_services`)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

from starlette.applications import Starlette

from cloud_agent.accounts.delivery import DeliveryMailer
from cloud_agent.accounts.directory import LocalOwnerDirectory, OwnerDirectoryError
from cloud_agent.accounts.mail_retries import MailRetries
from cloud_agent.accounts.sms import configured_sender
from cloud_agent.api._admitted_bodies import LargeBodies
from cloud_agent.api.services import ApiServices
from cloud_agent.application.profiling_control import PolicySnapshots
from cloud_agent.application.workspace.chat_terminals import TerminalAccess
from cloud_agent.mcp.catalog import McpCatalog
from cloud_agent.relays.model.key_checks import KeyChecks
from cloud_agent.relays.model.services import ModelRelayServices
from cloud_agent.source_control.source_control_runtime import (
    GitHubAppProvider,
    GitLabOAuthLoad,
    SourceControlRuntime,
)
from cloud_agent.workers.job_event_signal import JobEventSignal
from cloud_agent.workers.owner_change_signal import OwnerChangeSignal
from cloud_agent.workers.process_services import (
    GitHubRelayServices,
    ListenerServices,
    MainServices,
    SourceControlServices,
    attach_services,
)
from cloud_agent.workers.profiling_control import ProfilingPolicyWorker
from cloud_agent.workers.work_signal import WorkSignal


class _NotGiven:
    """A service the test did not give: it fails where it is used, and says which it is."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attribute: str) -> Any:
        raise AttributeError(f"the test gave its application no {self._name} ({attribute})")


class _NoDirectory:
    """An account directory without a store: every question is a 503."""

    async def _unavailable(self, _asked: object) -> Any:
        raise OwnerDirectoryError("no account store is configured")

    agent_access = user_email = accounts = _unavailable


class _DirectoryOfStorage:
    """The directory over whatever storage the application has when it is asked."""

    def __init__(self, app: Starlette) -> None:
        self._app = app

    def __getattr__(self, name: str) -> Any:
        accounts = getattr(self._app.state.services.storage, "local_accounts", None)
        return getattr(_NoDirectory() if accounts is None else LocalOwnerDirectory(accounts), name)


def _listener(app: Starlette) -> dict[str, Any]:
    return {
        "storage": None,
        "owners": _DirectoryOfStorage(app),
        # Without the shared pool, a request opens the client that a test replaces.
        "http": None,
        "background_loops": SimpleNamespace(states=list),
        "readiness": _NotGiven("readiness"),
    }


def _main() -> dict[str, Any]:
    return {
        "mcp_catalog": McpCatalog(_NotGiven("storage"), _NotGiven("http")),  # type: ignore[arg-type]
        "compute_commands": _NotGiven("compute_commands"),
        "profiling_policy_worker": ProfilingPolicyWorker(service=_NotGiven("profiling")),  # type: ignore[arg-type]
        "host_policy_snapshots": PolicySnapshots(),
        "work_signal": WorkSignal(),
        "job_event_signal": JobEventSignal(),
        "owner_change_signal": OwnerChangeSignal(),
        "account_mailer": DeliveryMailer(),
        "mail_retries": MailRetries(),
        "sms_sender": configured_sender,
    }


def _defaults(app: Starlette, kind: type[ListenerServices]) -> dict[str, Any]:
    """What ``kind`` has when a test does not care: harmless, or failing where it is used."""
    services = _listener(app)
    if issubclass(kind, SourceControlServices):
        # No provider is configured.
        services["source_control"] = SourceControlRuntime(
            github=GitHubAppProvider({}), gitlab=GitLabOAuthLoad({})
        )
    if issubclass(kind, MainServices):
        services |= _main()
    if kind is ApiServices:
        services |= {
            "shared_token_uses": {},
            "terminal_access": TerminalAccess(),
            "large_bodies": LargeBodies(),
        }
    if kind is GitHubRelayServices:
        services |= {"upstream": _NotGiven("upstream"), "certificate_end": None}
    if kind is ModelRelayServices:
        services |= {
            "upstream": _NotGiven("upstream"),
            "key_checks": KeyChecks(),
            "direct_route": None,
        }
    return services


def use_services(app: Starlette, kind: type[ListenerServices] | None = None, **given: Any) -> None:
    """Give ``app`` these services, in place of those it has.

    One that has none yet gets every service of ``kind``, which is the API's unless the test names
    a relay's. A test reads one as ``app.state.services.<name>``.
    """
    current = getattr(app.state, "services", None)
    if current is not None and kind is None:
        attach_services(app, replace(current, **given))
        return
    kind = kind or ApiServices
    attach_services(app, kind(**{**_defaults(app, kind), **given}))


def started_kind(
    *, background: bool = True, source_control: bool = False
) -> type[ListenerServices]:
    """The class of services that `cloud_agent.bootstrap.lifespan.lifespan` attaches."""
    if background:
        return MainServices
    return SourceControlServices if source_control else ListenerServices


def application(kind: type[ListenerServices] = ApiServices, **given: Any) -> Starlette:
    """An application without routes, for a request that a test makes by hand."""
    app = Starlette()
    use_services(app, kind, **given)
    return app
