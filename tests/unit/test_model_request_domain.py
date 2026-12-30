"""What the model relay reads of a request body: its one model and its estimate, nothing more."""

from __future__ import annotations

import json
import pickle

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


_IMAGE = {"type": "image_generation", "model": "m2"}
_ADVISOR = {"type": "openrouter:advisor", "parameters": {"model": "m2"}}
_SCHEMA = {
    "type": "object",
    "properties": {
        "model": {"type": "string"},
        "agent": {"type": "object", "default": {"model": "m2"}},
    },
}
_FUNCTION = {"type": "function", "name": "spawn", "parameters": _SCHEMA, "output_schema": _SCHEMA}


def _names_one_model(fields: dict) -> bool:
    return read_model_request(json.dumps({"model": "m1", **fields}).encode()).names_one_model


def test_nothing_the_provider_runs_may_name_another_model() -> None:
    bodies = [
        {"tools": [{"type": "image_generation", "svg": {"model": "m2"}}]},
        {"tools": [_ADVISOR]},
        {"tools": [{"type": "openrouter:fusion", "parameters": {"analysis_models": ["m1", "m2"]}}]},
        {
            "tools": [
                {"type": "openrouter:subagent", "parameters": {"name": "a", "tools": [_ADVISOR]}}
            ]
        },
        {"tools": [{**_ADVISOR, "type": "function", "Type": "openrouter:advisor"}]},
        {"tools": [{"type": "advisor", "function": {"model": "m2"}}]},
        {"tools": [{"type": "advisor", "model": {"id": "m2"}}]},
        {"plugins": [{"id": "switchyard-router", "judge_model": "m2"}]},
        {"input": [{"type": "additional_tools", "tools": [_IMAGE]}]},
        {"input": [{"type": "configuration_update", "tools": {"add": [_IMAGE]}}]},
        {"extra_body": {"model": "m2"}},
    ]
    allowed = [fields for fields in bodies if _names_one_model(fields)]
    assert not allowed


def test_an_input_item_that_declares_its_tools_twice_is_refused() -> None:
    """Python keeps the last, a gateway may keep the first."""
    item = f'{{"type": "additional_tools", "tools": [{json.dumps(_IMAGE)}], "tools": []}}'
    body = f'{{"model": "m1", "input": [{item}]}}'.encode()
    assert not read_model_request(body).names_one_model


def test_a_function_may_describe_a_model_of_its_own() -> None:
    bodies = [
        fields
        for tools in (
            [_FUNCTION],
            [{"type": "function", "function": _FUNCTION}],
            [{"name": "Task", "input_schema": _SCHEMA, "input_examples": [{"model": "m2"}]}],
            [{"type": "namespace", "name": "mcp__agents", "tools": [_FUNCTION]}],
            [{"type": "image_generation", "model": "m1", "svg": {"model": "m1"}}],
            [{"type": ["function"], "name": "odd"}, 7],
        )
        for fields in (
            {"tools": tools},
            {"input": [{"type": "tool_search_output", "tools": tools}]},
            {"input": [{"type": "configuration_update", "tools": {"add": tools}}]},
        )
    ]
    assert not [fields for fields in bodies if not _names_one_model(fields)]


def test_what_a_body_names() -> None:
    cases = [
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
    ]
    read = [(body, read_model_request(body)) for body, *_ in cases]
    assert [(body, r.model, r.repeats_a_field, r.names_one_model) for body, r in read] == cases
