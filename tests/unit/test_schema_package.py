"""Every wire model resolves its annotations at runtime."""

from __future__ import annotations

import importlib
import pkgutil

from pydantic import BaseModel

from cloud_agent import schemas


def test_models_resolve_runtime_annotations() -> None:
    models = [
        value
        for info in pkgutil.iter_modules(schemas.__path__, prefix=f"{schemas.__name__}.")
        for name, value in vars(importlib.import_module(info.name)).items()
        if not name.startswith("_")
        and isinstance(value, type)
        and issubclass(value, BaseModel)
        and value.__module__ == info.name
    ]
    assert models
    for model in models:
        assert model.__pydantic_complete__, model
        assert model.model_json_schema(mode="validation")
        assert model.model_json_schema(mode="serialization")
