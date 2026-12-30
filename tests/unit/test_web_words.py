"""The web app has words for the codes the service sends, and finds its sentences by their text.

These compare the two sides here because a change of the service alone does not run the web app's
own tests. This tier runs whichever side changed.
"""

from __future__ import annotations

import ast
import inspect
import re
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from tests.support.saved_settings import adopt_settings

from cloud_agent.application.compute import compute_autoscale, compute_pool_readiness
from cloud_agent.domain import slot_limit
from cloud_agent.domain.compute_forms import COMPUTE_FORMS
from cloud_agent.ports.errors import ConflictCode
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent.settings_pages import SETTINGS_PAGES
from cloud_agent.storage.repositories.compute import autoscaling
from cloud_agent.storage.repositories.compute.autoscaling import AutoscalingMixin

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import ModuleType

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "apps/backend"
DICTIONARIES = REPO / "apps/frontend/src/lib/i18n/dictionaries"
POOL_NEEDS = REPO / "apps/frontend/src/app/(agents)/admin/settings/poolNeeds.ts"
IN_ORDER = REPO / "apps/frontend/src/app/(agents)/admin/settings/inOrder.ts"
AUTOSCALING_WORDS = REPO / "apps/frontend/src/app/(agents)/admin/hosts/autoscalingWords.ts"

MCP_PRESETS = ("cloud_agent/api/mcp_connections.py", "cloud_agent/mcp/sandbox_servers.py")
SENTENCES_OF = {
    "mcpService.ts": (
        *MCP_PRESETS,
        "cloud_agent/api/mcp_authorization.py",
        "cloud_agent/api/mcp_oauth_callback_checks.py",
        "cloud_agent/mcp/oauth_authorization.py",
        "cloud_agent/mcp/config_import.py",
        "cloud_agent/mcp/server_words.py",
        "cloud_agent/mcp/oauth.py",
    ),
    "forkRefused.ts": (
        "cloud_agent/application/session_fork.py",
        "cloud_agent_host/driver_errors.py",
        "cloud_agent_host/supervisor/workspace_copy.py",
    ),
}
#: Sentences of a host that has not been updated. The service itself says them no more.
EARLIER = {"fork.refused.pointUnknownEarlier"}


def _python(path: str) -> str:
    """A module's source, with each string that is written over several lines put together."""
    source = re.sub(r'"\s*\n\s*f?"', "", (BACKEND / path).read_text())
    return "\n".join(
        source.replace("{credentials}", credentials)
        for credentials in ("client id", "client id and secret")
    )


def _dictionary(name: str) -> dict[str, str]:
    """The English of one of the web app's dictionaries, by key."""
    source = (DICTIONARIES / name).read_text()
    entries = re.findall(r"""'([\w.]+)':\s*('(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")""", source)
    # An entry written in another way would go unread, and with it unchecked.
    assert len(entries) == len(re.findall(r"^  \S+:(?:\s|$)", source, re.M)), name
    return {key: ast.literal_eval(text) for key, text in entries}


def _map_keys(name: str) -> set[str]:
    """The codes that one of the maps of auto-scaling's words has."""
    source = AUTOSCALING_WORDS.read_text()
    block = re.search(rf"^export const {name}\b[^=]*= \{{\n(.*?)^\}};", source, re.S | re.M)
    assert block is not None, name
    return set(re.findall(r"^  (\w+):", block.group(1), re.M))


def _found(pattern: str, *functions: ModuleType | Callable[..., object]) -> set[str]:
    codes = {code for one in functions for code in re.findall(pattern, inspect.getsource(one))}
    assert codes, pattern
    return codes


@pytest.mark.parametrize("dictionary", SENTENCES_OF)
def test_the_web_app_has_each_sentence_as_the_service_says_it(dictionary: str) -> None:
    service = "\n".join(map(_python, SENTENCES_OF[dictionary]))
    sentences = _dictionary(dictionary)
    assert len(sentences) > 10
    unsaid = {key for key, text in sentences.items() if f'"{text}"' not in service}
    assert unsaid == EARLIER & sentences.keys()


