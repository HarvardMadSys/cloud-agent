# A secret for the sign-in provider, kept out of the sandbox

- **Date**: 2026-11-29.
- **Status**: implemented, in the same pull request.
- **Builds on**: [signing in at a model provider for a key](2026-11-28-model-provider-sign-in.md) and the [model relay](2026-11-12-platform-model-relay.zh-CN.md).
- **Changes**: AGENTS.md § 5 (condition 1 of the sign-in exception) and § 7 (which keys a sandbox holds, and what the model relay forwards).

## Problem

A provider may want to serve some models to this deployment's tasks and to nobody else. The HybridInference Gateway does this with *reserved models*: a model reserved for an application is served only to a request that proves it comes from that application.

The owner's key cannot be that proof. Sign-in gives each owner an ordinary key on their own provider account. The owner can read it at the provider, and a sandbox on an owner connection holds it, where repository code and the agent can read it and send it out. The same key then works from any other program.

So the provider issues the deployment a secret, and serves a reserved model only to a request that carries both the owner's key and the secret, in the `X-Application-Secret` header. The secret proves something only while no owner and no sandbox holds it.

## Decision

One optional Admin setting, `model_sign_in.secret`, in the `Model sign-in` category. It is stored as a secret, takes at least 32 bytes of printable characters, and has no environment variable. Sign-in works without it.

While it is set, two things hold for every owner connection whose Base URL is on the origin of `model_sign_in.base_url` (scheme, host and port), whether sign-in made the connection or the owner typed it:

1. **The control plane sends the secret with its own calls to that origin**: verification, the model listing and the reasoning-level read. A request hook on the one client those calls share adds it, decided from the URL about to be dialled. That client follows no redirects.
2. **A turn on the connection is relayed.** The claim marks the access relayed and carries no key. The member's CLI is launched at the connection's path on its host's model relay and holds its residency's `amd.` placeholder, exactly as on a connection the deployment provides. The relay forwards the request with the owner's key and the secret.

Neither the owner's key nor the secret enters the sandbox.

With the setting empty, nothing changes: an owner connection hands its key to its own turn's sandbox as before.

### Why the origin, not a flag on the connection

A saved sign-in connection cannot be told apart from one typed by hand, and an owner may edit its Base URL or key. A flag would say how the connection was made, which is not what matters. What matters is where its requests go: the secret must reach the provider's origin and nothing else, and a connection must be relayed exactly when its requests need the secret. One predicate (`application.model_sign_in_secret.secret_headers`) answers both, so they cannot disagree.

### Why the relay

The secret must be added outside the sandbox, on the path every request takes. The sandbox network reaches the public internet directly and the relays on its own bridge, and nothing else. The model relay is the only hop that is outside the sandbox, already fenced per residency, already limited to inference and listing paths, and already holds a key the sandbox does not.

A short-lived credential minted per turn was not chosen. It would be a per-turn grant from the provider, which § 5 removed.

## What changes

**Shared vocabulary.** `ModelConnectionAccess` allowed `relayed` only for a provided connection. It now requires it for one and allows it for an owner's. A host capability, `model-relay-owner-v1`, says a host accepts that. A host with a model relay advertises it beside `model-relay-v1`.

**Claim and residency.** `connection_access` marks an owner connection relayed when `keeps_key_from_sandbox(base_url)`, and then does not decrypt its key. A claim for a relayed owner connection needs both relay capabilities; a host without them gets the claim back. The residency's credential is the placeholder. The residency is still bound as an owner connection, so a change to the connection finds and closes the process as before. No scan copy of the key is kept for a relayed residency, because the group is handed no key.

`inference_relayed` is part of the member process's fixed launch. Setting or clearing the secret therefore starts a new process on the connection's next turn.

**The model relay.** The caller lookup now also reads an owner's own connection, scoped to the owner of the turn the placeholder speaks for. For one:

- the key is decrypted with the owner connection cipher;
- the secret is added when the connection's Base URL is on the provider's origin, after the client's headers, so nothing a sandbox sends stands in for it;
- nothing is recorded as use: the owner's provider bills the owner;
- the provider's answer is relayed as it is, a 401 included. The key is the owner's.

The fence, the path allowlist, the model check and the header allowlist are unchanged. A process started relayed keeps working if the secret is cleared while it runs: its requests go on with the owner's key and no secret.

**The control plane's own calls.** `model_connection_check._client` installs the request hook.

## AGENTS.md § 5

The sign-in exception's first condition said the flow "sends the provider no Cloud Agent identity (no email or account id)". The secret is not an owner's identity: it is the same for every owner and says nothing of who they are here. It does identify the deployment, which the provider already learned from the callback's host. Condition 1 now says so in those words.

The other conditions stand:

- Admission never depends on it. A provider that refuses the secret refuses the reserved models; sign-in to Cloud Agent and adding a connection by hand are untouched.
- No turn's start or continuation calls the sign-in flow. A turn's own inference requests carry the secret, as they carry the key.
- The header name and the secret are configuration through a neutral contract. No Gateway client is used and none of the retired names.

## AGENTS.md § 7

- "A member sandbox holds its owner's provider key" stays true for every owner connection except one to the sign-in provider while the secret is set. That one is relayed.
- The model relay "refuses any credential but its own placeholder" stays true. What changes is whose key it adds: the deployment's on a provided connection, the owner's on a relayed owner connection. Nothing falls back between the two.
- The secret is a platform-held credential and never enters a sandbox, like the others.

## Risks accepted

- **A program in the sandbox can use the relay.** Whatever an owner runs in their sandbox during a running turn can send requests through the relay, and the provider serves them as this deployment's. The same is already accepted for provided models. It ends with the turn, is attributed to the owner, and spends the owner's own quota.
- **Any connection to the provider's origin gets the secret.** An owner who types a connection to that origin with another key of theirs reaches the reserved models only if the provider accepts that key for them. The Gateway does not: it also requires a key the application created.
- **Relayed turns need a host with a model relay.** While the secret is set, a turn on such a connection waits for one. A deployment with no relay host should not set the secret.
- **The control plane carries those turns' inference traffic.** It did not before, for owner connections.

## Rollout

Hosts first, as always. A host of the release before refuses a relayed owner connection at launch, so the claim is gated on `model-relay-owner-v1` and such a host gets it back. Set the secret only after the hosts with a model relay run this release.

At the provider: register the secret for this deployment's callback host. On the HybridInference Gateway that is `API_KEY_AUTHORIZATION_APPLICATION_SECRETS`, beside `API_KEY_AUTHORIZATION_RESERVED_MODELS`. Then add the reserved model ids to `model_sign_in.models`, or let owners add them to their connection.
