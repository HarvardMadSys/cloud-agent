"""The models an owner's own vendor sign-in offers, as its agent's CLI lists them.

The host reports the list once per process as a ``lifecycle`` event of phase
:data:`MODELS_LISTED`; until then the composer offers ``default_models``. It
only decides what the owner is offered.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_shared.model_connections import MAX_MODELS, MODEL_ID

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The ``lifecycle`` phase a host reports a subscription CLI's models in.
MODELS_LISTED = "subscription_models"


def listed_models(values: Iterable[object]) -> tuple[str, ...]:
    """The model ids among ``values``, in order, once each, at most :data:`MAX_MODELS`."""
    models: list[str] = []
    for value in values:
        if not isinstance(value, str):
            continue
        model = value.strip()
        if MODEL_ID.fullmatch(model) and model not in models:
            models.append(model)
            if len(models) == MAX_MODELS:
                break
    return tuple(models)