def test_every_mcp_preset_is_described_in_the_readers_language() -> None:
    presets = "\n".join(map(_python, MCP_PRESETS))
    descriptions = set(re.findall(r'"description": \(?\s*"([^"]+)"', presets))
    assert len(descriptions) > 5
    assert descriptions <= set(_dictionary("mcpService.ts").values())


def test_each_step_that_autoscaling_is_refused_has_its_reason() -> None:
    raised = _found(
        r"ConflictCode\.([A-Z_]+)",
        AutoscalingMixin.create_autoscale_allocation_operation,
        AutoscalingMixin.queue_autoscale_retire,
        AutoscalingMixin._require_verified_connections,
        AutoscalingMixin._decided_policy,
    )
    # Raised below them, and what the controller writes for a refusal without words.
    codes = {ConflictCode[name] for name in raised} | {ConflictCode.IDEMPOTENCY_CONFLICT}
    recorded = {str(code) for code in codes - compute_autoscale._STALE_VIEW} | {"action_refused"}
    assert _map_keys("REFUSED") == recorded


def test_each_limit_that_autoscaling_cannot_confirm_has_its_reason() -> None:
    controller = compute_autoscale.CloudLabAutoscaler
    codes = (
        _found(r'return "([a-z_]+)"', autoscaling._slot_fence, autoscaling._slot_host_refusal)
        | _found(r'"refused", "([a-z_]+)"', AutoscalingMixin.apply_cloudlab_autoscaling_slot_target)
        | _found(
            r'blocker = "([a-z_]+)"',
            compute_autoscale._host_slot_target,
            controller._size_owned_hosts,
        )
        | _found(r'return None, "([a-z_]+)"', slot_limit)
    )
    # The page says this one apart: no limit is checked, and none is refused.
    assert _map_keys("UNSET") == codes - {"autoscaling_inactive"}


def test_the_page_takes_the_controller_to_be_away_as_soon_as_the_service_does() -> None:
    minutes = re.search(r"WATCH_GAP_MS = (\d+) \* 60_000", AUTOSCALING_WORDS.read_text())
    assert minutes is not None
    assert timedelta(minutes=int(minutes.group(1))) == compute_pool_readiness._WATCH_GAP


def test_the_page_names_each_value_that_a_provider_needs_for_auto_scaling(monkeypatch) -> None:
    adopt_settings(monkeypatch, {"compute.cloudlab_api_url": "https://portal.example.org"})
    registry = build_registry(resolver=SimpleNamespace(), transport=SimpleNamespace())
    # The others are refused at their own setting when they are empty.
    needed = {
        provider: [
            key
            for field in registry.get(provider).fields
            if field.get("required")
            and "provision" in field.get("modes", ("provision",))
            and (key := field["key"]) in form.fields
            and not form.check({key: ""})[1]
        ]
        for provider, form in COMPUTE_FORMS.items()
        if provider != "server_setup"
    }
    block = re.search(
        r"^const ASKED_FOR\b[^=]*= \{\n(.*?)^\};", POOL_NEEDS.read_text(), re.S | re.M
    )
    assert block is not None
    written = re.findall(r"^  (\w+): \[([^\]]*)\],$", block.group(1), re.M)
    assert {name: sorted(re.findall(r"'(\w+)'", keys)) for name, keys in written} == {
        provider: sorted(keys) for provider, keys in needed.items() if keys
    }


def test_the_page_knows_each_setting_that_must_not_exceed_another() -> None:
    block = re.search(
        r"^const APPLICATION\b[^=]*= \[\n(.*?)^\];", IN_ORDER.read_text(), re.S | re.M
    )
    assert block is not None
    written = re.findall(r"^  \['([\w.]+)', '([\w.]+)'\],$", block.group(1), re.M)
    assert set(written) == {
        (pair.smaller, pair.larger) for page in SETTINGS_PAGES for pair in page.ordered
    }
