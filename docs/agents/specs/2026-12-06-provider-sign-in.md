# Signing in with an identity provider

- **Date**: 2026-12-06. **Status**: implemented in the same pull request.
- **Changes**: [AGENTS.md § 5](../../../AGENTS.md#5-permanent-rules), which until now forbade any sign-in
  through another service. The independent-accounts cutover (#1030) and the one-time account
  import (#1128) chose to keep no link between this service's accounts and any other's; the
  owner reversed that choice for one provider at a time, with the conditions below.
- **Builds on**: [model provider sign-in](2026-11-28-model-provider-sign-in.md), whose state,
  PKCE and egress handling this reuses.

## What and why

A deployment beside an existing service (the motivating case is a deployment of the
HybridInference Gateway) wants that service's users to get an account here with one click,
instead of registering again. The account import gave a deployment its first users once;
everyone who joined the other service later still had to sign up and wait.

The deployment may now name one **sign-in provider**. The sign-in and sign-up pages show
**Continue with *Provider***. The browser goes to the provider's authorization page, which signs
the person in there (if they are not already) and asks them to continue; the provider sends the
browser back with a one-time code, and the control plane exchanges it for a signed identity
token naming the person's account there. That account is linked to exactly one account here:

- **No account is linked to it yet**: a new account is created and linked, the Terms are
  recorded as accepted (the button says that continuing accepts them), and the person is
  signed in. It is approved at once when **Approve new accounts** is on; otherwise the approval
  policy applies as to any verified account. Creating it needs public sign-up on (the
  administrator's switch: nothing is mailed, so no mail transport is needed), counts against
  hourly and daily limits per address of its own, and is refused in a browser already holding its five accounts.
- **An account is linked to it**: that account signs in, with the same refusals a password
  sign-in gives (suspended, deleted).
- **From Account settings**, a signed-in account can link the provider account it then signs in
  to, once its owner confirms with the password, or a phone code for an account without one,
  as for any other change to how the account signs in. It can unlink it while it keeps another
  way to sign in.

After a sign-in that created the account, when the deployment also offers
[model sign-in](2026-11-28-model-provider-sign-in.md) and the new account may already use Agent
(Approve new accounts on, or the approval policy approved it), the callback page goes straight
on to model sign-in, so that the person arrives with an account and a model connection.
Otherwise it lands where a password sign-in would: the page the person started from, or the
waiting list.

## The provider contract

It is the HybridInference Gateway's cross-service identity, described without naming it, so
another provider can implement it:

1. **Authorization page.** The browser is sent to the configured page with `client_id`,
   `redirect_uri` (`<web app URL>/sign-in/provider`, matched exactly by the provider),
   `state`, `code_challenge` (S256) and `code_challenge_method=S256`. The provider redirects
   back to `redirect_uri` with `code` and `state` added.
2. **Token exchange.** The control plane posts JSON `{code, code_verifier, client_id,
   redirect_uri}` to the token URL and gets `{"access_token": <JWT>, "token_type": "Bearer",
   "expires_in": n}`. A 4xx answer other than 408 and 429 means the provider declined the code;
   a 403 with `{"detail": {"error": {"type": "account_unavailable"}}}` means it declined the
   person's account; anything else without a token is an outage.
3. **Verification.** The token is an RS256 JWT whose key the keys URL publishes as a JWKS, by
   `kid`: an RSA signing key of at least 2048 bits. It must carry `iss` equal to the configured
   issuer, `aud` equal to the client id, `sub`, `iat` and `exp`. The keys are cached for five
   minutes and fetched again for a `kid` the cache does not have, at most every 30 seconds. When the keys
   URL is down, cached keys up to an hour old are used.
   It may carry `email` with `email_verified: true` (added 2026-12-29); see
   [The email](#the-email).

Nothing secret is shared: the client is public and PKCE binds the code to the control plane's
verifier; the token's signature is checked with the provider's published key.

## Accounts

- A link is a sign-in identity of kind `provider`: the value is the subject, the normalized
  value is `<issuer> <subject>`, verified by `provider`. The existing table keeps one per
  account and one account per value, and the shared access view counts it as a verified
  identity, so a provider-only account may sign in and, once approved, use Agent.
- A provider-only account has no email, phone or password until its owner adds one in Account
  settings. Mail that needs an address is not sent to it.
- Such an account has nothing to confirm a change with, so a session the provider opened within
  the last ten minutes confirms one (a first password, an email, deletion). An older session is
  asked to sign in with the provider again.
- Unlinking needs another way to sign in: a phone, or a password with a login name or a
  verified email. It ends the account's other sessions, as a password change does.
- Opening a session re-reads the link under the account's share lock, as the password hash and
  phone are re-read, so an unlink or suspension that commits first is seen.
- A deleted account keeps its link, as it keeps its other identifiers: Continue is refused as a
  password sign-in is, and resuming the account brings the link back with it. Erasing the
  account frees the provider account to create a new one. Linking from another account moves the
  link from one its owner closed, when that account had no other identifier and no work and no
  administrator had rejected or revoked it: the person has then proven both accounts. Who closed it
  is read from the audit row of the closing, so accounts closed by earlier releases count too.
- Changing the issuer setting orphans every existing link: their owners sign in another way and
  link again.
- Migration `0140_provider_sign_in` only widens check constraints. Its downgrade refuses while a
  linked account has no other way to sign in, as `0109`'s refuses rather than drop an account.

## The email

A provider-only account was known to administrators by its id alone, so whoever approved it
could not tell whose it was. A provider may therefore name the person's verified email in the
token. It is kept in `provider_email` beside the link, as the last sign-in gave it, and only
administrators see it, marked as the provider's wherever it names an account. It is not an identity here: it sends no mail, signs nobody in, and
matches no account, domain list or administrator list, so condition 2 below holds. A malformed
one is left out and refuses nobody.

## Security

- **State.** Single use, ten minutes, its PKCE verifier encrypted (`agent_oauth_states`). A
  sign-in state is bound to the browser that started it by an `HttpOnly` cookie, so a code
  cannot be finished in another browser (login CSRF); a link state is bound to the account that
  started it. A state finished by the wrong browser or account is not spent.
- **Linking adds a way in**, so it needs the owner's proof: a stolen session alone cannot attach
  its thief's provider account and keep it after the session ends.
- **Egress.** The token and keys URLs pass the egress check model sign-in uses, dialled at the
  checked address, without redirects, bounded in time and size.
- **Limits.** Starting and finishing count against per-address windows (20 each in fifteen
  minutes); an owner may start five links an hour.
- **Token.** Used once to find or make the link, and for the email it names, then dropped;
  never stored or logged. Only
  RS256 is accepted, with 60 seconds of leeway on `iat` and `exp`; a subject must be printable,
  without surrounding spaces, and at most 255 characters.
- **Audit.** An account the provider's sign-in creates is audited as
  `agent.local_account.signup` with the method `provider`, its approval by Approve new accounts
  with the actor `sign-in-provider`, and links and unlinks as
  `agent.local_account.link_provider` and `unlink_provider`. Sign-in events record the method
  `provider` and the identifier `provider:<subject>`.

## AGENTS.md § 5

Section 5 forbids sign-in, admission, grants and catalogs from another service. Provider sign-in
is allowed because:

1. **It only proves who is signing in.** Accounts, sessions, admission, administration and
   everything a turn may use stay this service's own. The provider's token is checked once at
   sign-in and never kept, and the provider learns nothing about the account here. Approve new
   accounts is this deployment's administrator choosing to approve whoever the provider signs
   in, recorded as such; the provider decides nothing here.
2. **A link is made only by signing in with that identity**: when it creates a new account, or
   from an account already signed in here whose owner confirmed it. Never by matching an email
   or any other attribute.
3. **It is optional and neutral.** It is configured by URL in Admin settings through this
   contract, with no Gateway client, no `serving.*` import, no shared secret and none of the
   retired `GATEWAY_*` or `IDENTITY_*` names. With it off, or the provider down, every other way
   to sign in works, and no turn calls it.

A change that breaks one of these is a § 5 change and needs its own review.

## Risks accepted

- **Two accounts for one person.** Someone who already has an account here and presses Continue
  before linking gets a second account. The sign-in page says how to link instead.
- **Approve new accounts trusts the provider's admission.** With it on, anyone the provider lets
  sign in may use Agent. Leave it off unless the provider's own sign-up is gated as this
  deployment wants.
- **The token may name no one.** Where the provider sends no email, administrators know a
  provider-only account by its id until its owner adds an email or phone. Its owner types the
  id to delete the account in either case.
