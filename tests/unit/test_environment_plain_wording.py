"""A variable that is not a Secret is called Plain wherever the owner meets it.

The variable editor and the .env import offer each variable as a Secret or
Plain (the frontend's ``environment.ordinary``). Two refusals, which the API
answers with word for word, called it Ordinary instead, a word the owner meets
nowhere else.
"""

from __future__ import annotations

import pytest

from cloud_agent_shared.environment import (
    EnvironmentInputError,
    VariableEdit,
    parse_env,
    validate_secret,
)


def test_a_short_secret_is_refused_with_the_type_it_may_be_marked_instead() -> None:
    with pytest.raises(EnvironmentInputError) as refused:
        validate_secret("DEBUG", "1", True)
    assert str(refused.value) == (
        "Secret DEBUG must contain at least 8 characters; mark it Plain only if it is not sensitive"
    )
    # A saved variable's edit is refused the same way.
    with pytest.raises(ValueError, match="mark it Plain only if it is not sensitive"):
        VariableEdit(name="DEBUG", value="1")


def test_an_import_names_the_type_of_a_variable_it_does_not_hold() -> None:
    with pytest.raises(EnvironmentInputError) as refused:
        parse_env("DEBUG=1", ordinary_names=["MISSING"])
    assert str(refused.value) == "Each variable marked Plain must be in this import"
