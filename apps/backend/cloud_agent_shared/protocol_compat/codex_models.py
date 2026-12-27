"""The model catalog that Codex gets on a Chat Completions connection.

Codex knows some models by name, ``gpt-5.5`` and ``openai/gpt-5.6-sol`` among them, and
offers them tools in forms that only the Responses API has: freeform and hosted tools, or
every tool inside an ``additional_tools`` item of the conversation. It has no setting for
that. A catalog (``model_catalog_json``) replaces the names it knows, so with this one
each model of the connection gets the plain function tools of a model that Codex does not
know. Codex refuses an empty catalog, hence the one entry.
"""

from __future__ import annotations

import json

CATALOG = json.dumps(
    {
        "models": [
            {
                "slug": "not-a-model",
                "display_name": "not-a-model",
                "supported_reasoning_levels": [],
                "shell_type": "unified_exec",
                "visibility": "hide",
                "supported_in_api": False,
                "priority": 0,
                "support_verbosity": False,
                "truncation_policy": {"mode": "tokens", "limit": 10000},
                "experimental_supported_tools": [],
                "base_instructions": "",
            }
        ]
    }
)
