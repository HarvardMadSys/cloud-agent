"""The models an owner's own vendor sign-in offers, as its agent's CLI lists them.

No administrator lists the models of a subscription. The CLI the owner signed
in to knows which models their plan offers, and says so when its session
starts: Claude Code in its ``initialize`` answer, Codex in ``model/list``,
and an ACP agent (Grok Build, Muse Code, Antigravity) in the model option of
its session. The host reports that list once per process, as a ``lifecycle``
event of phase :data:`MODELS_LISTED`, and the control plane keeps it for the
owner and agent. Until an owner's first turn on a subscription reports one,
the composer offers the vendor's ``default_models``.

The list is the CLI's word about the owner's own plan, so it only decides
what the owner is offered. Nothing else is read from it: a model the plan
does not include fails in the turn with the vendor's answer, as before.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_shared.model_connections import MAX_MODELS, MODEL_ID

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The ``lifecycle`` phase a host reports a subscription CLI's models in.
MODELS_LISTED = "subscription_models"


def listed_models(values: Iterable[object]) -> tuple[str, ...]:
    """The model ids among ``values``, in their order, once each, at most :data:`MAX_MODELS`.

    Anything that is not a model id is skipped, so one odd entry in what a
    CLI lists drops only itself.
    """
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


__all__ = ["MODELS_LISTED", "listed_models"]
