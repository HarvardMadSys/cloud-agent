"""Values for the settings as they are declared, for tests that take each of them."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any

from cloud_agent.setting_definition import InvalidSetting

if TYPE_CHECKING:
    from cloud_agent.setting_definition import Setting


def another_value(setting: Setting) -> Any:
    """A value that ``setting`` takes and that is not its default."""
    if setting.kind == "integer":
        return setting.default + 1
    texts = ("other.example.org", "https://other.example.org/v1", "OTHERKEYIDEXAMPLE123")
    for text in (*setting.choices, *texts):
        with contextlib.suppress(InvalidSetting):
            if text != setting.default:
                return setting.validate(text)
    raise AssertionError(f"No other value for {setting.key}")
