"""What the model relay reads of an inference request's body before it forwards it.

Pure rules, no I/O. The relay forwards a body unchanged. It reads it only to
check the one model the body names, and to estimate its input for when the
answer names no usage (``domain.model_usage``). A large body is read in a
process of its own (``api._model_relay_limits``), so what comes back is only
:class:`ModelRequest`, never the decoded body: the relay holds no more than
the bytes it forwards.

See "Provided models" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from cloud_agent.domain.model_usage import estimated_prompt_tokens

#: Body fields with which a routing gateway serves another model than the
#: top-level ``model``: OpenRouter's ``models`` and ``route``, and LiteLLM
#: proxy's per-request ``fallbacks``, ``context_window_fallbacks`` and
#: ``content_policy_fallbacks`` (as their request-body documentation lists them
#: in 2026-12), the ``router_settings_override`` its proxy also reads those
#: three from, and its ``user_config``, from which the proxy builds a router of
#: the request's own with whatever model list it carries (as LiteLLM 1.112's
#: proxy reads them). No agent CLI sends them. Checked only at the top level,
#: which is the only place a gateway reads them, in any letter case
#: (:func:`names_one_model`); a gateway that adds another such field belongs
#: here.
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
    #: Whether a top-level field is written more than once.
    repeats_a_field: bool
    #: Whether the top-level fields name a model only as ``model``, once.
    names_one_model: bool
    #: The request's text as input tokens: what is recorded as its input
    #: when the answer names none.
    estimated_tokens: int


def read_model_request(body: bytes) -> ModelRequest:
    """What the relay needs of ``body``, decoded and let go of here."""
    document, keys = _decoded(body)
    return ModelRequest(
        model=_named_model(document),
        repeats_a_field=len(set(keys)) != len(keys),
        names_one_model=names_one_model(keys),
        estimated_tokens=estimated_prompt_tokens(document),
    )


def names_one_model(keys: list[str]) -> bool:
    """Whether a body's top-level ``keys`` name a model only as ``model``, and once.

    The relay reads the exact name, and forwards the body unchanged to a
    gateway that may not: Go's ``encoding/json`` fills a field from any letter
    case of its name (``Model``, ``FALLBACKS``, a long s for an ``s``), so the
    names are compared case-folded.
    """
    folded = [key.casefold() for key in keys]
    return folded.count("model") == 1 and MODEL_ROUTING_FIELDS.isdisjoint(folded)


def _decoded(body: bytes) -> tuple[Any, list[str]]:
    """A request body as JSON, and the keys of its top-level object as written.

    The keys keep every repeat, in order, where the decoded object keeps only
    the last of each. They are ``[]`` when the top level is not an object, and
    the whole is ``(None, [])`` when the body is not JSON, or is nested too
    deep to read.
    """
    written: list[tuple[str, Any]] = []

    def members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        nonlocal written
        # Objects are decoded innermost first, so the top-level one comes last.
        written = pairs
        return dict(pairs)

    try:
        document = json.loads(body, object_pairs_hook=members)
    except (ValueError, RecursionError):
        return None, []
    return document, [key for key, _ in written] if isinstance(document, dict) else []


def _named_model(document: Any) -> str | None:
    """The top-level ``model`` of a decoded request body; ``None`` when it names none."""
    model = document.get("model") if isinstance(document, dict) else None
    return model if isinstance(model, str) and model else None


__all__ = ["MODEL_ROUTING_FIELDS", "ModelRequest", "names_one_model", "read_model_request"]
