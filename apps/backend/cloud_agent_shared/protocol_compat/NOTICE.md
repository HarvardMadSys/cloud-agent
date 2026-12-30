# Vendored protocol kernels

The Responses ↔ Chat Completions and Anthropic Messages ↔ Chat Completions
translation kernels in this directory were copied from
[HarvardMadSys/hybridInference](https://github.com/HarvardMadSys/hybridInference)
at commit `df40a9a82a6d5a39a9ffbdfebde3650f94cb5146`, under the MIT license
reproduced in `LICENSE.hybridinference` (Copyright (c) 2026 Harvard SEAS).

| This file | Upstream file | Changes |
|---|---|---|
| `responses_chat.py` | `apps/backend/serving/responses_translator.py` | Relative imports; helpers split out (`_image_part_to_block`, `_append_input_item`, `_response_object`); the `previous_response_id` and `store` parameters, the list of dropped fields and the accessors nothing here reads are gone. **Behavior change:** streamed reasoning becomes a `reasoning` item with a summary (`_feed_reasoning`), where upstream drops it: Codex takes a stream that sends nothing for a broken one. The item is never finished and is not in the final `output`, since Codex keeps finished ones in the chat (`_close_reasoning`). **Behavior change:** white space that an answer begins with waits for its first text, and `keepalive` tells Codex of anything else the provider sends. |
| `messages_chat.py` | `apps/backend/serving/adapters/anthropic_translator.py` | Relative import; helpers split out (`_split_inline_system`, `_bucket_block`, and the stream translator's block handling); `extract_anthropic_usage_from_sse` (Gateway billing), the input-token estimate, the `usage` property and the `user` and `reasoning_effort` parameters are gone. **Behavior change:** an image in a `tool_result` is kept as an image part (`_tool_result_images`) instead of the `[image]` placeholder; the ported test `test_request_tool_result_image_block_is_kept_not_replaced` asserts the new behavior. **Behavior change:** the stream translator holds text that arrives inside a tool call's arguments until they are whole, instead of splitting the call (`_arguments_whole`); upstream has since fixed the same fault its own way. **Behavior change:** a stream that called a tool and finished with `stop` ends with `tool_use`, as the non-streamed answer does upstream. |
| `_messages.py` | `apps/backend/serving/utils/messages.py` | None. |
| `_token_utils.py` | `apps/backend/serving/utils/token_utils.py` | `extract_reasoning_tokens` and `extract_cache_tokens` rewritten over one lookup helper (`_first_int`, `_nested_cache_read`), same lookups in the same order. |

What the translators send and return is upstream's, except for the behavior
changes above. The upstream regression tests, ported for what is still here,
live in `tests/unit/protocol_compat/test_*_upstream.py` and must keep passing.

Not vendored: `serving/adapters/claude_format.py` (the opposite direction,
a Chat client calling a Claude upstream) and `serving/utils/tokens.py`
(tiktoken estimates, which no path here needs). The Gateway's HTTP routers,
authentication, persistence, routing and billing are not part of this
package and are never imported.

**This is a copy, not a shared dependency.** The HybridInference repository
was not changed or published for it. To take an upstream fix: diff the
upstream file at its new commit against the commit above, apply the change
here by hand, keep the split helpers, update the commit in this file, and run
the ported tests plus `tests/unit/protocol_compat/`.

Everything else here is Cloud Agent's own: `gate.py` (refuses a request for
what a Chat upstream cannot do), `history.py` (makes text of the entries of a
conversation that have no Chat form, or leaves them out), `codex_models.py`
(the model catalog Codex starts with here), `stream.py` (never reports
success for an upstream stream that did not finish, and numbers the tool calls
of one that leaves out or repeats their `index`), `refusals.py` (recognizes a
refusal for a full context or for images), `namespaces.py` and
`tool_images.py` (a tool's images, carried in the user message after its tool
messages, since a tool message holds text only, or left out for a model that
reads none). The
member-private launcher and loopback service, which do the I/O, are the host's
`cloud_agent_host/loopback/protocol_translator.py`; the helper zipapp carries it with
this package. See
"Owner model connections" in `docs/developer/operations.md`.
