"""What the model relay reads of an inference request's body before it forwards it unchanged.

A large body is read in a process of its own (``api._model_relay_limits``), so only
:class:`ModelRequest` comes back, never the decoded body.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from cloud_agent.domain.model_usage import estimated_prompt_tokens

#: Body fields with which a routing gateway serves another model than ``model``: OpenRouter's
#: ``models`` and ``route``, and LiteLLM proxy's fallbacks, ``router_settings_override`` and
#: ``user_config``. No agent CLI sends them; gateways read them only at the top level.
MODEL_ROUTING_FIELDS = frozenset(
    {
        "models",
        "route",
        "fallbacks",
        "context_window_fallbacks",
        "content_policy_fallbacks",
        "router_settings_override",
        "user_config",
    }
)


@dataclass(frozen=True)
class ModelRequest:
    """What the relay reads of an inference request's body."""

    #: The top-level ``model``; ``None`` when the body is not JSON or names none.
    model: str | None
    repeats_a_field: bool
    names_one_model: bool
    #: Recorded as the input when the answer names no usage.
    estimated_tokens: int


def read_model_request(body: bytes) -> ModelRequest:
    """What the relay needs of ``body``."""
    document, keys = _decoded(body)
    return ModelRequest(
        model=_named_model(document),
        repeats_a_field=len(set(keys)) != len(keys),
        names_one_model=names_one_model(document, keys),
        estimated_tokens=estimated_prompt_tokens(document),
    )


def names_one_model(document: Any, keys: list[str]) -> bool:
    """Whether a body names a model only as its top-level ``model``, and once.

    ``keys`` are the top-level ones, repeats kept. A tool that a provider runs may name a model
    of its own (Anthropic's advisor, OpenAI's image generation), billed to the same key.

    Compared case-folded: a gateway may fill a field from any letter case of its name (Go's
    ``encoding/json`` does).
    """
    folded = [key.casefold() for key in keys]
    return (
        folded.count("model") == 1
        and MODEL_ROUTING_FIELDS.isdisjoint(folded)
        and not _a_tool_names_another_model(document)
    )


class _Repeats(dict[str, Any]):
    """An object of a body that names a key twice; a gateway may keep the other value."""


def _a_tool_names_another_model(document: dict[str, Any]) -> bool:
    """Whether an entry of ``tools`` has a ``model`` of its own, other than the body's.

    Only the entry's own field: a function's schema may describe a parameter called ``model``.
    """
    allowed = (None, *(value for key, value in document.items() if key.casefold() == "model"))
    return any(
        isinstance(tool, _Repeats)
        or any(key.casefold() == "model" and value not in allowed for key, value in tool.items())
        for key, tools in document.items()
        if key.casefold() == "tools" and isinstance(tools, list)
        for tool in tools
        if isinstance(tool, dict)
    )


def _decoded(body: bytes) -> tuple[Any, list[str]]:
    """A body as JSON and its top-level keys, repeats kept; ``(None, [])`` if unreadable."""
    written: list[tuple[str, Any]] = []

    def members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        nonlocal written
        # Objects are decoded innermost first, so the top-level one comes last.
        written = pairs
        fields = dict(pairs)
        return fields if len(fields) == len(pairs) else _Repeats(fields)

    try:
        document = json.loads(body, object_pairs_hook=members)
    except (ValueError, RecursionError):
        return None, []
    return document, [key for key, _ in written] if isinstance(document, dict) else []


def _named_model(document: Any) -> str | None:
    model = document.get("model") if isinstance(document, dict) else None
    return model if isinstance(model, str) and model else None
