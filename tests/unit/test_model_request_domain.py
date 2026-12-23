"""What the model relay reads of a request body: its one model and its estimate, nothing more."""

from __future__ import annotations

import json
import pickle

import pytest

from cloud_agent.domain.model_request import ModelRequest, read_model_request
from cloud_agent.domain.model_usage import estimated_prompt_tokens


def test_a_body_is_read_for_its_model_and_its_estimate() -> None:
    document = {"model": "m1", "messages": [{"role": "user", "content": "hello " * 50}]}
    body = json.dumps(document).encode()
    read = read_model_request(body)
    assert read == ModelRequest(
        model="m1",
        repeats_a_field=False,
        names_one_model=True,
        estimated_tokens=estimated_prompt_tokens(document),
    )
    # The lane's process sends back what it read, never the decoded body.
    assert pickle.loads(pickle.dumps(read)) == read


@pytest.mark.parametrize(
    ("body", "model", "repeats", "one_model"),
    [
        # Python keeps the last of a repeated field; a gateway may keep the first.
        (b'{"model": "m1", "model": "m2"}', "m2", True, False),
        # Go reads ``Model`` as ``model``.
        (b'{"model": "m1", "Model": "m2"}', "m1", False, False),
        (b'{"model": "m1", "FALLBACKS": ["m2"]}', "m1", False, False),
        # Below the top level nothing is a gateway's to read.
        (b'{"model": "m1", "x": {"model": "m2", "model": "m3"}}', "m1", False, True),
        # A tool the provider runs may name a model of its own, billed to the same key.
        (b'{"model": "m1", "tools": [{"type": "advisor", "model": "m2"}]}', "m1", False, False),
        (b'{"model": "m1", "Tools": [{"type": "advisor", "Model": "m2"}]}', "m1", False, False),
        (b'{"model": "m1", "tools": [{"model": "m2", "model": "m1"}]}', "m1", False, False),
        (b'{"model": "m1", "tools": [{"type": "advisor", "model": "m1"}, 7]}', "m1", False, True),
        # A function's parameter called ``model`` names none.
        (
            b'{"model": "m1", "tools": [{"name": "Task", "input_schema": {"properties": '
            b'{"model": {"type": "string"}}}}, {"type": "function", "function": {"parameters": '
            b'{"properties": {"model": {"enum": ["m2"]}}}}}]}',
            "m1",
            False,
            True,
        ),
        (b'{"model": 7}', None, False, True),
        (b"not json", None, False, False),
        (b"[" * 50_000 + b"]" * 50_000, None, False, False),
    ],
    ids=[
        "repeated",
        "other-case",
        "fallbacks",
        "nested",
        "tool-other-model",
        "tool-other-case",
        "tool-names-two",
        "tool-same-model",
        "tool-parameter",
        "model-not-text",
        "not-json",
        "nested-too-deep",
    ],
)
def test_what_a_body_names(body, model, repeats, one_model) -> None:
    read = read_model_request(body)
    assert (read.model, read.repeats_a_field, read.names_one_model) == (model, repeats, one_model)
