"""What the model relay reads of an inference request's body before it forwards it unchanged.

A large body is read in a process of its own (``api._model_relay_limits``), so only
:class:`ModelRequest` comes back, never the decoded body.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent.domain.model_usage import estimated_prompt_tokens

if TYPE_CHECKING:
    from collections.abc import Iterator

#: Body fields, case-folded, with which a routing gateway serves another model than ``model``:
#: OpenRouter's ``models`` and ``route``, Vercel AI Gateway's ``providerOptions``, and LiteLLM
#: proxy's fallbacks, ``router_settings_override``, ``user_config`` and ``extra_body``, which it
#: writes over the fields it sends the provider. No agent CLI sends them; gateways read them only
#: at the top level.
MODEL_ROUTING_FIELDS = frozenset(
    {
        "models",
        "route",
        "provideroptions",
        "fallbacks",
        "context_window_fallbacks",
        "content_policy_fallbacks",
        "router_settings_override",
        "user_config",
        "extra_body",
    }
)

#: What describes a function to the model; a parameter in it may well be called ``model``.
_FUNCTION_SCHEMAS = frozenset({"input_schema", "output_schema", "input_examples"})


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
    """Whether a tool or plugin that the provider runs names a model other than the body's.

    The items of a Responses ``input`` may declare tools too.
    """
    declared = [value for key, value in document.items() if key.casefold() in ("tools", "plugins")]
    for key, items in document.items():
        if key.casefold() == "input" and isinstance(items, list):
            declared += [
                item
                for item in items
                if isinstance(item, dict) and "tools" in map(str.casefold, item)
            ]
    allowed = (None, _named_model(document))
    return any(named not in allowed for named in _models_named(declared))


def _models_named(declared: list[Any]) -> Iterator[Any]:
    """The models that tools and plugins name, at any depth, in fields such as ``judge_model``.

    An object that repeats a field stands for itself: a gateway may keep a name dropped here.
    """
    pending = list(declared)
    while pending:
        value = pending.pop()
        if isinstance(value, list):
            pending += value
        elif isinstance(value, _Repeats):
            yield value
        elif isinstance(value, dict) and value:
            for key, setting in _settings(value):
                if key.endswith(("model", "models")):
                    yield from setting if isinstance(setting, list) else [setting]
                pending.append(setting)


def _settings(tool: dict[str, Any]) -> list[tuple[str, Any]]:
    """The fields of a tool, or of a part of one, except those that describe a function.

    ``function`` and ``parameters`` do so in a function; in a tool that the provider runs they
    are its settings.
    """
    fields = [(key.casefold(), value) for key, value in tool.items()]
    is_function = [value for key, value in fields if key == "type"] == ["function"]
    described = _FUNCTION_SCHEMAS | {"function", "parameters"} if is_function else _FUNCTION_SCHEMAS
    return [field for field in fields if field[0] not in described]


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
