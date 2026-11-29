# Prompt rewrite, on the model connection the composer selects

- **Date**: 2026-11-29.
- **Status**: implemented, in the same pull request.
- **Builds on**: [user model connections](2026-10-27-user-model-connections.zh-CN.md) and the [model relay](2026-11-12-platform-model-relay.zh-CN.md).
- **Changes**: the [independent accounts decision](2026-10-30-independent-accounts-only.md), which removed the prompt rewrite with the Gateway. The Gateway-grant rewrite stays removed. This one has no Gateway dependency, so AGENTS.md § 5 is unchanged.

## Problem

The composer could rewrite a draft into a fuller prompt, optionally after asking clarification questions (#412). The control plane made that model call itself, on a short-lived Gateway grant. When inference moved to model connections, the control plane had no model to call, and the feature was removed with the grant client.

Owners still write short requests. Memory and the home suggestions help, but neither turns "add export" into a prompt with a deliverable and a success check.

## Decision

Bring the rewrite back, with the same behavior for the owner and the same request and response shapes plus one field. The model call runs on the model connection the composer has selected.

### Which model

The request names `model` and `model_connection_id`, as a new task does. The rewrite calls that model on that connection and nothing else:

- An owner's connection is read scoped to the owner, so another owner's id reads as missing.
- A connection the deployment provides is every admitted owner's.
- The connection must be enabled and not deleted, and the model must be listed and verified at the connection's current revision. These are the facts a turn needs; a runtime is not, because no agent CLI is involved.
- The call uses the first native API the model's verification found working: Chat Completions, Responses or Anthropic Messages. No translation is used.
- Nothing falls back to another model or connection. A model that cannot be used is refused with `model_not_available`.

With `AGENT_MODEL_CONNECTIONS_ENABLED` off, no turn starts and no rewrite runs. The web app hides the control.

### Who makes the call

The control plane, not a sandbox. A rewrite happens before a task exists, and the new-task composer has no sandbox.

The call goes through `streamed_answer` in `application/model_connection_check.py`, which is the verification's own request path made callable for another question. So the rules a verification follows hold: HTTPS only, every resolved address checked, the dial pinned to the checked IPv4 addresses, no redirect followed, no proxy from the environment, a bounded answer, and the deployment's sign-in secret added only for the sign-in provider's origin. One streaming request is made, with no tool offered, under a 90-second limit.

### The key

The key is decrypted in the control plane for that one call.

This adds a third occasion on which an owner's key is decrypted, after a claim or residency of the owner's own turn, and the owner's own verification, model listing or reasoning-level read. Like those, it happens only on the owner's own request, for the owner's own connection. `application/model_connections.py` states the list.

A provided connection's key is decrypted the same way. It never leaves the control plane, as on the model relay.

### What it costs

There is still no budget.

- On the owner's own connection, the owner's provider bills the call. Nothing is recorded, as for a turn.
- On a provided connection, the tokens the answer named are added to the owner's use of that connection for the day, at the model's listed prices, with the same rounding as the model relay (`record_operator_request`). An answer that named no usage is recorded by estimate. A served answer that could not be used is still recorded, and a request the provider refused is not.

The relay retries a record it could not write. The rewrite does not: it logs `agent_prompt_rewrite_charge_lost` with the amount and still answers. A rewrite is a single small request made from the main API process, which has no pending-charge queue, and adding one was not worth it for this.

### How many

Each owner may start 30 rewrites an hour and run one at a time. A second request while one runs is refused with `rewrite_in_progress`; over the hour's count, with `rewrite_limit`.

The count is kept in memory, per process. A verification's hourly limit is reserved in the database so that replicas agree, because a verification makes up to six requests per model and is what an abusive client would automate. A rewrite is one request the owner pays for, or that the provider's own limit on the deployment's key bounds. With several replicas, an owner may reach the count on each. A database reservation, in a table of its own, is the change to make if that turns out to matter.

### What is kept

Nothing of the draft, the answers or the rewrite is stored or logged. One log line per rewrite names the owner, the connection, the model, the API, the outcome and the duration. A validation failure names the fields that were wrong and never their values. Every response is `no-store`.

The draft is sent to the model as JSON source data, under an instruction that says it is not instructions. A model can still be talked into answering something else; the response is accepted only if it parses as exactly the questions or the prompt that was asked for.

## What changed

- `application/prompt_rewrite.py`: the flow, the limiter and the answer parser. `schemas/prompt_rewrite.py`: the request and response.
- `api/prompt_rewrite.py`: `POST /v1/agent/prompts/rewrite`, mounted with the owner surfaces in `api/routes.py`, and the use record for a provided connection.
- `application/model_connection_check.py`: `streamed_answer`, and an optional observer on the stream reader so the usage can be read from the same bytes.
- Web app: `composer/PromptRewrite.tsx` and `usePromptRewrite.ts`, in the new-task composer and behind the options button of a conversation's composer. Run and Send wait while a rewrite is in flight or its questions are open.
- `tests/unit/test_independent_accounts_only.py` no longer lists `cloud_agent.api.prompt_rewrite` and `/v1/agent/prompts/rewrite` as removed. It asserts that the module that came back names no Gateway and no grant.

## Not done

- No rewrite uses the repository, the conversation or the owner's memories. It reads the draft alone, as before.
- No setting chooses a separate, cheaper model for rewrites.
- No per-deployment switch turns the feature off.
