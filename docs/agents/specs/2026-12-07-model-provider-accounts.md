# Setting up models in one click, where the provider makes the account

- **Date**: 2026-12-07. **Status**: implemented in the same pull request.
- **Changes**: [AGENTS.md § 5](../../../AGENTS.md#5-permanent-rules), condition 1 of
  [model provider sign-in](2026-11-28-model-provider-sign-in.md#agentsmd--5): the provider may
  now be sent one value per owner, a random handle, where before it was sent nothing that told
  owners apart. The owner asked for this, on the condition that a provider account is never
  matched to anyone by email.
- **Changed by**: [separate, linked accounts](2026-12-29-separate-linked-accounts.md): where the
  provider also signs people in, the account made here is linked to its owner, and the handle can
  stand for an account the owner linked.
- **Builds on**: [model provider sign-in](2026-11-28-model-provider-sign-in.md), whose
  verification, save and egress handling this reuses, and the application secret
  ([operations](../../developer/operations.md#models-the-provider-keeps-for-this-deployment)).

## What and why

With model sign-in, a new owner who wants to run a task leaves for the provider's page, signs up
there, approves a key and comes back. Where one operator runs both services, that trip is a
second sign-up for no reason the owner can see. This lets the provider make the owner's account
itself: **Set up models** in the composer or on **Settings → Models** is one click, the owner
never leaves Cloud Agent, and what is saved is the same verified connection a sign-in saves, on a
provider account of the owner's own.

It stays one click rather than happening at approval, because a connection is verified and saved
on the owner's explicit action ([AGENTS.md § 7](../../../AGENTS.md#owner-model-connections)),
and an owner who never runs a task should not cost the provider an account.

## The provider contract

One request, from the control plane, to the **Account creation URL**:

```http
POST <account URL>
X-Application-Secret: <the application secret>
Content-Type: application/json

{"application": "<web app host>", "handle": "<handle>"}
```

answered `200` or `201` with `{"key": "<API key>"}`. Any other answer saves nothing and tells
the owner to try again later; a refusal here is configuration or a limit, never something the
owner can fix.

- **`application`** is the host of the web app URL, as a sign-in's callback names it. The
  provider checks the secret against the secrets it holds for that application, in constant
  time, and makes accounts only for applications its operator allowed to.
- **`handle`** stands for the owner at the provider: 43 URL-safe characters from
  `secrets.token_urlsafe(32)`, made on the owner's first setup, kept in
  `agent_model_account_handles`, and sent unchanged after. The provider binds the account it
  makes to `(application, handle)` and comes back to it on every later request. It never looks
  an account up by anything else, so no request can reach an account someone made by signing up.
- **One key per account.** The provider issues a fresh key and revokes the account's earlier keys
  for that application. A key whose connection was deleted, or whose verification failed, is dead
  as soon as the owner sets up again.
- The URL must be on the inference Base URL's origin, the only place the secret goes. Otherwise,
  or without the secret, nothing is offered. The call is made as the key exchange's is: public
  HTTPS only, pinned, no redirects, bounded in size, and over within a minute in all however the
  provider paces its answer.

## Cloud Agent

`POST /v1/agent/model-sign-in/account` (`application.model_sign_in.create_account`):

1. The provider is configured for accounts and the feature is on, as for a sign-in.
2. The owner's setup claim (`claimed_until`, ten minutes at most): a second setup by the same
   owner is refused with 409 `model_sign_in_in_progress` until the first ends. Without it, two
   setups at once would each be issued a key, and the later key would revoke the key the earlier
   one saves.
3. Inside the claim, as a sign-in does before its exchange: no connection already uses the
   provider's Base URL, the configured models not already on another connection, and the owner's
   hourly checks, reserved.
4. The request above, then verification and save as for a sign-in. The claim is given back
   however the setup ends. A model that is asleep at the provider holds its check for a minute,
   so the connection is saved with the first model an agent can use and the others join it as
   they pass (`application.growing_connection`). Nothing is listed before its own checks pass.
5. The whole setup ends within seven minutes (`SETUP_SECONDS`), before its claim does: the
   request takes a minute at most and verification four, so no setup still running can be issued
   a key after a second one took over. The claim carries its own end, and the release names it,
   so a setup gives back only its own claim and never a later one's.

Both this and the sign-in's `finish` can answer as a stream (`Accept: text/event-stream`): a
`progress` event for each stage, `{"stage": "key"}` and then `{"stage": "models"}` with each
model's state and the models saved so far, and the plain answer last. The web app shows them in
place of the button. A second press, or another tab, that is refused with
`model_sign_in_in_progress` follows the first setup by reading the connections.

The offer (`ModelSignInOffer.creates_account`) tells the web app to show **Set up models**
instead of **Create or link a *provider* account**. Neither the button nor its text names the
provider. The saved connection is named after it, as a sign-in's is, so the owner can see where
their models come from. With an account URL set, the sign-in routes refuse.

## AGENTS.md § 5

The four conditions of [model provider sign-in](2026-11-28-model-provider-sign-in.md#agentsmd--5)
still hold, with condition 1 widened by one value:

1. It only obtains the owner's key. It signs no one in to Cloud Agent. Besides the deployment's
   host and secret, the provider is sent one handle per owner: random, made for this alone,
   stored nowhere else, and the same on every setup. It tells the provider that two requests come
   from the same owner, which it needs to come back to the account it made. It says nothing about
   who the owner is here: no email, name, phone, login name or account id, and nothing derived
   from them.
2. Admission never depends on it. A provider that is down or refuses blocks neither sign-in to
   Cloud Agent nor adding a connection by hand.
3. No turn's start or continuation calls it, and the provider never calls Cloud Agent.
4. It is configured by URL through this neutral contract, with no Gateway client.

A change that breaks one of these is a § 5 change and needs its own review.

## Risks accepted

- **The owner is not shown the provider's page.** The operator says in the Terms that setting
  up models makes an account at the provider. The connection's name says where its models come
  from.
- **The application secret can make accounts.** Whoever holds it can have the provider make
  accounts and issue keys for any handle. It is kept as the other deployment secrets are, and
  the provider limits how many accounts each application makes an hour.
- **An account outlives the owner here.** Erasing a Cloud Agent account erases its handle; the
  provider's account stays, known to the provider only by that handle, with at most one live key
  that nothing here holds any more.
- **A key can be orphaned until the next setup.** If verification fails or times out after the
  provider issued a key and before any model passed, nothing is saved; the key stays live at the
  provider until the owner's next setup revokes it.

## Deployment

On the HybridInference Gateway the URL is `<gateway origin>/v1/auth/application-accounts`. The
operator lists the web app host in `API_KEY_AUTHORIZATION_ACCOUNT_APPLICATIONS`, beside its
secret in `API_KEY_AUTHORIZATION_APPLICATION_SECRETS`. On Cloud Agent, **Admin → Settings → Models
→ Provider sign-in** needs the name, the Base URL, the models, the application secret and the
account creation URL; the authorization page and key exchange URLs may stay empty.
