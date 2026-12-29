"""The compute values an administrator saves, as settings of the configuration.

A form's model checks its values, and a declaration on the Settings pages takes its limits from the
field. A setting is named by the form and the path of its field: ``cloudlab.project``.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, get_origin

from annotated_types import Ge, Le, MaxLen
from pydantic import BaseModel, ValidationError

from cloud_agent.domain.compute_values import (
    AutomaticDeploymentSetup,
    ChameleonDefaults,
    CloudLabAutoscalingPolicy,
    CloudLabDefaults,
    UnfitValues,
)
from cloud_agent.setting_definition import Setting

if TYPE_CHECKING:
    from pydantic.fields import FieldInfo

#: The saved SSH key every new server signs in with, the one compute value outside a form.
SSH_KEY = "ssh_connection_id"


def flattened(values: Mapping[str, Any], prefix: str = "") -> dict[str, Any]:
    """Each value by its path (``control.address``)."""
    flat: dict[str, Any] = {}
    for name, value in values.items():
        if isinstance(value, Mapping):
            flat.update(flattened(value, f"{prefix}{name}."))
        else:
            flat[f"{prefix}{name}"] = value
    return flat


def nested(values: Mapping[str, Any]) -> dict[str, Any]:
    """What :func:`flattened` was made from."""
    form: dict[str, Any] = {}
    for path, value in values.items():
        *outer, name = path.split(".")
        place = form
        for step in outer:
            place = place.setdefault(step, {})
        place[name] = value
    return form


def _leaves(model: type[BaseModel], prefix: str = "") -> dict[str, FieldInfo]:
    found: dict[str, FieldInfo] = {}
    for name, field in model.model_fields.items():
        inner = field.annotation
        if isinstance(inner, type) and issubclass(inner, BaseModel):
            found.update(_leaves(inner, f"{prefix}{name}."))
        else:
            found[prefix + name] = field
    return found


@dataclass(frozen=True)
class SettingsForm:
    """The settings one model checks together."""

    name: str
    model: type[BaseModel]
    #: Fields of the model that are no settings.
    left_out: frozenset[str] = frozenset()
    #: Lists whose first entry is tried first.
    ordered: frozenset[str] = frozenset()
    document: Literal["compute", "autoscaling"] = "compute"

    @property
    def fields(self) -> dict[str, FieldInfo]:
        """The model's fields that are settings, each by its path."""
        return {
            path: field for path, field in _leaves(self.model).items() if path not in self.left_out
        }

    def setting(self, path: str, label: str, *, key: str = "", **words: Any) -> Setting:
        """The declaration of one field, with the limits and the default of the model."""
        field = self.fields[path]
        limits = {type(rule): rule for rule in field.metadata}
        default = None if field.is_required() else field.get_default(call_default_factory=True)
        listed = get_origin(field.annotation) is list
        lowest, highest = limits.get(Ge), limits.get(Le)
        longest = None if listed else limits.get(MaxLen)
        return Setting(
            key or (f"{self.name}.{path}" if self.name else path),
            label,
            default="" if default is None else as_text(default),
            minimum=None if lowest is None else lowest.ge,
            maximum=None if highest is None else highest.le,
            maximum_length=None if longest is None else longest.max_length,
            comma_separated=listed,
            ordered=path in self.ordered,
            **{"document": self.document, "applies_to": "New servers", **words},
        )

    def stored(self, path: str, value: Any) -> Any:
        """A checked setting as the form holds it: a list for entries separated by commas."""
        if not isinstance(value, str):
            return value
        if get_origin(self.fields[path].annotation) is list:
            return [entry for one in value.split(",") if (entry := one.strip())]
        return value.strip()

    def check(self, values: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        """The values as the model writes them, and why it refuses one, by path.

        A value nobody entered is not refused: a form may be saved before it is complete.
        """
        try:
            form = self.model.model_validate(
                nested({**dict.fromkeys(self.left_out, "-"), **values})
            )
        except ValidationError as exc:
            refused = self.refused(exc)
            return dict(values), {path: refused[path] for path in refused if path in values}
        written = flattened(form.model_dump(mode="json"))
        return {path: written[path] for path in values}, {}

    def refused(self, exc: ValidationError) -> dict[str, str]:
        """Why the model refuses a value, by path: a sentence, or what is wrong with it.

        The message is empty where the model has no words of its own. A missing value is left out.
        """
        refused = {}
        for error in exc.errors(include_url=False, include_input=False):
            path = ".".join(str(step) for step in error["loc"])
            reason = error.get("ctx", {}).get("error")
            if isinstance(reason, UnfitValues):
                prefix = f"{path}." if path else ""
                refused.update({prefix + one: words for one, words in reason.problems.items()})
            elif error["type"] != "missing":
                # An entry of a list is refused with its place in it.
                path = next((one for one in self.fields if f"{path}.".startswith(f"{one}.")), path)
                refused[path] = str(reason) if error["type"] == "value_error" else ""
        return refused


CLOUDLAB = SettingsForm("cloudlab", CloudLabDefaults, ordered=frozenset({"node_types"}))
CHAMELEON = SettingsForm("chameleon", ChameleonDefaults, ordered=frozenset({"node_types"}))
#: The values the next run of Server setup starts from. Saving them starts nothing.
SERVER_SETUP = SettingsForm(
    "server_setup",
    AutomaticDeploymentSetup,
    # The run's own id, and a key that replaces the one every server has.
    left_out=frozenset({"request_id", "control.connection_id"}),
)
#: The auto-scaling policy but for what its provider is asked for, which is ``configuration``.
POOL = SettingsForm(
    "",
    CloudLabAutoscalingPolicy,
    left_out=frozenset(
        {
            "configuration",
            # Auto-scaling replaces no node.
            "renewal_policy.rotation_enabled",
            "renewal_policy.max_node_age_seconds",
            "renewal_policy.node_types",
            "renewal_policy.node_type_binding",
        }
    ),
    document="autoscaling",
)
#: Free values of the provider's template, which can hold a credential.
POOL_PARAMETERS = "configuration.bindings"
COMPUTE_FORMS = {form.name: form for form in (CLOUDLAB, CHAMELEON, SERVER_SETUP)}


def as_text(value: Any) -> Any:
    """A stored value as the configuration answers it: a list as its entries."""
    if isinstance(value, Mapping):
        return json.dumps(value, indent=2)
    return ", ".join(map(str, value)) if isinstance(value, list) else value


def default_of(key: str) -> Any:
    """What a setting of ``compute`` is until it is saved, as it is stored; ``None`` is nothing."""
    name, _, path = key.partition(".")
    if key == SSH_KEY:
        return None
    field = COMPUTE_FORMS[name].fields[path]
    return None if field.is_required() else field.get_default(call_default_factory=True)


def refusal_of(setting: Setting, message: str) -> str:
    """What the page shows when the model of a form refuses the value of ``setting``."""
    if message.endswith("."):
        return message
    if message:
        return f"{setting.full_name}: {message}."
    return f"Invalid value for {setting.full_name}. {setting.hint}".strip()


def stored_value(key: str, value: Any) -> Any:
    """A checked setting of ``compute`` as it is stored; ``None`` where the text is empty."""
    if key == SSH_KEY:
        return value or None
    name, _, path = key.partition(".")
    stored = COMPUTE_FORMS[name].stored(path, value)
    # Empty is an entry of its own where the default is not: no node types, say.
    return None if stored in ("", []) and default_of(key) in (None, "") else stored


def flattened_pool(policy: Mapping[str, Any]) -> dict[str, Any]:
    """The values of an auto-scaling policy by path; a template's parameters are one value."""
    configuration = dict(policy.get("configuration") or {})
    parameters = configuration.pop("bindings", None)
    flat = flattened({**policy, "configuration": configuration})
    if parameters:
        flat[POOL_PARAMETERS] = parameters
    return {key: value for key, value in flat.items() if value is not None}


def stored_pool_value(key: str, value: Any) -> Any:
    """A checked setting of ``autoscaling`` as it is stored; ``None`` where the text is empty."""
    if key == POOL_PARAMETERS:
        try:
            parameters = json.loads(value or "{}")
        except ValueError:
            parameters = None
        if not isinstance(parameters, dict):
            raise ValueError("Enter the template's parameters as a JSON object.")
        return parameters or None
    if key == "configuration.node_types":
        return CLOUDLAB.stored("node_types", value) or None
    if key in POOL.fields:
        value = POOL.stored(key, value)
    elif isinstance(value, str):
        value = value.strip()
    return None if value in ("", []) else value
