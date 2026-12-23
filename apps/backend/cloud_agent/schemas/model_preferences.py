"""Where the owner's newest turn ran, which a new task starts from."""

from __future__ import annotations

from pydantic import BaseModel


class ModelPreferenceView(BaseModel):
    """The model and connection the newest turn the owner wrote ran on."""

    last_model: str | None = None
    #: Null for a turn from before model connections.
    last_model_connection_id: str | None = None
