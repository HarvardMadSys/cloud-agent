"""The services of a listener are all there from its start, or the start fails."""

from __future__ import annotations

from dataclasses import fields
from pathlib import Path

import pytest
from starlette.applications import Starlette
from tests.support.services import application, use_services

from cloud_agent.api.services import ApiServices
from cloud_agent.relays.model.services import ModelRelayServices
from cloud_agent.workers import process_services
from cloud_agent.workers.process_services import (
    GitHubRelayServices,
    ListenerServices,
    MainServices,
    SourceControlServices,
    services_of,
)

_KINDS = (
    ListenerServices,
    SourceControlServices,
    MainServices,
    ApiServices,
    GitHubRelayServices,
    ModelRelayServices,
)


@pytest.mark.parametrize("kind", _KINDS)
def test_a_service_that_nobody_built_fails_the_start(kind: type[ListenerServices]) -> None:
    built = vars(services_of(application(kind), kind))
    assert built.keys() == {field.name for field in fields(kind)}
    for name in built:
        with pytest.raises(TypeError, match=f"argument: '{name}'"):
            kind(**{key: value for key, value in built.items() if key != name})


def test_a_route_reads_the_services_of_its_own_listener() -> None:
    relay = application(GitHubRelayServices)
    for kind in (ListenerServices, SourceControlServices, GitHubRelayServices):
        assert services_of(relay, kind) is relay.state.services
    for kind in (MainServices, ModelRelayServices):
        with pytest.raises(RuntimeError, match=f"no {kind.__name__}: GitHubRelayServices"):
            services_of(relay, kind)


def test_an_application_that_did_not_start_has_no_services() -> None:
    with pytest.raises(RuntimeError, match="no ListenerServices: NoneType"):
        services_of(Starlette(), ListenerServices)


def test_the_test_helper_replaces_only_what_it_is_given() -> None:
    app = application(storage="first", owners="kept")
    use_services(app, storage="second")
    services = services_of(app, MainServices)
    assert (services.storage, services.owners) == ("second", "kept")


def test_no_other_name_hangs_on_the_application() -> None:
    """A name on ``app.state`` has no type, and nothing says when it is missing."""
    package = Path(process_services.__file__).parents[1]
    users = {path for path in package.rglob("*.py") if "app.state" in path.read_text()}
    assert users == {Path(process_services.__file__)}
