"""An owner's saved display profile, as the store returns it."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

#: The companions an owner can choose from, in the order they are offered.
CompanionSpecies = Literal[
    "pikachu", "bulbasaur", "charmander", "squirtle", "eevee", "gengar", "jigglypuff"
]


class ProfileView(BaseModel):
    """An owner's saved display fields and their current revision."""

    first_name: str = ""
    last_name: str = ""
    image_data_url: str | None = None
    #: The companion the owner chose. Until then the account has the one its id gives it.
    companion: CompanionSpecies | None = None
    revision: int = 0
