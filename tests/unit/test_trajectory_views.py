"""The API's types for spans say what the model does."""

from __future__ import annotations

from typing import get_type_hints

from cloud_agent.schemas.trajectory import SpanFacts
from cloud_agent_shared.trajectory.facts import FACTS, known_facts

_EXAMPLES = {int: 1, bool: True, str: "a", list[int]: [1]}


def test_the_api_names_every_fact_with_the_type_that_is_stored() -> None:
    declared = get_type_hints(SpanFacts)

    assert set(declared) == set(FACTS) - {"member_window"}
    for name, type_ in declared.items():
        assert known_facts({name: _EXAMPLES[type_]}) == {name: _EXAMPLES[type_]}, name
